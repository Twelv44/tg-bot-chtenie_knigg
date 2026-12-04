from datetime import timedelta
from unittest.mock import patch
from django.test import TestCase, override_settings, Client
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.utils import timezone
from .models import Reader, Book, Entry, Activity, Quote


class AuditTests(TestCase):
    def setUp(self):
        self.reader = Reader.objects.create(telegram_id=501, name='Анна')

    def test_dedupe_keeps_latest_detail_without_losing_event_count(self):
        from .audit import log_event
        for detail in ('стр. 1', 'стр. 2'):
            log_event('position', reader=self.reader, source='miniapp', detail=detail,
                      object_type='book', object_id='1', dedupe_seconds=300)
        self.assertEqual(Activity.objects.count(), 1)
        self.assertEqual(Activity.objects.get().detail, 'стр. 2')
        self.assertEqual(Activity.objects.get().metadata['count'], 2)
        self.reader.refresh_from_db()
        self.assertIsNotNone(self.reader.last_active_at)

    @override_settings(TELEGRAM_BOT_TOKEN='12345:SECRET')
    def test_secrets_are_redacted_recursively(self):
        from .audit import log_event
        row = log_event('error', detail='token 12345:SECRET https://a.test/?ticket=SIGNED',
                        metadata={'password': 'private', 'nested': {'initData': 'signed', 'text': '12345:SECRET'}})
        rendered = row.detail + str(row.metadata)
        for value in ('12345:SECRET', 'SIGNED', 'private', 'signed'):
            self.assertNotIn(value, rendered)

    def test_old_events_and_heartbeat_expiry(self):
        from .audit import heartbeat, component_status
        row = Activity.objects.create(action='Старое событие')
        self.assertEqual(row.source, 'legacy')
        heartbeat('bot', 'ok', 'Polling')
        self.assertEqual(component_status()['bot']['status'], 'ok')
        from .models import ComponentState
        ComponentState.objects.update(last_seen=timezone.now() - timedelta(minutes=3))
        self.assertEqual(component_status()['bot']['status'], 'unknown')

    def test_diagnostic_failure_does_not_raise_or_recurse(self):
        from .audit import system_event
        from django.db import OperationalError
        with patch('diary.audit.log_event', side_effect=OperationalError('unavailable')) as write:
            system_event('error', 'Failure')
        self.assertEqual(write.call_count, 1)


@override_settings(DEBUG=True, MINI_APP_DEV_READER_ID='501')
class InstrumentationTests(TestCase):
    def setUp(self):
        self.reader = Reader.objects.create(telegram_id=501, name='Анна')
        self.book = Book.objects.create(title='Книга', author='Автор', pages=100)
        self.entry = Entry.objects.create(reader=self.reader, book=self.book)

    def test_miniapp_mutation_and_session_are_audited(self):
        url = f'/app/api/books/{self.book.pk}/status/'
        self.assertEqual(self.client.patch(url, {'status': 'reading'}, content_type='application/json').status_code, 200)
        self.client.get('/app/api/profile/')
        self.assertEqual(Activity.objects.filter(code='session').count(), 1)
        event = Activity.objects.get(code='book_status')
        self.assertEqual(event.source, 'miniapp')
        self.assertEqual(event.object_id, str(self.book.pk))

    def test_blocked_access_is_audited_and_does_not_mutate(self):
        self.reader.is_blocked = True
        self.reader.save()
        response = self.client.patch(f'/app/api/books/{self.book.pk}/status/', {'status': 'reading'}, content_type='application/json')
        self.assertEqual(response.status_code, 403)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, 'planned')
        self.assertTrue(Activity.objects.filter(result='denied', reader=self.reader).exists())

    def test_unexpected_error_rolls_back_and_hides_exception_secret(self):
        def fail(*args):
            Entry.objects.filter(pk=self.entry.pk).update(page=99)
            raise RuntimeError('SECRET-MESSAGE')
        with patch('diary.miniapp_views.serialize_book', side_effect=fail):
            response = self.client.patch(f'/app/api/books/{self.book.pk}/status/', {'status': 'reading'}, content_type='application/json')
        self.assertEqual(response.status_code, 500)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.page, 0)
        self.assertEqual(self.entry.status, 'planned')
        self.assertTrue(Activity.objects.filter(result='error').exists())
        self.assertNotIn('SECRET-MESSAGE', str(list(Activity.objects.values())))

    def test_bot_actions_have_source_and_blocked_result(self):
        from .bot_commands import process_message
        self.reader.is_blocked = True
        self.reader.save()
        process_message(501, 'Анна', '/add 1')
        self.assertTrue(Activity.objects.filter(source='bot', result='denied', reader=self.reader).exists())


class PanelTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('root', 'root@example.test', 'password')
        self.client.force_login(self.admin)
        self.reader = Reader.objects.create(telegram_id=501, name='Анна')
        self.other = Reader.objects.create(telegram_id=502, name='Борис')
        self.book = Book.objects.create(title='Книга', author='Автор', pages=100)
        self.entry = Entry.objects.create(reader=self.reader, book=self.book)

    def test_pages_and_poll_require_model_permissions(self):
        staff = get_user_model().objects.create_user('staff', is_staff=True)
        self.client.force_login(staff)
        for url in ('/', '/events/', '/users/', '/system/', '/panel/api/overview/'):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.client.logout()
        self.assertEqual(self.client.get('/panel/api/overview/').status_code, 403)

    def test_events_filter_all_history_and_paginate(self):
        from .audit import log_event
        for i in range(55):
            log_event('input', reader=self.reader, source='bot', detail=str(i))
        log_event('error', reader=self.other, source='system', result='error')
        response = self.client.get('/events/', {'q': '501', 'source': 'bot', 'page': 2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['page_obj']), 5)
        self.assertEqual(response.context['page_obj'].paginator.count, 55)
        self.assertNotContains(response, 'Борис')
        self.assertEqual(self.client.get('/events/', {'start': 'invalid'}).status_code, 200)

    def test_moderation_needs_reason_and_records_actor(self):
        url = f'/users/{self.reader.pk}/toggle/'
        self.assertEqual(self.client.post(url).status_code, 400)
        self.assertEqual(self.client.post(url, {'reason': 'Спам', 'blocked': '1'}).status_code, 302)
        self.reader.refresh_from_db()
        self.assertTrue(self.reader.is_blocked)
        event = Activity.objects.get(code='moderation')
        self.assertEqual(event.actor, self.admin)
        self.assertEqual(event.metadata['reason'], 'Спам')
        # An explicit desired state prevents a repeated form submission from unblocking.
        self.client.post(url, {'reason': 'Спам', 'blocked': '1'})
        self.reader.refresh_from_db()
        self.assertTrue(self.reader.is_blocked)

    def test_edit_is_validated_owned_and_audited(self):
        url = f'/users/{self.reader.pk}/entry/{self.entry.pk}/edit/'
        self.assertEqual(self.client.post(url, {'status': 'reading', 'page': 101, 'reason': 'Правка'}).status_code, 200)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.page, 0)
        self.client.post(url, {'status': 'reading', 'page': 25, 'reason': 'Исправление'})
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.page, 25)
        event = Activity.objects.get(code='edit')
        self.assertEqual(event.metadata['before']['page'], 0)
        self.assertEqual(event.metadata['after']['page'], 25)
        wrong = url.replace(f'/users/{self.reader.pk}/', f'/users/{self.other.pk}/')
        self.assertEqual(self.client.post(wrong, {'status': 'reading', 'page': 30, 'reason': 'x'}).status_code, 404)

    def test_delete_confirmation_and_audit_survive_object(self):
        url = f'/users/{self.reader.pk}/entry/{self.entry.pk}/delete/'
        self.assertContains(self.client.get(url), 'Подтвердить удаление')
        self.assertTrue(Entry.objects.filter(pk=self.entry.pk).exists())
        self.client.post(url, {'reason': 'Дубликат', 'confirm': 'yes'})
        self.assertFalse(Entry.objects.filter(pk=self.entry.pk).exists())
        self.assertTrue(Activity.objects.filter(code='delete', reader=self.reader).exists())

    def test_csrf_and_audit_immutability(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(f'/users/{self.reader.pk}/toggle/', {'reason': 'x', 'blocked': '1'}).status_code, 403)
        event = Activity.objects.create(action='Test')
        self.assertEqual(self.client.post(f'/admin/diary/activity/{event.pk}/delete/').status_code, 403)

    def test_diagnostics_are_hidden_without_diagnostic_permission(self):
        staff = get_user_model().objects.create_user('viewer', is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename='view_activity'))
        self.client.force_login(staff)
        Activity.objects.create(action='Ошибка', source='system', detail='PRIVATE-DIAGNOSTIC', result='error')
        self.assertNotContains(self.client.get('/system/'), 'PRIVATE-DIAGNOSTIC')


class DjangoAdminAuditTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser('root', 'root@example.test', 'password')
        self.client.force_login(self.user)
        self.reader = Reader.objects.create(telegram_id=501, name='Анна')
        self.book = Book.objects.create(title='Книга', author='Автор', pages=100)

    def test_django_admin_changes_are_also_audited(self):
        response = self.client.post(f'/admin/diary/book/{self.book.pk}/change/', {
            'title': 'Изменённая книга', 'author': 'Автор', 'genre': 'Роман', 'pages': 100,
            'tags': '[]', '_save': 'Сохранить', 'reason': 'Исправление названия'})
        self.assertEqual(response.status_code, 302)
        event = Activity.objects.get(code='edit', source='admin')
        self.assertEqual(event.actor, self.user)
        self.assertEqual(event.metadata['before']['title'], 'Книга')
        self.assertEqual(event.metadata['after']['title'], 'Изменённая книга')

    def test_reader_deletion_is_disabled(self):
        self.assertEqual(self.client.post(f'/admin/diary/reader/{self.reader.pk}/delete/').status_code, 403)


class AuditBoundaryTests(TestCase):
    def test_admin_inspection_does_not_mark_reader_as_active(self):
        from .audit import log_event
        reader = Reader.objects.create(telegram_id=808, name='Читатель')
        log_event('moderation', reader=reader, source='admin')
        reader.refresh_from_db()
        self.assertIsNone(reader.last_active_at)

    @override_settings(DEBUG=True, MINI_APP_DEV_READER_ID='808')
    def test_bot_activity_does_not_hide_first_miniapp_session(self):
        from .bot_commands import process_message
        process_message(808, 'Читатель', '/start')
        self.client.get('/app/api/profile/')
        self.assertEqual(Activity.objects.filter(code='session', source='miniapp').count(), 1)

    def test_extreme_filter_values_are_handled(self):
        user = get_user_model().objects.create_superuser('root', 'root@example.test', 'password')
        self.client.force_login(user)
        self.assertEqual(self.client.get('/events/', {'q': '9999999999999999999'}).status_code, 200)
        self.assertEqual(self.client.get('/events/', {'end': '9999-12-31'}).status_code, 200)


class BotAuditOutcomeTests(TestCase):
    def prepare_wizard(self):
        from .bot_commands import process_message
        for value in ('ui:new', 'Название', 'Автор', '100'):
            process_message(808, 'Читатель', value)
        return Reader.objects.get(telegram_id=808)

    def test_failed_attachment_rolls_back_created_book_and_records_error(self):
        from .bot_commands import process_attachment
        reader = self.prepare_wizard()
        with patch('diary.interface.book_card', side_effect=RuntimeError('private-token')):
            reply = process_attachment(808, 'Читатель', '', 'file-id', 'book.epub')
        self.assertFalse(Book.objects.filter(owner=reader).exists())
        reader.refresh_from_db()
        self.assertEqual(reader.ui_state['step'], 'new_source')
        self.assertTrue(Activity.objects.filter(code='bot_error', result='error', reader=reader).exists())
        self.assertNotIn('private-token', str(list(Activity.objects.values())))
        self.assertIn('Не удалось', reply.text)

    def test_successful_attachment_records_command(self):
        from .bot_commands import process_attachment
        reader = self.prepare_wizard()
        process_attachment(808, 'Читатель', '', 'file-id', 'book.epub')
        event = Activity.objects.filter(code='command', reader=reader).first()
        self.assertIn('файл', event.detail)
        self.assertEqual(event.metadata['file_name'], 'book.epub')

    def test_wizard_invalid_integer_is_not_logged_as_success(self):
        from .bot_commands import process_message
        for value in ('ui:new', 'Название', 'Автор'):
            process_message(808, 'Читатель', value)
        Activity.objects.all().delete()
        process_message(808, 'Читатель', 'abc')
        self.assertTrue(Activity.objects.filter(code='validation', result='error').exists())
        self.assertFalse(Activity.objects.filter(code='command', result='ok').exists())


class PanelGoalValidationTests(TestCase):
    def test_changing_goal_to_existing_year_shows_form_error(self):
        from .models import Goal
        user = get_user_model().objects.create_superuser('root', 'root@example.test', 'password')
        self.client.force_login(user)
        reader = Reader.objects.create(telegram_id=90, name='Анна')
        goal = Goal.objects.create(reader=reader, year=2026, books=12)
        Goal.objects.create(reader=reader, year=2027, books=20)
        response = self.client.post(f'/users/{reader.pk}/goal/{goal.pk}/edit/',
                                   {'year': 2027, 'books': 15, 'reason': 'Правка'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'уже существует')
        goal.refresh_from_db()
        self.assertEqual(goal.year, 2026)


@override_settings(DEBUG=True, MINI_APP_DEV_READER_ID='501')
class MiniappEventDetailsTests(TestCase):
    def test_changed_status_and_created_note_have_object_context(self):
        reader = Reader.objects.create(telegram_id=501, name='Анна')
        book = Book.objects.create(title='Книга', author='Автор', pages=100)
        Entry.objects.create(reader=reader, book=book)
        self.client.patch(f'/app/api/books/{book.pk}/status/', {'status': 'reading'}, content_type='application/json')
        self.assertEqual(Activity.objects.get(code='book_status').metadata['values']['status'], 'reading')
        response = self.client.post('/app/api/notes/', {'book_id': book.pk, 'text': 'Цитата'}, content_type='application/json')
        self.assertEqual(response.status_code, 201)
        event = Activity.objects.get(code='notes')
        self.assertEqual(event.object_type, 'quote')
        self.assertEqual(event.object_id, str(response.json()['id']))
        self.assertEqual(event.metadata['values']['book_id'], book.pk)


class DownloadAuditTests(TestCase):
    def test_invalid_ticket_is_logged_without_ticket_value(self):
        response = self.client.get('/app/download/', {'ticket': 'PRIVATE-CAPABILITY'})
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Activity.objects.filter(code='access', result='denied').exists())
        self.assertNotIn('PRIVATE-CAPABILITY', str(list(Activity.objects.values())))


class AdminLibraryAvailabilityTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser('catalog-admin', 'catalog@example.test', 'password')
        self.client.force_login(self.user)

    def test_book_list_hides_unavailable_titles_but_keeps_readable_books(self):
        missing = Book.objects.create(title='Metadata only hidden title', pages=100)
        Book.objects.create(title='Invalid link hidden title', pages=100, online_url='javascript:alert(1)')
        available = [
            Book.objects.create(title='Uploaded book', pages=100, file='books/upload.txt'),
            Book.objects.create(title='Telegram book', pages=100, telegram_file_id='file-id'),
            Book.objects.create(title='Online book', pages=100, online_url='https://example.org/read'),
            Book.objects.create(title='Gutenberg book', pages=100, download_url='https://www.gutenberg.org/ebooks/1342.txt.utf-8'),
        ]
        response = self.client.get('/admin/diary/book/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual({book.pk for book in response.context['cl'].result_list}, {book.pk for book in available})
        self.assertNotContains(response, missing.title)
        self.assertNotContains(response, 'Invalid link hidden title')
        self.assertEqual(self.client.get('/admin/diary/book/?q=Metadata').context['cl'].result_count, 0)
        self.assertTrue(Book.objects.filter(pk=missing.pk).exists())
        self.assertEqual(self.client.get(f'/admin/diary/book/{missing.pk}/change/').status_code, 200)

    def test_overview_counts_only_books_available_in_library(self):
        from .views import overview_data
        Book.objects.create(title='Unavailable', pages=100)
        Book.objects.create(title='Readable', pages=100, online_url='https://example.org/read')
        self.assertEqual(overview_data()['book_count'], 1)


class AdminBookFilterTests(TestCase):
    def test_quote_book_filter_contains_only_books_in_user_libraries(self):
        user = get_user_model().objects.create_superuser('filter-admin', 'filter@example.test', 'password')
        self.client.force_login(user)
        reader = Reader.objects.create(telegram_id=601, name='Reader')
        other = Reader.objects.create(telegram_id=602, name='Other')
        owned = Book.objects.create(title='Book in user libraries', pages=100)
        unused = Book.objects.create(title='Unused catalogue title', pages=100, online_url='https://example.org/read')
        Entry.objects.create(reader=reader, book=owned)
        Entry.objects.create(reader=other, book=owned)
        quote = Quote.objects.create(reader=reader, book=owned, text='Quote')
        response = self.client.get('/admin/diary/quote/')
        self.assertEqual(response.status_code, 200)
        choices = response.context['cl'].filter_specs[0].lookup_choices
        self.assertEqual([pk for pk, label in choices], [owned.pk])
        self.assertNotContains(response, unused.title)
        filtered = self.client.get('/admin/diary/quote/', {'book__id__exact': owned.pk})
        self.assertEqual([item.pk for item in filtered.context['cl'].result_list], [quote.pk])
        Entry.objects.filter(book=owned).delete()
        refreshed = self.client.get('/admin/diary/quote/')
        # Empty filter choices must not suggest books absent from every shelf.
        self.assertFalse(refreshed.context['cl'].filter_specs)
