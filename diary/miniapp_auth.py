"""Authenticate Telegram Mini App calls without exposing bot credentials."""
from contextlib import nullcontext
import hashlib
import hmac
import json
import time
import uuid
from datetime import timedelta
from django.db import transaction
from django.utils import timezone
from .audit import log_event, system_event, redact, exception_detail
from functools import wraps
from urllib.parse import parse_qsl
from django.conf import settings
from django.http import JsonResponse, Http404
from django.views.decorators.csrf import csrf_exempt
from .models import Reader


class AccessError(Exception):
    def __init__(self, message, status=401):
        self.status = status
        super().__init__(message)


def authenticate_reader(request):
    raw = request.headers.get('X-Telegram-Init-Data', '')
    if not raw and settings.DEBUG and settings.MINI_APP_DEV_READER_ID:
        reader = Reader.objects.filter(telegram_id=settings.MINI_APP_DEV_READER_ID).first()
        if reader is None:
            raise AccessError('Создайте тестового читателя перед локальным запуском.')
    else:
        try:
            if not raw or len(raw) > 16384 or not settings.TELEGRAM_BOT_TOKEN:
                raise ValueError
            pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True, max_num_fields=30)
            values = dict(pairs)
            if len(values) != len(pairs):
                raise ValueError
            received = values.pop('hash')
            secret = hmac.new(b'WebAppData', settings.TELEGRAM_BOT_TOKEN.encode(), hashlib.sha256).digest()
            expected = hmac.new(secret, '\n'.join(f'{k}={v}' for k, v in sorted(values.items())).encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected, received):
                raise ValueError
            age = time.time() - int(values['auth_date'])
            if age > 3600 or age < -30:
                raise ValueError
            user = json.loads(values['user'])
            if not isinstance(user, dict) or type(user.get('id')) is not int or not 0 < user['id'] < 2**63:
                raise ValueError
            name = user.get('first_name', 'Читатель')
            if not isinstance(name, str):
                raise ValueError
        except (ValueError, KeyError, TypeError, UnicodeError):
            raise AccessError('Откройте приложение заново кнопкой в боте.') from None
        reader, _ = Reader.objects.get_or_create(telegram_id=user['id'], defaults={'name': name[:200]})
    request.audit_reader = reader
    ensure_reader_access(reader)
    return reader


def ensure_reader_access(reader):
    allowed = settings.MINI_APP_ALLOWED_TELEGRAM_ID
    if allowed and str(reader.telegram_id) != str(allowed):
        raise AccessError('Это личная библиотека. Вход доступен только владельцу.', 403)
    if reader.is_blocked:
        raise AccessError('Доступ заблокирован администратором.', 403)


def api(methods, *, transactional=True):
    def decorate(view):
        @csrf_exempt  # Each request authenticates with signed initData, never ambient cookies.
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            try:
                reader = authenticate_reader(request)
                if request.method not in methods:
                    response = JsonResponse({'error': 'Метод не поддерживается.'}, status=405)
                    response['Allow'] = ', '.join(methods)
                else:
                    correlation = str(uuid.uuid4())
                    request.audit_correlation = correlation
                    # Remote file downloads must not hold SQLite locks while waiting on the network.
                    with transaction.atomic() if transactional else nullcontext():
                        if not reader.last_miniapp_active_at or timezone.now() - reader.last_miniapp_active_at > timedelta(minutes=30):
                            log_event('session', reader=reader, source='miniapp', correlation_id=correlation)
                        values = {}
                        if request.method != 'GET':
                            if request.content_type == 'application/json':
                                try:
                                    body = json.loads(request.body or b'{}')
                                except (ValueError, UnicodeError):
                                    body = {}
                            else:
                                body = request.POST
                            if isinstance(body, dict):
                                keys = ('status', 'rating', 'page', 'minutes', 'goal', 'title', 'author', 'pages',
                                        'book_id', 'text', 'comment', 'tags', 'locator')
                                values = {key: body[key] for key in keys if key in body}
                        response = view(request, reader, *args, **kwargs)
                        code = view.__name__
                        query = request.GET.get('q', '')[:200]
                        tracked = request.method != 'GET' or code in ('book_detail', 'content') or (code == 'books' and query)
                        if tracked:
                            code = 'search' if code == 'books' and request.method == 'GET' else code
                            object_type = 'quote' if code in ('notes', 'note_detail') else 'book' if 'pk' in kwargs or code == 'books' else ''
                            object_id = kwargs.get('pk', '')
                            if response.status_code == 201 and code in ('books', 'notes'):
                                object_id = json.loads(response.content).get('id', '')
                            log_event(code, reader=reader, source='miniapp',
                                object_type=object_type, object_id=object_id, detail=query if code == 'search' else '',
                                metadata={'method': request.method, 'values': values}, correlation_id=correlation,
                                dedupe_seconds=300 if code == 'position' else 30 if code == 'search' else 0)
                        Reader.objects.filter(pk=reader.pk).update(last_active_at=timezone.now(), last_miniapp_active_at=timezone.now())
            except AccessError as error:
                log_event('access', reader=getattr(request, 'audit_reader', None), source='miniapp',
                          result='denied', detail=str(error), dedupe_seconds=30)
                response = JsonResponse({'error': str(error)}, status=error.status)
            except Http404:
                log_event('access', reader=getattr(request, 'audit_reader', None), source='miniapp', result='denied', detail='Запись не найдена', dedupe_seconds=30)
                response = JsonResponse({'error': 'Запись не найдена или недоступна.'}, status=404)
            except (ValueError, TypeError, UnicodeError) as error:
                log_event('validation', reader=getattr(request, 'audit_reader', None), source='miniapp', result='error', detail=str(error))
                response = JsonResponse({'error': redact(str(error)) or 'Проверьте введённые данные.'}, status=400)
            except Exception as error:
                system_event('error', exception_detail(error), component='miniapp', correlation_id=getattr(request, 'audit_correlation', ''), reader=getattr(request, 'audit_reader', None))
                response = JsonResponse({'error': 'Не удалось выполнить действие. Попробуйте ещё раз.'}, status=500)
            response['Cache-Control'] = 'no-store'
            response['X-Content-Type-Options'] = 'nosniff'
            return response
        return wrapped
    return decorate
