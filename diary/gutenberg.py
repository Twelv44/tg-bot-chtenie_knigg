"""Gutendex metadata and lazy caching of trusted Project Gutenberg text files."""
import json
import re
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener
from django.db import transaction
from .models import Book

STARTER = Path(__file__).with_name('data') / 'gutendex-starter.json'
MAX_API = 5 * 1024 * 1024
SHELVES = {
    'Romance': 'Романтика', 'Adventure': 'Приключения', 'Novels': 'Романы',
    'Classics of Literature': 'Классика', 'British Literature': 'Британская литература',
    'American Literature': 'Американская литература', 'Russian Literature': 'Русская литература',
    'French Literature': 'Французская литература', 'Short Stories': 'Рассказы',
    'Children & Young Adult Reading': 'Детям и подросткам',
    'Crime, Thrillers and Mystery': 'Детектив', 'Science-Fiction & Fantasy': 'Фантастика и фэнтези',
    'Historical Novels': 'Исторические романы', 'Poetry': 'Поэзия',
    'Plays/Films/Dramas': 'Драматургия', 'Philosophy & Ethics': 'Философия',
    'Biographies': 'Биографии', 'Mythology, Legends & Folklore': 'Мифология',
    'Religion/Spirituality': 'Религия', 'Encyclopedias/Dictionaries/Reference': 'Справочники',
    'Language & Communication': 'Язык', 'Gothic Fiction': 'Готика',
    'Horror': 'Ужасы', 'Detective Fiction': 'Детектив', 'Historical Fiction': 'История',
}
LANGUAGES = {'en': 'Английский', 'ru': 'Русский', 'fr': 'Французский', 'pt': 'Португальский',
             'de': 'Немецкий', 'es': 'Испанский', 'it': 'Итальянский'}


def gutenberg_url(value):
    if not isinstance(value, str) or len(value) > 1000:
        return False
    try:
        parts = urlsplit(value)
        return (parts.scheme == 'https' and parts.hostname in ('www.gutenberg.org', 'gutenberg.org')
                and parts.port in (None, 443) and not parts.username and not parts.password
                and not parts.query and not parts.fragment)
    except ValueError:
        return False


def trusted_file_url(value):
    return bool(gutenberg_url(value) and re.fullmatch(
        r'/(?:ebooks/\d+\.txt\.utf-8|cache/epub/\d+/pg\d+(?:-\d+)?\.txt|files/\d+/\d+(?:-\d+)?\.txt)',
        urlsplit(value).path))


class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Some Gutenberg aliases still advertise an HTTP Location. Fetch its
        # HTTPS equivalent; never send the file request over plaintext HTTP.
        if newurl.startswith(('http://www.gutenberg.org/', 'http://gutenberg.org/')):
            newurl = 'https://' + newurl[len('http://'):]
        if not trusted_file_url(newurl):
            raise ValueError('Источник перенаправил запрос на недопустимый адрес.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_file(url):
    from .miniapp_files import read_bounded
    if not trusted_file_url(url):
        raise ValueError('Недопустимая ссылка на файл книги.')
    try:
        request = Request(url, headers={'User-Agent': 'ReadingDiary/1.0', 'Accept': 'text/plain'})
        with build_opener(SafeRedirect()).open(request, timeout=10) as response:
            if response.headers.get_content_type() not in ('text/plain', 'application/octet-stream'):
                raise ValueError('Источник не вернул текст книги.')
            return read_bounded(response)
    except OSError:
        raise ValueError('Не удалось загрузить книгу из Project Gutenberg. Повторите попытку или откройте онлайн-источник.') from None


def tags_for(document):
    shelves = document.get('bookshelves', [])
    languages = document.get('languages', [])
    tags = [SHELVES[name.removeprefix('Category: ')] for name in shelves
            if isinstance(name, str) and name.removeprefix('Category: ') in SHELVES]
    tags += [LANGUAGES.get(code, code.upper()) for code in languages if isinstance(code, str) and len(code) == 2]
    return list(dict.fromkeys(tags or ['Литература']))[:20]


@transaction.atomic
def import_documents(documents):
    created = existing = skipped = 0
    for document in documents:
        if not isinstance(document, dict):
            skipped += 1; continue
        pk, title = document.get('id'), document.get('title')
        formats = document.get('formats', {})
        if (type(pk) is not int or pk <= 0 or not isinstance(title, str) or not title.strip()
                or document.get('copyright') is not False or document.get('media_type') != 'Text'
                or not isinstance(formats, dict) or not isinstance(document.get('bookshelves', []), list)
                or not isinstance(document.get('languages', []), list)
                or any(not isinstance(code, str) for code in document.get('languages', []))):
            skipped += 1; continue
        online = next((url for mime, url in formats.items()
                       if isinstance(mime, str) and mime.startswith('text/html') and gutenberg_url(url)), '')
        download = next((url for mime, url in formats.items()
                         if mime == 'text/plain; charset=utf-8' and trusted_file_url(url)), '')
        if not online or not download:
            skipped += 1; continue
        people = document.get('authors') or document.get('editors') or document.get('translators') or []
        author = ', '.join(person['name'] for person in people if isinstance(person, dict) and isinstance(person.get('name'), str))
        tags = tags_for(document)
        source = f'https://www.gutenberg.org/ebooks/{pk}'
        book, added = Book.objects.get_or_create(source_url=source, defaults={
            'title': ' '.join(title.split())[:250], 'author': author[:200] or 'Автор не указан',
            'genre': next((tag for tag in tags if tag not in LANGUAGES.values()), 'Литература'),
            'tags': tags, 'pages': 100, 'online_url': online, 'download_url': download,
            'description': 'Полный текст Project Gutenberg. Язык: ' + ', '.join(document.get('languages', [])) +
                '. В источнике нет пагинации: для дневника задан условный объём 100 страниц; '
                'это не число страниц печатного издания. Источник: ' + source,
        })
        if not added:
            missing = {field: value for field, value in
                       [('download_url', download), ('online_url', online), ('tags', tags)]
                       if not getattr(book, field)}
            if missing:
                Book.objects.filter(pk=book.pk).update(**missing)
        created += int(added); existing += int(not added)
    return created, existing, skipped


def fetch_catalog(limit=40, language='all'):
    documents = []
    opener = build_opener()
    for page in range(1, 11):
        params = {'copyright': 'false', 'mime_type': 'text/plain', 'page': page}
        if language != 'all':
            params['languages'] = language
        request = Request('https://gutendex.com/books/?' + urlencode(params),
                          headers={'User-Agent': 'ReadingDiary/1.0', 'Accept': 'application/json'})
        with opener.open(request, timeout=15) as response:
            raw = response.read(MAX_API + 1)
        if len(raw) > MAX_API:
            raise ValueError('Ответ каталога превышает 5 МиБ.')
        payload = json.loads(raw)
        if not isinstance(payload, dict) or not isinstance(payload.get('results'), list):
            raise ValueError('Gutendex вернул некорректный каталог.')
        documents.extend(payload['results'])
        if len(documents) >= limit or not payload.get('next'):
            return documents[:limit]
    return documents[:limit]
