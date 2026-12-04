"""Private Mini App endpoints, separate from the staff dashboard."""
import io
from pathlib import Path
from django.core.files.base import ContentFile
from django.db import transaction
from django.http import JsonResponse, FileResponse
from django.shortcuts import render, get_object_or_404
from django.db.models import Q, Sum
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_exempt
from .models import Quote, ReadingPosition, Book, Entry, ReadingSession, Goal
from .miniapp_auth import api
from .miniapp_notes import (get_book, visible_books, json_body, locator_value,
                            note_values, serialize_book, serialize_note)


@xframe_options_exempt
def miniapp(request):
    response = render(request, 'diary/miniapp.html')
    response['Cache-Control'] = 'no-store'
    response['Content-Security-Policy'] = "frame-ancestors 'self' https://web.telegram.org https://telegram.org"
    return response


@api(['GET', 'POST'])
def books(request, reader):
    if request.method == 'POST':
        return create_book(request, reader)
    query = request.GET.get('q', '')[:200]
    rows = visible_books(reader)
    if request.GET.get('scope') != 'catalog':
        rows = rows.filter(entry__reader=reader)
    if query:
        rows = rows.filter(Q(title__icontains=query) | Q(author__icontains=query))
    result = [serialize_book(book, reader) for book in rows.order_by('title', 'pk')]
    access = request.GET.get('access', 'all')
    if access not in ('all', 'online', 'download'):
        raise ValueError('Неизвестный фильтр доступности.')
    if request.GET.get('scope') == 'catalog':
        result = [book for book in result if book['has_file'] or book['online_url']]
    if access == 'online':
        result = [book for book in result if book['online_url'] and not book['has_file']]
    elif access == 'download':
        result = [book for book in result if book['has_file']]
    tag = request.GET.get('tag', '').strip()[:50].casefold()
    if tag:
        result = [book for book in result if tag in [value.casefold() for value in book['tags'] + [book['genre']]]]
    return JsonResponse({'books': result})


@api(['GET'])
def book_detail(request, reader, pk):
    return JsonResponse(serialize_book(get_book(reader, pk), reader))


@api(['GET', 'PUT'])
def position(request, reader, pk):
    book = get_book(reader, pk)
    if request.method == 'PUT':
        locator = locator_value(json_body(request).get('locator'))
        row, _ = ReadingPosition.objects.update_or_create(reader=reader, book=book, defaults={'locator': locator})
    else:
        row = ReadingPosition.objects.filter(reader=reader, book=book).first()
    return JsonResponse({'locator': row.locator if row else {}})


@api(['GET', 'POST'])
def notes(request, reader):
    if request.method == 'POST':
        data = json_body(request)
        book = get_book(reader, data.get('book_id'))
        fields = note_values(data)
        if not any(fields.get(k) for k in ('text', 'comment', 'title')):
            raise ValueError('Добавьте цитату, заголовок или комментарий.')
        note = Quote.objects.create(reader=reader, book=book, **fields)
        return JsonResponse(serialize_note(note), status=201)
    rows = Quote.objects.filter(reader=reader, book__in=visible_books(reader)).select_related('book').order_by('-created_at', '-pk')
    book_id = request.GET.get('book_id')
    if book_id:
        try:
            book_id = int(book_id)
        except ValueError:
            raise ValueError('Некорректный ID книги.') from None
        rows = rows.filter(book=get_book(reader, book_id))
    query = request.GET.get('q', '')[:200].casefold()
    result = []
    for note in rows:
        if not query or query in '\n'.join([note.title, note.text, note.comment, note.book.title, *note.tags]).casefold():
            result.append(serialize_note(note))
    return JsonResponse({'notes': result})


@api(['PATCH', 'DELETE'])
def note_detail(request, reader, pk):
    note = get_object_or_404(Quote.objects.select_related('book'), pk=pk, reader=reader, book__in=visible_books(reader))
    if request.method == 'DELETE':
        note.delete()
        return JsonResponse({'deleted': True})
    for key, value in note_values(json_body(request)).items():
        setattr(note, key, value)
    if not any((note.text, note.title, note.comment)):
        raise ValueError('Добавьте цитату, заголовок или комментарий.')
    note.save()
    return JsonResponse(serialize_note(note))


def create_book(request, reader):
    from .miniapp_files import read_bounded, inspect_file
    from .online import valid_link
    data = request.POST if request.content_type == 'multipart/form-data' else json_body(request)
    title, author = data.get('title', ''), data.get('author', '')
    if not isinstance(title, str) or not isinstance(author, str) or not 1 <= len(title.strip()) <= 250 or not 1 <= len(author.strip()) <= 200:
        raise ValueError('Укажите название (до 250 символов) и автора (до 200).')
    try:
        raw_pages = data.get('pages', 0)
        if isinstance(raw_pages, bool):
            raise ValueError
        pages = int(raw_pages)
        if str(pages) != str(raw_pages) or not 1 <= pages <= 100000:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError('Количество страниц: целое число от 1 до 100000.') from None
    url = data.get('online_url', '')
    if not isinstance(url, str) or len(url) > 1000:
        raise ValueError('Ссылка: до 1000 символов.')
    url = valid_link(url.strip()) if url.strip() else ''
    upload = request.FILES.get('file')
    content = None
    if upload:
        if upload.size > 20 * 1024 * 1024:
            raise ValueError('Для читалки подходят файлы до 20 МиБ.')
        content = read_bounded(upload)
        inspect_file(upload.name, content)
    if content is None and not url:
        raise ValueError('Загрузите файл или укажите ссылку на источник.')
    book = Book(owner=reader, title=title.strip(), author=author.strip(), pages=pages,
                online_url=url, genre='Личная книга')
    try:
        with transaction.atomic():
            if content is not None:
                book.file.save(Path(upload.name).name, ContentFile(content), save=False)
            book.save()
            Entry.objects.create(reader=reader, book=book)
    except Exception:
        if book.file:
            book.file.delete(save=False)
        raise
    return JsonResponse(serialize_book(book, reader), status=201)


@api(['GET'], transactional=False)
def content(request, reader, pk):
    from .miniapp_files import prepare_book_file
    result = prepare_book_file(get_book(reader, pk))
    if result['format'] in ('txt', 'fb2'):
        return JsonResponse({'format': result['format'], 'paragraphs': result['paragraphs']})
    mime = 'application/pdf' if result['format'] == 'pdf' else 'application/epub+zip'
    response = FileResponse(io.BytesIO(result['data']), content_type=mime)
    response['Content-Disposition'] = 'attachment; filename="book.' + result['format'] + '"'
    response['X-Book-Format'] = result['format']
    response['Content-Security-Policy'] = "sandbox; default-src 'none'"
    return response


def health(request):
    response = JsonResponse({'service': 'reading-diary-miniapp', 'status': 'ok'})
    response['Cache-Control'] = 'no-store'
    return response


@api(['POST'])
def add_to_library(request, reader, pk):
    book = get_book(reader, pk)
    Entry.objects.get_or_create(reader=reader, book=book)
    return JsonResponse(serialize_book(book, reader))


def positive_integer(value, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f'Укажите целое число от 1 до {maximum}.')
    return value


@api(['POST'])
def progress(request, reader, pk):
    from .services import record_progress
    book = get_book(reader, pk)
    get_object_or_404(Entry, reader=reader, book=book)
    data = json_body(request)
    page = positive_integer(data.get('page'), book.pages)
    minutes = positive_integer(data.get('minutes'), 1440)
    record_progress(reader, book.pk, page, minutes)
    return JsonResponse(serialize_book(book, reader))


@api(['GET'])
def book_forecast(request, reader, pk):
    from .services import forecast
    from .miniapp_notes import reading_progress
    book = get_book(reader, pk)
    entry = get_object_or_404(Entry, reader=reader, book=book)
    position = ReadingPosition.objects.filter(reader=reader, book=book).first()
    text = forecast(entry, progress=reading_progress(book, entry, position))
    text = text.replace('Сначала запишите сеанс чтения: /progress ID страница минуты.',
                        'Нажмите «Записать прогресс» в карточке книги и укажите прочитанную страницу и время чтения. После этого появится прогноз.')
    return JsonResponse({'forecast': text})


@api(['GET', 'POST'])
def profile(request, reader):
    year = timezone.localdate().year
    if request.method == 'POST':
        count = positive_integer(json_body(request).get('goal'), 10000)
        Goal.objects.update_or_create(reader=reader, year=year, defaults={'books': count})
    goal = Goal.objects.filter(reader=reader, year=year).first()
    entries = Entry.objects.filter(reader=reader, book__in=visible_books(reader))
    totals = ReadingSession.objects.filter(entry__in=entries).aggregate(pages=Sum('pages'), minutes=Sum('minutes'))
    return JsonResponse({'name': reader.name, 'year': year, 'goal': goal.books if goal else 0,
                         'books': entries.count(), 'finished': entries.filter(status='finished').count(),
                         'finished_year': entries.filter(finished_at__year=year).count(),
                         'reading': entries.filter(status='reading').count(),
                         'pages': totals['pages'] or 0, 'minutes': totals['minutes'] or 0,
                         'quotes': Quote.objects.filter(reader=reader).count()})


@api(['PATCH'])
def book_status(request, reader, pk):
    from .services import set_book_status
    book = get_book(reader, pk)
    # A manual status never invents a timed reading session.
    set_book_status(reader, book.pk, json_body(request).get('status'))
    return JsonResponse(serialize_book(book, reader))


@api(['PATCH'])
def book_rating(request, reader, pk):
    book = get_book(reader, pk)
    entry = get_object_or_404(Entry, reader=reader, book=book)
    data = json_body(request)
    if 'rating' not in data:
        raise ValueError('Укажите оценку от 1 до 5.')
    rating = data['rating']
    if rating is not None:
        if type(rating) is not int or not 1 <= rating <= 5:
            raise ValueError('Оценка должна быть целым числом от 1 до 5.')
        if entry.status != 'finished':
            raise ValueError('Оценить можно прочитанную книгу. Выберите статус «Прочитано».')
    entry.rating = rating
    entry.save(update_fields=['rating'])
    return JsonResponse(serialize_book(book, reader))
