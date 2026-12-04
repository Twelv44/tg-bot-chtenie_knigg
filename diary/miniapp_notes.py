"""Validation and serialization shared by the Mini App endpoints."""
import json
from urllib.parse import urlsplit
from django.db.models import Q, Avg, Count
from django.shortcuts import get_object_or_404
from .models import Book
from .covers import book_cover_url


def visible_books(reader):
    return Book.objects.filter(Q(owner__isnull=True) | Q(owner=reader))


def get_book(reader, pk):
    if type(pk) is not int or pk <= 0:
        raise ValueError('Некорректный ID книги.')
    return get_object_or_404(visible_books(reader), pk=pk)


def json_body(request):
    if len(request.body) > 100000:
        raise ValueError('Слишком большой запрос.')
    try:
        value = json.loads(request.body, parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Недопустимое число JSON.')))
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError('Некорректный JSON.') from None
    if not isinstance(value, dict):
        raise ValueError('Ожидался объект JSON.')
    return value


def locator_value(value):
    try:
        size = len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode())
    except (ValueError, TypeError, RecursionError):
        raise ValueError('Некорректное место в книге.') from None
    if not isinstance(value, dict) or size > 8192:
        raise ValueError('Место в книге должно быть объектом JSON размером до 8 КиБ.')
    # Locator is opaque to the server; never rendered as HTML or interpreted as a URL.
    return value


def note_values(data):
    result = {}
    for field, limit in [('title', 200), ('text', 20000), ('comment', 20000)]:
        if field in data:
            value = data[field]
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError(f'Поле {field}: не более {limit} символов.')
            result[field] = value.strip()
    if 'tags' in data:
        tags = data['tags']
        if not isinstance(tags, list) or len(tags) > 20 or any(not isinstance(t, str) or not 1 <= len(t.strip()) <= 50 for t in tags):
            raise ValueError('До 20 тегов, каждый от 1 до 50 символов.')
        result['tags'] = list(dict.fromkeys(t.strip() for t in tags))
    if 'locator' in data:
        result['locator'] = locator_value(data['locator'])
    return result


def serialize_note(note):
    return {'id': note.pk, 'book_id': note.book_id, 'book_title': note.book.title,
            'title': note.title, 'text': note.text, 'comment': note.comment,
            'tags': note.tags, 'locator': note.locator, 'created_at': note.created_at.isoformat()}


def reading_progress(book, entry, position):
    manual = entry.page / book.pages if entry else 0
    if entry and entry.status == 'finished':
        return 100
    locator = position.locator if position and isinstance(position.locator, dict) else {}
    digital = locator.get('progress')
    if type(digital) not in (int, float) or not 0 <= digital <= 1:
        digital = 0
        # Older bookmarks have no fraction. Use cached content only, never fetch
        # remote books while listing a reader's library.
        if locator.get('type') == 'text' and book.file and type(locator.get('paragraph')) is int:
            from .miniapp_files import read_bounded, inspect_file
            try:
                with book.file.open('rb') as stream:
                    paragraphs = inspect_file(book.file.name, read_bounded(stream)).get('paragraphs', [])
                lengths = [len(item['text']) for item in paragraphs]
                index = max(0, min(locator['paragraph'], len(lengths) - 1))
                offset = locator.get('offset', 0)
                offset = offset if type(offset) is int else 0
                digital = (sum(lengths[:index]) + max(0, min(offset, lengths[index]))) / max(1, sum(lengths)) if lengths else 0
            except (OSError, ValueError):
                pass
        elif locator.get('type') == 'pdf' and type(locator.get('page')) is int:
            digital = max(0, min(1, locator['page'] / book.pages))
    return max(0, min(100, max(manual, digital) * 100))


def online_reading_url(value):
    online_url = value.strip()
    try:
        parsed = urlsplit(online_url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
            online_url = ''
    except ValueError:
        online_url = ''
    return online_url


def available_library_books(rows):
    """Match the Mini App catalogue without downloading book files."""
    candidates = rows.only('pk', 'file', 'telegram_file_id', 'download_url', 'online_url')
    ids = [book.pk for book in candidates if book.has_readable_file or online_reading_url(book.online_url)]
    return rows.filter(pk__in=ids)


def serialize_book(book, reader):
    entry = book.entry_set.filter(reader=reader).first()
    position = book.readingposition_set.filter(reader=reader).first()
    ratings = book.entry_set.aggregate(value=Avg('rating'), count=Count('rating'))
    score = ratings['value']
    online_url = online_reading_url(book.online_url)
    return {'genre': book.genre or 'Книги', 'description': book.description,
            'in_library': bool(entry), 'status_code': entry.status if entry else '',
            'rating': entry.rating if entry else None, 'score': round(score, 1) if score else None,
            'rating_count': ratings['count'],
            'last_read_at': position.updated_at.isoformat() if position else '',
            'reading_progress': reading_progress(book, entry, position),
            'id': book.pk, 'title': book.title, 'author': book.author, 'pages': book.pages,
            'cover_url': book_cover_url(book),
            'personal': book.owner_id is not None, 'online_url': online_url,
            'has_file': book.has_readable_file,
            'tags': [tag for tag in book.tags if isinstance(tag, str) and 0 < len(tag) <= 50][:20] if isinstance(book.tags, list) else [],
            'pages_estimated': bool(book.download_url and book.pages == 100 and book.description.startswith('Полный текст Project Gutenberg.')),
            'status': entry.get_status_display() if entry else 'В каталоге', 'page': entry.page if entry else 0}
