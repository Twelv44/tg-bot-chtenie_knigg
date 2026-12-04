"""Synchronous diary operations. Called in a worker thread by the aiogram transport."""
import os
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from django.db import close_old_connections, transaction
from django.db.models import Q, Sum, Avg
from django.utils import timezone
from diary.models import Reader, Book, Entry, Goal, Quote, Activity, ReadingSession
from diary.audit import log_event, exception_detail, system_event
from diary.services import record_progress, forecast, recommendations

@dataclass(frozen=True)
class Reply:
    text: str
    reader_id: int
    document_path: Path | None = None
    document_name: str | None = None
    telegram_file_id: str | None = None
    buttons: tuple = ()
    launch_library: bool = False
    outcome: str = 'ok'

HELP = '''📚 Личный дневник чтения
/catalog [поиск] — каталог (ID указан перед названием)
/search название — поиск в каталоге и интернете
/import источник ID [страниц] — добавить найденную книгу
/read ID — читать онлайн
/new название | автор | страниц | ссылка — личная книга
Файл: отправьте документ с подписью /new название | автор | страниц
/add ID — добавить книгу в планы
/my — мой дневник
/details ID — отзыв и заметки
/progress ID страница минуты — записать чтение
/goal число — цель на текущий год
/stats — цель и график активности
/rate ID 1–5 — оценка прочитанного
/review ID текст — отзыв
/note ID текст — заметка
/quote ID текст — сохранить цитату
/quotes — мой цитатник
/recommend — рекомендации
/top — рейтинг прочитанного сообществом
/forecast ID — прогноз завершения
/download ID — скачать доступный файл
/help — эта справка
Пример: /progress 1 25 30 (дочитали до стр. 25 за 30 минут).'''


def process_message(telegram_id, name, text):
    close_old_connections()
    try:
        reader, _ = Reader.objects.get_or_create(telegram_id=telegram_id, defaults={'name': name[:200]})
        log_event('input', reader=reader, source='bot', detail=text[:2000])
        if reader.is_blocked:
            log_event('blocked', reader=reader, source='bot', result='denied')
            return Reply('Доступ заблокирован администратором.', reader.pk)
        try:
            from .interface import handle_message
            with transaction.atomic():
                reply = handle_message(reader, text)
                reply = reply if reply is not None else execute_command(reader, text)
                log_event('validation' if reply.outcome == 'error' else 'command', reader=reader, source='bot', result=reply.outcome, detail=reply.text if reply.outcome == 'error' else text[:2000])
                return reply
        except (ValueError, TypeError) as error:
            log_event('validation', reader=reader, source='bot', result='error', detail=str(error))
            return Reply('Проверьте формат команды. /help — примеры.', reader.pk)
        except (Book.DoesNotExist, Entry.DoesNotExist):
            log_event('validation', reader=reader, source='bot', result='error', detail='Книга или запись не найдена')
            return Reply('Книга не найдена. Проверьте /catalog и добавьте её: /add ID.', reader.pk)
        except Exception as error:
            system_event('bot_error', exception_detail(error), component='bot', reader=reader)
            return Reply('Не удалось выполнить действие. Попробуйте ещё раз.', reader.pk, outcome='error')
    finally:
        close_old_connections()


def record_delivery(reader_id, text, error=False):
    close_old_connections()
    try:
        log_event('bot_error' if error else 'reply', reader=Reader.objects.filter(pk=reader_id).first(), source='bot', result='error' if error else 'ok', detail=text[:2000])
    finally:
        close_old_connections()


def execute_command(reader, text):
    parts = text.strip().split(maxsplit=1)
    command = parts[0].split('@')[0].lower() if parts else ''
    args = parts[1] if len(parts) > 1 else ''
    document_path = document_name = telegram_file_id = None
    visible = Book.objects.filter(Q(owner__isnull=True) | Q(owner=reader))
    if command in ('/start', '/help'): result = HELP
    elif command == '/catalog':
        books = visible.filter(Q(title__icontains=args) | Q(author__icontains=args)).order_by('title')[:40]
        result = '\n'.join(f'{b.pk}. {b.title} — {b.author} · {b.pages} стр. · {b.genre}' + (f' · читать: /read {b.pk}' if b.online_url else '') for b in books) or 'Книги пока не добавлены.'
    elif command == '/new':
        book = create_personal_book(reader, args)
        result = f'«{book.title}»: личная книга добавлена. /read {book.pk} · /download {book.pk}'
    elif command == '/read':
        book = visible.get(pk=int(args))
        result = (f'«{book.title}» — читать онлайн:\n{book.online_url}' if book.online_url
                  else 'Онлайн-текст недоступен. Попробуйте /search название или добавьте личную книгу: /new.')
    elif command == '/search':
        from . import online
        if not args.strip() or len(args) > 200:
            raise ValueError('Укажите название до 200 символов.')
        local = visible.filter(Q(title__icontains=args) | Q(author__icontains=args))[:10]
        lines = [f'{b.pk}. {b.title} — {b.author} · /add {b.pk}' +
                 (f' · /read {b.pk}' if b.online_url else '') for b in local]
        items, errors = online.search_books(args)
        for item in items:
            pages_hint = '' if item.pages else ' Число страниц укажите после ID.'
            lines.append(f'{item.title} — {item.author} [{item.provider}]\n'
                         f'/import {item.provider} {item.identifier}' +
                         (' · онлайн доступно' if item.online_url else ' · без онлайн-текста') + pages_hint)
        result = '\n\n'.join(lines) or 'Книга не найдена.'
        if errors:
            result += '\nВременно недоступны: ' + ', '.join(errors) + '. Попробуйте позже.'
        result += '\n\nНет нужной книги? /new название | автор | страниц | ссылка\nИли отправьте файл с подписью /new название | автор | страниц'
    elif command == '/import':
        from . import online
        values = args.split()
        if len(values) not in (2, 3):
            raise ValueError('Нужны источник и ID.')
        try:
            item = online.fetch_book(*values[:2])
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            return Reply('Не удалось получить книгу. Проверьте источник и ID или повторите позже.', reader.pk)
        pages = int(values[2]) if len(values) == 3 else item.pages
        if pages is None:
            return Reply(f'Укажите число страниц вашего издания: /import {item.provider} {item.identifier} 300 (300 — пример).', reader.pk)
        if not 1 <= pages <= 100000:
            raise ValueError('Некорректное число страниц.')
        with transaction.atomic():
            book, _ = Book.objects.get_or_create(source_url=item.source_url, defaults={
                'title': item.title[:250], 'author': item.author[:200], 'genre': 'Без жанра',
                'pages': pages, 'online_url': item.online_url, 'download_url': item.download_url, 'tags': list(item.tags)})
            if item.online_url and not book.online_url:
                book.online_url = item.online_url
                book.save(update_fields=['online_url'])
            if len(values) == 3 and pages != book.pages:
                # A different printed edition must not change other readers' progress.
                book, _ = Book.objects.get_or_create(
                    owner=reader, title=item.title[:250], author=item.author[:200],
                    pages=pages, online_url=item.online_url,
                    description=f'Источник: {item.source_url}',
                    defaults={'genre': 'Личное издание', 'download_url': item.download_url, 'tags': list(item.tags)})
            Entry.objects.get_or_create(reader=reader, book=book)
        result = f'«{book.title}»: добавлена в дневник. /read {book.pk}'
    elif command == '/add':
        book = visible.get(pk=int(args))
        entry, created = Entry.objects.get_or_create(reader=reader, book=book)
        result = f'«{book.title}»: ' + ('добавлена в планы.' if created else 'уже в дневнике.')
    elif command == '/my':
        entries = Entry.objects.filter(reader=reader).select_related('book').order_by('status', 'book__title')[:100]
        result = '\n'.join(f'{e.book_id}. {e.book.title} · {e.get_status_display()} · {e.page}/{e.book.pages} стр. · оценка {e.rating or "—"}' for e in entries) or 'Дневник пуст. Выберите книгу: /catalog, затем /add ID.'
    elif command == '/details':
        entry = Entry.objects.select_related('book').get(reader=reader, book_id=int(args))
        result = f'{entry.book.title}\n{entry.book.description}\nОтзыв: {entry.review or "—"}\nЗаметки: {entry.notes or "—"}'
    elif command == '/progress':
        book_id, page, minutes = map(int, args.split())
        entry = record_progress(reader, book_id, page, minutes)
        result = f'Записано: {entry.page}/{entry.book.pages} стр. {entry.get_status_display()}.'
    elif command == '/goal':
        target = int(args)
        if not 1 <= target <= 10000: raise ValueError('Цель: от 1 до 10000 книг.')
        Goal.objects.update_or_create(reader=reader, year=timezone.localdate().year, defaults={'books': target})
        result = f'Цель на {timezone.localdate().year} год: {target} книг.'
    elif command == '/stats':
        today = timezone.localdate()
        done = Entry.objects.filter(reader=reader, status='finished', finished_at__year=today.year).count()
        goal = Goal.objects.filter(reader=reader, year=today.year).first()
        result = f'Прочитано за {today.year}: {done}' + (f'/{goal.books} ({done/goal.books:.0%})' if goal else '. Задайте цель: /goal число')
        result += '\n\nСтраницы за последние 7 дней:\n'
        for offset in range(6, -1, -1):
            day = today - timedelta(days=offset)
            pages = ReadingSession.objects.filter(entry__reader=reader, created_at__date=day).aggregate(n=Sum('pages'))['n'] or 0
            result += f'{day:%d.%m} {"▰" * min(20, (pages+9)//10)} {pages}\n'
    elif command in ('/rate', '/review', '/note', '/quote'):
        book_id, text = args.split(maxsplit=1)
        entry = Entry.objects.select_related('book').get(reader=reader, book_id=int(book_id))
        if command == '/rate':
            rating = int(text)
            if entry.status != 'finished': raise ValueError('Оценить можно прочитанную книгу.')
            if not 1 <= rating <= 5: raise ValueError('Оценка: от 1 до 5.')
            entry.rating = rating
            entry.save(update_fields=['rating'])
        elif command == '/quote': Quote.objects.create(reader=reader, book=entry.book, text=text)
        else:
            field = 'review' if command == '/review' else 'notes'
            setattr(entry, field, text)
            entry.save(update_fields=[field])
        result = 'Сохранено.'
    elif command == '/quotes':
        quotes = Quote.objects.filter(reader=reader).select_related('book').order_by('-created_at')[:30]
        result = '\n\n'.join(f'«{q.text}»\n— {q.book.title}' for q in quotes) or 'Цитат пока нет. /quote ID текст'
    elif command == '/recommend':
        result = 'Подборка по жанрам ваших любимых книг и оценкам читателей:\n' + ('\n'.join(f'{b.pk}. {b.title} — {b.author}' for b in recommendations(reader)) or 'Вы уже добавили все книги каталога.')
    elif command == '/top':
        books = Book.objects.filter(owner__isnull=True).annotate(score=Avg('entry__rating')).filter(score__isnull=False).order_by('-score', 'title')[:15]
        result = '\n'.join(f'{b.pk}. {b.title} · {b.score:.1f}/5' for b in books) or 'Оценок пока нет.'
    elif command == '/forecast': result = forecast(Entry.objects.get(reader=reader, book_id=int(args)))
    elif command == '/download':
        book = visible.get(pk=int(args))
        if not book.file and not book.telegram_file_id and book.download_url:
            from .miniapp_files import prepare_book_file
            prepare_book_file(book)
            book.refresh_from_db()
        if book.telegram_file_id:
            telegram_file_id = book.telegram_file_id
            result = 'Книга отправлена.'
        elif not book.file: result = 'Для этой книги файл недоступен.'
        elif book.file.size > 49*1024*1024: result = 'Файл слишком большой для отправки ботом.'
        else:
            document_path = Path(book.file.path)
            document_name = os.path.basename(book.file.name)
            result = 'Книга отправлена.'
    else: result = 'Неизвестная команда. /help — список команд.'
    return Reply(result, reader.pk, document_path, document_name, telegram_file_id)


@transaction.atomic
def create_personal_book(reader, args, file_id='', file_name=''):
    from .online import valid_link
    fields = [field.strip() for field in args.split('|')]
    if len(fields) not in (3, 4):
        raise ValueError('Нужны название, автор, страницы и необязательная ссылка.')
    title, author, pages = fields[:3]
    if not title or len(title) > 250 or not author or len(author) > 200:
        raise ValueError('Проверьте название и автора.')
    pages = int(pages)
    if not 1 <= pages <= 100000:
        raise ValueError('Страницы: 1–100000.')
    url = valid_link(fields[3]) if len(fields) == 4 and fields[3] else ''
    book = Book.objects.create(owner=reader, title=title, author=author, pages=pages,
                               genre='Личная книга', online_url=url,
                               telegram_file_id=file_id, telegram_file_name=file_name[:250])
    Entry.objects.create(reader=reader, book=book)
    return book


def process_attachment(telegram_id, name, caption, file_id, file_name):
    close_old_connections()
    try:
        reader, _ = Reader.objects.get_or_create(telegram_id=telegram_id, defaults={'name': name[:200]})
        log_event('attachment', reader=reader, source='bot', detail=caption[:2000])
        if reader.is_blocked:
            log_event('blocked', reader=reader, source='bot', result='denied')
            return Reply('Доступ заблокирован администратором.', reader.pk)
        try:
            with transaction.atomic():
                reply = attachment_reply(reader, caption, file_id, file_name)
                log_event('validation' if reply.outcome == 'error' else 'command', reader=reader, source='bot',
                    result=reply.outcome, detail=reply.text if reply.outcome == 'error' else 'Обработан файл книги',
                    metadata={'file_name': file_name[:250]})
                return reply
        except (ValueError, TypeError) as error:
            log_event('validation', reader=reader, source='bot', result='error', detail=str(error))
            return Reply('Проверьте подпись: /new название | автор | страниц | ссылка (необязательно)', reader.pk, outcome='error')
        except Exception as error:
            system_event('bot_error', exception_detail(error), component='bot', reader=reader)
            return Reply('Не удалось выполнить действие. Попробуйте ещё раз.', reader.pk, outcome='error')
    finally:
        close_old_connections()


def attachment_reply(reader, caption, file_id, file_name):
    from .interface import handle_attachment
    reply = handle_attachment(reader, file_id, file_name)
    if reply is not None:
        return reply
    parts = caption.strip().split(maxsplit=1)
    if len(parts) != 2 or parts[0].split('@')[0].lower() != '/new':
        return Reply('Чтобы добавить файл, нажмите «➕ Добавить свою» в меню. Я спрошу название, автора и число страниц, а затем попрошу прислать файл.', reader.pk)
    if Path(file_name).suffix.lower() not in ('.pdf', '.epub', '.fb2', '.txt'):
        return Reply('Поддерживаются PDF, EPUB, FB2 и TXT.', reader.pk, outcome='error')
    book = create_personal_book(reader, parts[1], file_id, file_name)
    return Reply(f'«{book.title}»: личная книга добавлена. /download {book.pk}', reader.pk)
