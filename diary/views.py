"""Staff-only monitoring and explicit, audited moderation operations."""
from datetime import timedelta, datetime, time
from functools import wraps
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.forms.models import model_to_dict
from django.http import JsonResponse, HttpResponseBadRequest
from django.shortcuts import render, get_object_or_404, redirect
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST
from .models import Reader, Book, Entry, Activity, ReadingSession, Quote, Goal
from .audit import log_event, component_status, SOURCES, RESULTS, LABELS, redact
from .panel_forms import ReasonForm, EntryForm, QuoteForm, GoalForm


def panel_access(*permissions, api=False):
    def decorate(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated or not request.user.is_active or not request.user.is_staff:
                if api:
                    return JsonResponse({'error': 'Требуется вход администратора.'}, status=403)
                return staff_member_required(view)(request, *args, **kwargs)
            if not request.user.has_perms(permissions):
                raise PermissionDenied
            response = view(request, *args, **kwargs)
            response['Cache-Control'] = 'no-store'
            return response
        return wrapped
    return decorate


def event_rows(request, queryset):
    can_diagnose = request.user.has_perm('diary.view_diagnostics')
    rows = []
    for event in queryset:
        diagnostic = event.source == 'system' or event.code == 'bot_error'
        rows.append({'event': event, 'source_label': SOURCES.get(event.source, event.source),
                     'result_label': RESULTS.get(event.result, event.result),
                     'detail': redact(event.detail) if can_diagnose or not diagnostic else 'Технические подробности скрыты',
                     'metadata': redact(event.metadata) if can_diagnose or not diagnostic else {},
                     'show_technical': can_diagnose})
    return rows


def filtered_events(request, system=False):
    rows = Activity.objects.select_related('reader', 'actor').all()
    if system:
        rows = rows.filter(Q(source='system') | Q(result='error'))
    q = request.GET.get('q', '').strip()[:200]
    if q:
        cond = Q(reader__name__icontains=q) | Q(action__icontains=q)
        if q.isdecimal() and len(q) < 20 and int(q) < 2**63:
            cond |= Q(reader__telegram_id=q)
        rows = rows.filter(cond)
    for key in ('source', 'result', 'code'):
        value = request.GET.get(key, '')[:100]
        if value:
            rows = rows.filter(**{key: value})
    reader = request.GET.get('reader', '')
    if reader.isdecimal() and len(reader) < 15:
        rows = rows.filter(reader_id=reader)
    for key, lookup in (('start', 'created_at__gte'), ('end', 'created_at__lt')):
        try:
            day = parse_date(request.GET.get(key, ''))
        except ValueError:
            day = None
        if day:
            if key == 'end':
                rows = rows.filter(created_at__date__lte=day)
            else:
                rows = rows.filter(**{lookup: timezone.make_aware(datetime.combine(day, time.min))})
    return rows


def overview_data():
    from .miniapp_notes import available_library_books
    today = timezone.now() - timedelta(hours=24)
    return {'reader_count': Reader.objects.count(), 'book_count': available_library_books(Book.objects.all()).count(),
            'daily_count': Activity.objects.filter(created_at__gte=today).count(),
            'error_count': Activity.objects.filter(created_at__gte=today, result='error').count(),
            'components': component_status()}


@panel_access('diary.view_reader', 'diary.view_activity')
def dashboard(request):
    start = timezone.localdate() - timedelta(days=13)
    counts = {r['day']: r['count'] for r in Activity.objects.filter(created_at__date__gte=start)
              .annotate(day=TruncDate('created_at')).values('day').annotate(count=Count('id'))}
    maximum = max(counts.values(), default=1) or 1
    chart = [{'day': start + timedelta(days=i), 'count': counts.get(start + timedelta(days=i), 0),
              'height': max(2, counts.get(start + timedelta(days=i), 0) / maximum * 100)} for i in range(14)]
    return render(request, 'diary/panel/overview.html', {
        **overview_data(), 'section': 'overview', 'title': 'Обзор', 'chart': chart,
        'events': event_rows(request, Activity.objects.select_related('reader', 'actor')[:15])})


@panel_access('diary.view_activity')
def events(request, system=False):
    page = Paginator(filtered_events(request, system), 50).get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'diary/panel/events.html', {
        'title': 'Системные события' if system else 'Журнал действий',
        'section': 'system' if system else 'events', 'events': event_rows(request, page),
        'page_obj': page, 'querystring': params.urlencode(), 'sources': SOURCES,
        'results': RESULTS, 'codes': LABELS})


@panel_access('diary.view_reader')
def users(request):
    rows = Reader.objects.order_by('-created_at', '-pk')
    query = request.GET.get('q', '').strip()[:200]
    if query:
        cond = Q(name__icontains=query)
        if query.isdecimal() and len(query) < 20 and int(query) < 2**63:
            cond |= Q(telegram_id=query)
        rows = rows.filter(cond)
    blocked = request.GET.get('blocked')
    if blocked in ('0', '1'):
        rows = rows.filter(is_blocked=blocked == '1')
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'diary/panel/users.html', {'title': 'Пользователи', 'section': 'users',
        'page_obj': Paginator(rows, 50).get_page(request.GET.get('page')), 'querystring': params.urlencode()})


@panel_access('diary.view_reader')
def user_detail(request, pk):
    reader = get_object_or_404(Reader, pk=pk)
    page = lambda rows, key: Paginator(rows, 20).get_page(request.GET.get(key))
    context = {'title': reader.name, 'section': 'users', 'reader': reader, 'reason_form': ReasonForm()}
    for name, model, permission in (('entries', Entry, 'entry'), ('notes', Quote, 'quote'), ('goals', Goal, 'goal')):
        if request.user.has_perm(f'diary.view_{permission}'):
            rows = model.objects.filter(reader=reader).order_by('-pk')
            if model in (Entry, Quote):
                rows = rows.select_related('book')
            context[name] = page(rows, name + '_page')
    if request.user.has_perm('diary.view_activity'):
        history = page(Activity.objects.filter(reader=reader).select_related('reader', 'actor'), 'events_page')
        context.update(events=event_rows(request, history), history=history)
    return render(request, 'diary/panel/user.html', context)


@panel_access('diary.change_reader')
@require_POST
def toggle_user(request, pk):
    form = ReasonForm(request.POST)
    blocked = request.POST.get('blocked')
    if not form.is_valid() or blocked not in ('0', '1'):
        return HttpResponseBadRequest('Укажите причину и требуемое состояние доступа.')
    with transaction.atomic():
        reader = get_object_or_404(Reader.objects.select_for_update(), pk=pk)
        before = reader.is_blocked
        reader.is_blocked = blocked == '1'
        reader.save(update_fields=['is_blocked'])
        log_event('moderation', reader=reader, actor=request.user, source='admin',
            detail='Блокировка' if reader.is_blocked else 'Разблокировка', object_type='reader', object_id=reader.pk,
            metadata={'before': {'is_blocked': before}, 'after': {'is_blocked': reader.is_blocked}, 'reason': form.cleaned_data['reason']})
    messages.success(request, 'Доступ пользователя обновлён.')
    return redirect('panel_user', pk=pk)


EDITABLE = {'entry': (Entry, EntryForm), 'quote': (Quote, QuoteForm), 'goal': (Goal, GoalForm)}


def snapshot(obj):
    data = model_to_dict(obj)
    return {k: str(v) if isinstance(v, (datetime,)) else v for k, v in data.items()}


@panel_access('diary.view_reader')
def edit_object(request, pk, kind, object_pk, delete=False):
    if kind not in EDITABLE:
        from django.http import Http404
        raise Http404
    model, form_class = EDITABLE[kind]
    if not request.user.has_perms([f'diary.view_{kind}', f'diary.{"delete" if delete else "change"}_{kind}']):
        raise PermissionDenied
    with transaction.atomic():
        reader = get_object_or_404(Reader, pk=pk)
        obj = get_object_or_404(model.objects.select_for_update(), pk=object_pk, reader=reader)
        before = snapshot(obj)
        form = ReasonForm(request.POST or None) if delete else form_class(request.POST or None, instance=obj)
        if request.method == 'POST' and form.is_valid():
            if delete and request.POST.get('confirm') != 'yes':
                form.add_error(None, 'Подтвердите удаление.')
            else:
                if delete:
                    obj.delete()
                else:
                    obj = form.save()
                log_event('delete' if delete else 'edit', reader=reader, source='admin', actor=request.user,
                    object_type=kind, object_id=object_pk, detail=str(obj)[:300],
                    metadata={'before': before, 'after': None if delete else snapshot(obj), 'reason': form.cleaned_data['reason']})
                messages.success(request, 'Запись удалена.' if delete else 'Изменения сохранены.')
                return redirect('panel_user', pk=pk)
        cascades = list(obj.sessions.all()) if delete and kind == 'entry' else []
        return render(request, 'diary/panel/edit.html', {'title': 'Удаление записи' if delete else 'Изменение записи',
            'section': 'users', 'reader': reader, 'obj': obj, 'form': form, 'delete': delete, 'sessions': cascades})


@panel_access('diary.view_activity', api=True)
def overview_api(request):
    mode = request.GET.get('mode', 'overview')
    if mode == 'overview':
        if not request.user.has_perm('diary.view_reader'):
            raise PermissionDenied
        data = overview_data()
        data['summary_html'] = render_to_string('diary/panel/summary.html', data, request=request)
        rows = Activity.objects.select_related('reader', 'actor')[:15]
    else:
        rows = filtered_events(request, mode == 'system')[:50]
        data = {}
    data['events_html'] = render_to_string('diary/panel/event_rows.html', {'events': event_rows(request, rows)}, request=request)
    data['updated_at'] = timezone.localtime().strftime('%H:%M:%S')
    return JsonResponse(data)
