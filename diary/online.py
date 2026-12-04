"""Bounded, cached requests to book providers. No book content is proxied."""
import json
import hashlib
import re
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator


@dataclass(frozen=True)
class ExternalBook:
    provider: str
    identifier: str
    title: str
    author: str
    source_url: str
    online_url: str
    pages: int | None
    download_url: str = ''
    tags: tuple = ()


def valid_link(value):
    if not isinstance(value, str) or len(value) > 1000:
        raise ValueError('Некорректная ссылка.')
    try:
        URLValidator(schemes=['https', 'http'])(value)
    except ValidationError as error:
        raise ValueError('Нужна ссылка http или https.') from error
    if urlsplit(value).username or urlsplit(value).password:
        raise ValueError('Ссылка не должна содержать пароль.')
    return value


def get_json(url):
    cache_key = 'books:' + hashlib.sha256(url.encode()).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    request = Request(url, headers={'User-Agent': 'ReadingDiary/1.0', 'Accept': 'application/json'})
    with urlopen(request, timeout=8) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError('Слишком большой ответ API.')
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError('Некорректный ответ API.')
    cache.set(cache_key, data, 900)
    return data


def parse_gutenberg(doc):
    from .gutenberg import trusted_file_url, tags_for
    identifier = str(doc['id'])
    if not re.fullmatch(r'[1-9]\d{0,8}', identifier):
        raise ValueError('Некорректный ID.')
    formats = doc.get('formats', {})
    online = next((valid_link(url) for mime, url in formats.items() if mime.startswith('text/html')), '')
    download = next((url for mime, url in formats.items() if mime == 'text/plain; charset=utf-8' and trusted_file_url(url)), '') if doc.get('copyright') is False else ''
    return ExternalBook('gutenberg', identifier, doc['title'],
                        ', '.join(a['name'] for a in doc.get('authors', [])) or 'Автор неизвестен',
                        f'https://www.gutenberg.org/ebooks/{identifier}', online, None, download, tuple(tags_for(doc)))


def parse_openlibrary(doc):
    identifier = doc['key'].removeprefix('/works/')
    if not re.fullmatch(r'OL\d+W', identifier):
        raise ValueError('Некорректный ID.')
    # A catalog record alone does not prove that full text is available.
    online = ''
    if doc.get('ebook_access') == 'public' and doc.get('ia'):
        scan = doc['ia'][0]
        if isinstance(scan, str) and re.fullmatch(r'[\w.-]+', scan, re.ASCII):
            online = 'https://archive.org/details/' + scan
    pages = doc.get('number_of_pages_median')
    pages = pages if type(pages) is int and 1 <= pages <= 100000 else None
    return ExternalBook('openlibrary', identifier, doc['title'],
                        ', '.join(doc.get('author_name', [])) or 'Автор неизвестен',
                        'https://openlibrary.org/works/' + identifier, online, pages)


def search_books(query):
    results, errors = [], []
    sources = [
        ('Gutendex', 'https://gutendex.com/books/?' + urlencode({'search': query, 'mime_type': 'text/html'}), 'results', parse_gutenberg),
        ('Open Library', 'https://openlibrary.org/search.json?' + urlencode({'q': query, 'limit': 5, 'fields': 'key,title,author_name,number_of_pages_median,ebook_access,ia'}), 'docs', parse_openlibrary),
    ]
    for name, url, key, parser in sources:
        try:
            docs = get_json(url)[key]
            if not isinstance(docs, list):
                raise ValueError('Некорректный список.')
            for doc in docs[:5]:
                try:
                    results.append(parser(doc))
                except (KeyError, ValueError, TypeError, AttributeError):
                    continue
        except (OSError, ValueError, KeyError, TypeError):
            errors.append(name)
    return results, errors


def fetch_book(provider, identifier):
    if provider == 'gutenberg' and re.fullmatch(r'[1-9]\d{0,8}', identifier):
        return parse_gutenberg(get_json('https://gutendex.com/books/' + identifier))
    if provider == 'openlibrary' and re.fullmatch(r'OL\d+W', identifier):
        data = get_json('https://openlibrary.org/search.json?' + urlencode({
            'q': 'key:/works/' + identifier, 'limit': 1,
            'fields': 'key,title,author_name,number_of_pages_median,ebook_access,ia'}))
        item = parse_openlibrary(data['docs'][0])
        if item.identifier == identifier:
            return item
    raise ValueError('Некорректный источник или ID.')
