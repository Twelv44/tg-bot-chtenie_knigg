from django import forms
from django.contrib import admin
from django.forms.models import model_to_dict
from django.db.models import Q
from .models import Reader, Book, Entry, ReadingSession, Goal, Quote, Activity, ReadingPosition
from .audit import log_event
from .panel_forms import EntryForm, QuoteForm, GoalForm

admin.site.site_header = 'Читатель · Управление'
admin.site.site_title = 'Читатель'
admin.site.index_title = 'Управление библиотекой'
admin.site.index_template = 'admin/library_index.html'


def audit_snapshot(obj):
    # Internal UI state and file credentials do not belong in the audit trail.
    return model_to_dict(obj, exclude=['ui_state', 'telegram_file_id', 'last_miniapp_active_at'])


def object_reader(obj):
    if isinstance(obj, Reader):
        return obj
    if isinstance(obj, ReadingSession):
        return obj.entry.reader
    return getattr(obj, 'reader', None) or getattr(obj, 'owner', None)


class AuditModelForm(forms.ModelForm):
    reason = forms.CharField(label='Причина изменения', max_length=500, widget=forms.Textarea(attrs={'rows': 2}))


class AuditedAdmin(admin.ModelAdmin):
    form = AuditModelForm
    actions = None
    delete_confirmation_template = 'admin/audit_delete.html'

    def delete_view(self, request, object_id, extra_context=None):
        if request.method == 'POST' and request.POST.get('post') and not request.POST.get('reason', '').strip():
            from django.http import HttpResponseBadRequest
            return HttpResponseBadRequest('Укажите причину удаления.')
        return super().delete_view(request, object_id, extra_context)

    def save_model(self, request, obj, form, change):
        previous = self.model.objects.filter(pk=obj.pk).first() if change else None
        before = audit_snapshot(previous) if previous else None
        super().save_model(request, obj, form, change)
        log_event('edit', reader=object_reader(obj), actor=request.user, source='admin',
                  object_type=obj._meta.model_name, object_id=obj.pk,
                  detail='Django Admin: изменение' if change else 'Django Admin: создание',
                  metadata={'before': before, 'after': audit_snapshot(obj), 'reason': form.cleaned_data['reason']})

    def delete_model(self, request, obj):
        log_event('delete', reader=object_reader(obj), actor=request.user, source='admin',
                  object_type=obj._meta.model_name, object_id=obj.pk,
                  detail='Удаление через Django Admin с подтверждением', metadata={'before': audit_snapshot(obj), 'after': None, 'reason': request.POST.get('reason', '')[:500]})
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            log_event('delete', reader=object_reader(obj), actor=request.user, source='admin',
                      object_type=obj._meta.model_name, object_id=obj.pk,
                      detail='Групповое удаление через Django Admin с подтверждением',
                      metadata={'before': audit_snapshot(obj), 'after': None, 'reason': request.POST.get('reason', '')[:500]})
        super().delete_queryset(request, queryset)


@admin.register(Reader)
class ReaderAdmin(AuditedAdmin):
    list_display = ['name', 'telegram_id', 'is_blocked', 'created_at', 'last_active_at']
    search_fields = ['name', 'telegram_id']
    list_filter = ['is_blocked']
    readonly_fields = ['last_active_at', 'last_miniapp_active_at']
    fieldsets = (
        ('Читатель', {'fields': ('name', 'telegram_id', 'is_blocked')}),
        ('Последняя активность', {'fields': ('last_active_at', 'last_miniapp_active_at'), 'classes': ('collapse',)}),
        ('Сохранение', {'fields': ('reason',)}),
    )

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Book)
class BookAdmin(AuditedAdmin):
    list_display = ['title', 'author', 'genre', 'pages', 'owner']
    search_fields = ['title', 'author']
    list_filter = ['genre']
    show_full_result_count = False

    def get_queryset(self, request):
        rows = super().get_queryset(request)
        if request.resolver_match and request.resolver_match.url_name == 'diary_book_changelist':
            from .miniapp_notes import available_library_books
            return available_library_books(rows)
        return rows

    fieldsets = (
        ('О книге', {'fields': ('title', 'author', 'genre', 'pages', 'description')}),
        ('Чтение', {'fields': ('file', 'online_url')}),
        ('Дополнительно', {'fields': ('owner', 'tags', 'source_url', 'download_url', 'telegram_file_id', 'telegram_file_name'), 'classes': ('collapse',)}),
        ('Сохранение', {'fields': ('reason',)}),
    )


@admin.register(Activity)
class ActivityAdmin(admin.ModelAdmin):
    list_display = ['created_at', 'reader', 'source', 'action', 'result', 'actor']
    list_filter = ['source', 'result', 'code']
    search_fields = ['detail', 'reader__name', 'reader__telegram_id']
    readonly_fields = [field.name for field in Activity._meta.fields]
    actions = None

    def get_queryset(self, request):
        rows = super().get_queryset(request)
        if not request.user.has_perm('diary.view_diagnostics'):
            rows = rows.exclude(Q(source='system') | Q(code='bot_error'))
        return rows

    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False
    def has_delete_permission(self, request, obj=None): return False


class UserLibraryBookFilter(admin.RelatedFieldListFilter):
    def field_choices(self, field, request, model_admin):
        books = Book.objects.filter(entry__isnull=False).distinct().order_by('title', 'pk')
        return [(book.pk, str(book)) for book in books]

    def has_output(self):
        return bool(self.lookup_choices)


@admin.register(Quote)
class QuoteAdmin(AuditedAdmin):
    class form(QuoteForm):
        class Meta(QuoteForm.Meta):
            fields = '__all__'
    list_display = ['title', 'book', 'reader', 'created_at']
    search_fields = ['title', 'text', 'comment', 'book__title']
    list_filter = [('book', UserLibraryBookFilter)]


@admin.register(Entry)
class EntryAdmin(AuditedAdmin):
    class form(EntryForm):
        class Meta(EntryForm.Meta):
            fields = '__all__'
    list_display = ['reader', 'book', 'status', 'page']

    def save_model(self, request, obj, form, change):
        # Apply the same finish/date semantics as the panel form.
        obj = form.save(commit=False)
        super().save_model(request, obj, form, change)


@admin.register(Goal)
class GoalAdmin(AuditedAdmin):
    class form(GoalForm):
        class Meta(GoalForm.Meta):
            fields = '__all__'
    list_display = ['reader', 'year', 'books']


admin.site.register([ReadingSession, ReadingPosition], AuditedAdmin)
