"""Bounded, structured audit records shared by bot, Mini App and staff panel."""
import logging
import re
import uuid
from datetime import timedelta
from django.conf import settings
from django.db import DatabaseError
from django.utils import timezone
from .models import Activity, Reader, ComponentState

logger = logging.getLogger(__name__)
LABELS = {
    'session': 'Вход в Mini App', 'search': 'Поиск книг', 'book_detail': 'Просмотр книги',
    'content': 'Открытие книги', 'position': 'Позиция чтения', 'notes': 'Заметки',
    'note_detail': 'Изменение заметки', 'books': 'Загрузка личной книги',
    'add_to_library': 'Добавление в библиотеку', 'progress': 'Прогресс чтения',
    'profile': 'Цель чтения', 'book_status': 'Статус книги', 'book_rating': 'Оценка книги',
    'issue_download': 'Ссылка скачивания', 'download': 'Передача файла',
    'moderation': 'Модерация', 'edit': 'Изменение данных', 'delete': 'Удаление данных',
    'blocked': 'Доступ заблокирован', 'access': 'Отказ доступа', 'error': 'Ошибка',
    'input': 'Входящее сообщение', 'attachment': 'Входящий файл',
    'reply': 'Ответ бота', 'validation': 'Ошибка ввода', 'bot_error': 'Ошибка бота',
    'startup': 'Запуск компонента', 'shutdown': 'Остановка компонента',
    'command': 'Действие бота',
}
SOURCES = {'bot': 'Бот', 'miniapp': 'Mini App', 'admin': 'Администратор',
           'system': 'Система', 'legacy': 'Историческое событие'}
RESULTS = {'ok': 'Успешно', 'error': 'Ошибка', 'denied': 'Отказ'}
SENSITIVE = {'password', 'token', 'ticket', 'initdata', 'init_data', 'authorization', 'hash', 'secret'}


def redact(value):
    if isinstance(value, dict):
        return {str(k)[:100]: '[скрыто]' if any(x in str(k).lower() for x in SENSITIVE)
                else redact(v) for k, v in list(value.items())[:50]}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value[:50]]
    if not isinstance(value, str):
        return value if value is None or isinstance(value, (bool, int, float)) else str(value)[:300]
    token = settings.TELEGRAM_BOT_TOKEN
    if token:
        value = value.replace(token, '[скрыто]')
    value = re.sub(r'\b\d{5,}:[A-Za-z0-9_-]{15,}', '[скрыто]', value)
    value = re.sub(r'(?i)(ticket|token|password|init_?data|hash|secret)([=:]\s*)[^\s&]+', r'\1\2[скрыто]', value)
    return value[:4000]


def log_event(action, *, reader=None, source='system', result='ok', detail='', actor=None,
              object_type='', object_id='', metadata=None, correlation_id='', dedupe_seconds=0):
    now = timezone.now()
    data = redact(metadata or {})
    fields = dict(reader=reader, source=source, result=result, code=action,
                  action=LABELS.get(action, action)[:100], detail=redact(detail), actor=actor,
                  object_type=object_type[:40], object_id=str(object_id)[:100], metadata=data,
                  correlation_id=correlation_id or str(uuid.uuid4()))
    row = None
    if dedupe_seconds:
        rows = Activity.objects.filter(reader=reader, code=action, source=source, result=result,
                                       object_type=object_type, object_id=str(object_id),
                                       created_at__gte=now-timedelta(seconds=dedupe_seconds))
        if action == 'search':
            rows = rows.filter(detail=fields['detail'])
        row = rows.first()
    if row:
        data['count'] = row.metadata.get('count', 1) + 1
        row.metadata, row.detail = data, fields['detail']
        if correlation_id:
            row.correlation_id = correlation_id
        row.save(update_fields=['metadata', 'detail', 'updated_at', 'correlation_id'])
    else:
        row = Activity.objects.create(**fields)
    if reader is not None and source in ('bot', 'miniapp'):
        Reader.objects.filter(pk=reader.pk).update(last_active_at=now)
    return row


def system_event(action, detail='', *, component='', result='error', correlation_id='', reader=None):
    """No raw exception messages, no recursion if database diagnostics fail."""
    try:
        return log_event(action, detail=detail, reader=reader, source='system', result=result,
                         object_type='component', object_id=component,
                         correlation_id=correlation_id, dedupe_seconds=60)
    except DatabaseError:
        logger.error('Не удалось сохранить системное событие (%s)', action)


def heartbeat(component, status='ok', detail=''):
    try:
        ComponentState.objects.update_or_create(component=component,
            defaults={'status': status, 'detail': redact(detail)[:300], 'last_seen': timezone.now()})
    except DatabaseError:
        logger.error('Не удалось обновить состояние компонента')


def component_status():
    now = timezone.now()
    result = {key: {'status': 'unknown', 'detail': 'Нет свежих данных', 'last_seen': None}
              for key in ('bot', 'tunnel')}
    result['site'] = {'status': 'ok', 'detail': 'Сайт отвечает', 'last_seen': now}
    for row in ComponentState.objects.all():
        fresh = now - row.last_seen <= timedelta(seconds=90)
        result[row.component] = {'status': row.status if fresh else 'unknown',
            'detail': row.detail if fresh else 'Нет свежих данных', 'last_seen': row.last_seen}
    return result


def exception_detail(error):
    """Stack locations without exception text, locals, request headers or URLs."""
    from pathlib import Path
    import traceback
    frames = traceback.extract_tb(error.__traceback__)
    return type(error).__name__ + '\n' + '\n'.join(
        f'{Path(frame.filename).name}:{frame.lineno} · {frame.name}' for frame in frames[-12:])
