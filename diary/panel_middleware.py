from .audit import system_event, exception_detail


class PanelExceptionMiddleware:
    """Register unhandled site errors without logging credentials or request bodies."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        from django.core.exceptions import PermissionDenied
        from django.http import Http404
        if isinstance(exception, (PermissionDenied, Http404)):
            system_event('access', type(exception).__name__, component='site', result='denied')
        else:
            system_event('error', exception_detail(exception), component='site')
        return None
