from datetime import timedelta
from math import ceil
from django.db import transaction
from django.db.models import Sum, Avg, Count, Q
from django.utils import timezone
from .models import Book, Entry, ReadingSession

@transaction.atomic
def record_progress(reader, book_id, page, minutes):
    entry = Entry.objects.select_for_update().select_related('book').get(reader=reader, book_id=book_id)
    if not entry.page < page <= entry.book.pages:
        raise ValueError(f'Страница должна быть от {entry.page + 1} до {entry.book.pages}.')
    if not 1 <= minutes <= 1440:
        raise ValueError('Время должно быть от 1 до 1440 минут.')
    ReadingSession.objects.create(entry=entry, pages=page-entry.page, minutes=minutes)
    entry.page = page
    entry.status = 'finished' if page == entry.book.pages else 'reading'
    entry.finished_at = timezone.localdate() if entry.status == 'finished' else None
    entry.save()
    return entry

def forecast(entry, *, progress=None):
    remaining = entry.book.pages - entry.page
    if progress is not None:
        remaining = entry.book.pages * (1 - progress / 100)
    if remaining <= 0 or entry.status == 'finished':
        return 'Книга прочитана!'
    sessions = entry.sessions.all()
    totals = sessions.aggregate(pages=Sum('pages'), minutes=Sum('minutes'))
    if not totals['pages'] or not totals['minutes']:
        return 'Сначала запишите сеанс чтения: /progress ID страница минуты.'
    speed = totals['pages'] / totals['minutes']
    first = sessions.order_by('created_at').first().created_at.date()
    days = max(1, (timezone.localdate() - first).days + 1)
    daily = totals['pages'] / days
    estimated = timezone.localdate() + timedelta(days=ceil(remaining / daily))
    return f'Скорость: {speed:.1f} стр/мин. Осталось ~{ceil(remaining/speed)} минут. При текущей активности завершите примерно {estimated:%d.%m.%Y}. Оценка уточняется с каждым сеансом.'

def recommendations(reader):
    genres = list(Entry.objects.filter(reader=reader, rating__gte=4).values_list('book__genre', flat=True))
    if not genres:
        genres = list(Entry.objects.filter(reader=reader, status='reading').values_list('book__genre', flat=True))
    books = Book.objects.filter(Q(owner__isnull=True) | Q(owner=reader)).exclude(entry__reader=reader).annotate(score=Avg('entry__rating'), votes=Count('entry__rating'))
    if genres and books.filter(genre__in=genres).exists(): books = books.filter(genre__in=genres)
    return books.order_by('-score', '-votes', 'title')[:10]


@transaction.atomic
def set_book_status(reader, book_id, status):
    if not isinstance(status, str) or status not in dict(Entry.STATUSES):
        raise ValueError('Выберите корректный статус книги.')
    book = Book.objects.filter(Q(owner__isnull=True) | Q(owner=reader)).get(pk=book_id)
    entry, _ = Entry.objects.select_for_update().get_or_create(reader=reader, book=book)
    entry.status = status
    if status == 'finished':
        entry.page = book.pages
        entry.finished_at = entry.finished_at or timezone.localdate()
    else:
        entry.finished_at = None
    entry.save(update_fields=['status', 'page', 'finished_at'])
    return entry
