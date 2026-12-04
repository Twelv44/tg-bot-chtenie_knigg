"""Short-lived file capabilities for Telegram's native download dialog."""
import io
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urlunsplit
from django.core import signing
from django.http import FileResponse, JsonResponse, Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.text import get_valid_filename
from django.core.exceptions import SuspiciousFileOperation
from django.views.decorators.http import require_http_methods
from .models import Reader
from .audit import log_event, system_event, exception_detail
from .miniapp_auth import api, ensure_reader_access, AccessError
from .miniapp_files import prepare_book_file
from .miniapp_links import miniapp_url
from .miniapp_notes import get_book

SALT = 'reading-diary-miniapp-download'
DOWNLOAD_TTL = 120
MIME = {'txt': 'text/plain', 'fb2': 'application/x-fictionbook+xml',
        'epub': 'application/epub+zip', 'pdf': 'application/pdf'}


def download_name(book, fmt):
    raw = (book.telegram_file_name or book.file.name or f'book-{book.pk}.{fmt}').replace('\\', '/')
    try:
        name = get_valid_filename(Path(raw).name)
        suffix = '.' + fmt
        return name[:-len(suffix)][:200-len(suffix)] + suffix if name.lower().endswith(suffix) else name[:200-len(suffix)] + suffix
    except SuspiciousFileOperation:
        return f'book-{book.pk}.{fmt}'


@api(['POST'], transactional=False)
def issue_download(request, reader, pk):
    book = get_book(reader, pk)
    result = prepare_book_file(book)
    ticket = signing.dumps({'reader': reader.pk, 'book': book.pk}, salt=SALT, compress=True)
    path = reverse('miniapp_download') + '?' + urlencode({'ticket': ticket})
    public = urlsplit(miniapp_url())
    url = urlunsplit((public.scheme, public.netloc, path.split('?')[0], path.split('?', 1)[1], '')) if public.scheme else request.build_absolute_uri(path)
    return JsonResponse({'url': url, 'file_name': download_name(book, result['format']), 'expires_in': DOWNLOAD_TTL})


@require_http_methods(['GET', 'HEAD'])
def download_file(request):
    reader = None
    try:
        ticket = request.GET.get('ticket', '')
        if len(ticket) > 4096:
            raise signing.BadSignature
        payload = signing.loads(ticket, salt=SALT, max_age=DOWNLOAD_TTL)
        reader = get_object_or_404(Reader, pk=payload['reader'])
        ensure_reader_access(reader)
        book = get_book(reader, payload['book'])
        result = prepare_book_file(book)
        response = FileResponse(io.BytesIO(result['data']), as_attachment=True,
                                filename=download_name(book, result['format']), content_type=MIME[result['format']])
        response['Access-Control-Allow-Origin'] = 'https://web.telegram.org'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition, Content-Length'
        response['Content-Security-Policy'] = "sandbox; default-src 'none'"
        if request.method == 'GET':
            log_event('download', reader=reader, source='miniapp', object_type='book', object_id=book.pk)
    except (signing.BadSignature, KeyError, TypeError):
        log_event('access', source='miniapp', result='denied', detail='Недействительная или истёкшая ссылка скачивания', dedupe_seconds=30)
        response = JsonResponse({'error': 'Ссылка истекла или недействительна. Нажмите «Скачать» ещё раз.'}, status=403)
    except AccessError as error:
        log_event('access', reader=reader, source='miniapp', result='denied', detail=str(error), dedupe_seconds=30)
        response = JsonResponse({'error': str(error)}, status=error.status)
    except Http404:
        log_event('access', reader=reader, source='miniapp', result='denied', detail='Книга недоступна для скачивания', dedupe_seconds=30)
        response = JsonResponse({'error': 'Книга недоступна.'}, status=404)
    except (ValueError, OSError) as error:
        system_event('error', exception_detail(error), component='download', reader=reader)
        response = JsonResponse({'error': 'Файл недоступен. Попробуйте скачать его через бота или загрузите своё издание.'}, status=400)
    response['Cache-Control'] = 'no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Referrer-Policy'] = 'no-referrer'
    return response
