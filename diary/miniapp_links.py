"""Optional, validated Mini App launch URLs shared by UI and transport."""
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from django.conf import settings


def miniapp_url(book_id=None, view=None):
    try:
        parts = urlsplit(settings.TELEGRAM_MINI_APP_URL)
        if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.fragment:
            return ''
        query = dict(parse_qsl(parts.query))
        query.pop('book', None)
        query.pop('view', None)
        if book_id is not None:
            query['book'] = str(int(book_id))
        if view:
            query['view'] = view
        return urlunsplit((parts.scheme, parts.netloc, parts.path or '/app/', urlencode(query), ''))
    except (ValueError, TypeError):
        return ''
