from datetime import timedelta
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from .models import Reader, Book, Entry, Activity, ReadingSession
from .services import record_progress, forecast, recommendations

class DiaryTests(TestCase):
    def setUp(self):
        self.reader = Reader.objects.create(telegram_id=1, name='Анна')
        self.book = Book.objects.create(title='Книга', author='Автор', genre='Роман', pages=100)
        self.entry = Entry.objects.create(reader=self.reader, book=self.book)
    def test_progress_and_finish(self):
        record_progress(self.reader, self.book.pk, 30, 15)
        entry = record_progress(self.reader, self.book.pk, 100, 35)
        self.assertEqual(entry.status, 'finished')
        self.assertEqual(entry.finished_at, timezone.localdate())
        self.assertEqual(sum(entry.sessions.values_list('pages', flat=True)), 100)
    def test_invalid_progress_does_not_mutate(self):
        for page, minutes in [(101, 10), (0, 10), (20, 0), (20, 1441)]:
            with self.assertRaises(ValueError): record_progress(self.reader, self.book.pk, page, minutes)
        self.assertFalse(ReadingSession.objects.exists())
    def test_forecast_uses_speed_and_elapsed_days(self):
        record_progress(self.reader, self.book.pk, 20, 10)
        ReadingSession.objects.update(created_at=timezone.now()-timedelta(days=3))
        self.entry.refresh_from_db()
        result = forecast(self.entry)
        self.assertIn('40 минут', result)
        self.assertIn('2.0 стр/мин', result)
    def test_recommendations_exclude_own_books(self):
        self.entry.rating = 5
        self.entry.save()
        other = Book.objects.create(title='Следующая', author='Автор', genre='Роман', pages=150)
        self.assertEqual(list(recommendations(self.reader)), [other])
    def test_dashboard_requires_staff(self):
        self.assertEqual(self.client.get('/').status_code, 302)
        user = get_user_model().objects.create_user('admin', password='test-password', is_staff=True)
        from django.contrib.auth.models import Permission
        user.user_permissions.add(*Permission.objects.filter(codename__in=['view_reader', 'view_activity', 'change_reader']))
        self.client.force_login(user)
        self.assertContains(self.client.get('/'), 'Лента действий')
        self.assertEqual(self.client.get(f'/users/{self.reader.pk}/toggle/').status_code, 405)
        self.client.post(f'/users/{self.reader.pk}/toggle/', {'blocked': '1', 'reason': 'Проверка блокировки'})
        self.reader.refresh_from_db()
        self.assertTrue(self.reader.is_blocked)
        self.assertTrue(Activity.objects.filter(action='Модерация').exists())

class BotCommandTests(TestCase):
    def dispatch(self, text, telegram_id=42):
        from diary.bot_commands import process_message
        return process_message(telegram_id, 'Читатель', text)

    def test_command_flow_preserves_diary_and_records_input(self):
        book = Book.objects.create(title='Тестовая книга', author='Автор', genre='Роман', pages=30)
        self.dispatch(f'/add {book.pk}')
        reply = self.dispatch(f'/progress {book.pk} 30 15')
        entry = Entry.objects.get(reader__telegram_id=42, book=book)
        self.assertEqual(entry.status, 'finished')
        self.assertIn('30/30', reply.text)
        self.dispatch(f'/rate {book.pk} 5')
        self.dispatch(f'/note {book.pk} Моя заметка')
        self.assertIn('Моя заметка', self.dispatch(f'/details {book.pk}').text)
        self.assertEqual(Activity.objects.filter(action='Входящее сообщение').count(), 5)

    def test_blocked_user_cannot_add_book(self):
        Reader.objects.create(telegram_id=42, name='Читатель', is_blocked=True)
        book = Book.objects.create(title='Книга', author='Автор', genre='Роман', pages=30)
        reply = self.dispatch(f'/add {book.pk}')
        self.assertIn('заблокирован', reply.text)
        self.assertFalse(Entry.objects.exists())

    def test_bad_command_is_logged_and_returns_help(self):
        reply = self.dispatch('/progress 1 abc')
        self.assertIn('/help', reply.text)
        self.assertTrue(Activity.objects.filter(action='Ошибка ввода').exists())

    def test_download_returns_file_without_network(self):
        from tempfile import TemporaryDirectory
        from django.core.files.uploadedfile import SimpleUploadedFile
        with TemporaryDirectory() as root, self.settings(MEDIA_ROOT=root):
            book = Book.objects.create(title='Книга', author='Автор', genre='Роман', pages=30,
                                       file=SimpleUploadedFile('book.txt', b'book content'))
            reply = self.dispatch(f'/download {book.pk}')
            self.assertEqual(reply.document_name, 'book.txt')
            self.assertEqual(reply.document_path.read_bytes(), b'book content')


class CatalogImportTests(TestCase):
    def test_import_is_idempotent_and_preserves_curated_data(self):
        from diary.catalog import import_documents
        document = {'key': '/works/OL166894W', 'title': 'Преступление и наказание',
                    'author_name': ['Фёдор Достоевский'], 'number_of_pages_median': 672,
                    'subject': ['Fiction'], 'first_publish_year': 1866}
        self.assertEqual(import_documents([document]), (1, 0, 0))
        book = Book.objects.get()
        self.assertEqual(book.pages, 672)
        self.assertEqual(book.source_url, 'https://openlibrary.org/works/OL166894W')
        book.pages = 700
        book.save()
        self.assertEqual(import_documents([document]), (0, 1, 0))
        book.refresh_from_db()
        self.assertEqual(book.pages, 700)

    def test_import_skips_missing_pages_and_invalid_identifiers(self):
        from diary.catalog import import_documents
        docs = [{'key': '/works/OL1W', 'title': 'Нет страниц', 'author_name': ['Автор']},
                {'key': 'https://example.org/evil', 'title': 'Книга', 'number_of_pages_median': 50}]
        self.assertEqual(import_documents(docs), (0, 0, 2))
        self.assertFalse(Book.objects.exists())

    def test_import_command_supports_saved_json(self):
        import json
        from io import StringIO
        from tempfile import NamedTemporaryFile
        from django.core.management import call_command
        with NamedTemporaryFile(mode='w+', suffix='.json') as source:
            json.dump({'docs': [{'key': 'OL123W', 'title': 'Книга', 'author_name': ['Автор'],
                                 'number_of_pages_median': 100}]}, source)
            source.flush()
            call_command('import_books', input=source.name, stdout=StringIO())
        self.assertEqual(Book.objects.count(), 1)

class OnlineBookTests(TestCase):
    def dispatch(self, text, user=501):
        from .bot_commands import process_message
        return process_message(user, 'Читатель', text)

    def test_personal_book_is_private_in_catalog_and_direct_access(self):
        reply = self.dispatch('/new Тайная книга | Автор | 120 | https://example.org/read')
        self.assertIn('добавлена', reply.text)
        book = Book.objects.get(title='Тайная книга')
        self.assertTrue(Entry.objects.filter(reader__telegram_id=501, book=book).exists())
        self.assertIn('https://example.org/read', self.dispatch(f'/read {book.pk}').text)
        for command in ('/catalog', '/recommend', '/top'):
            self.assertNotIn('Тайная книга', self.dispatch(command, 502).text)
        for command in ('/read', '/add', '/download'):
            self.assertIn('не найдена', self.dispatch(f'{command} {book.pk}', 502).text)

    def test_bad_personal_link_does_not_create_book(self):
        self.dispatch('/new Книга | Автор | 100 | javascript:alert(1)')
        self.assertFalse(Book.objects.exists())

    def test_external_search_and_import_are_separate(self):
        from unittest.mock import patch
        from .online import ExternalBook
        item = ExternalBook('gutenberg', '123', 'Онлайн книга', 'Автор',
                            'https://www.gutenberg.org/ebooks/123',
                            'https://www.gutenberg.org/ebooks/123.html', None)
        with patch('diary.online.search_books', return_value=([item], [])):
            reply = self.dispatch('/search Онлайн')
        self.assertIn('/import gutenberg 123', reply.text)
        self.assertFalse(Book.objects.exists())
        with patch('diary.online.fetch_book', return_value=item):
            reply = self.dispatch('/import gutenberg 123 150')
            self.dispatch('/import gutenberg 123 150')
        self.assertEqual(Book.objects.count(), 1)
        self.assertEqual(Entry.objects.count(), 1)
        self.assertIn('добавлена', reply.text)
        self.assertIn('https://www.gutenberg.org', self.dispatch(f'/read {Book.objects.get().pk}').text)

    def test_personal_attachment_is_private(self):
        from .bot_commands import process_attachment
        reply = process_attachment(501, 'Читатель', '/new Файл | Автор | 30', 'telegram-file-id', 'book.epub')
        book = Book.objects.get(title='Файл')
        self.assertEqual(self.dispatch(f'/download {book.pk}').telegram_file_id, 'telegram-file-id')
        self.assertIn('добавлена', reply.text)
        self.assertIn('не найдена', self.dispatch(f'/download {book.pk}', 502).text)

class ProviderTests(TestCase):
    def test_search_survives_provider_outage(self):
        from unittest.mock import patch
        from .online import search_books
        with patch('diary.online.get_json', side_effect=[OSError('offline'), {
            'docs': [{'key': '/works/OL123W', 'title': 'Книга', 'author_name': ['Автор'],
                      'number_of_pages_median': 100, 'ebook_access': 'borrowable', 'ia': ['scan']}]}]):
            books, errors = search_books('Книга')
        self.assertEqual(errors, ['Gutendex'])
        self.assertEqual(len(books), 1)
        self.assertEqual(books[0].online_url, '')

    def test_gutenberg_extracts_html_and_unknown_pages(self):
        from .online import parse_gutenberg
        book = parse_gutenberg({'id': 123, 'title': 'Книга', 'authors': [{'name': 'Автор'}],
                                'formats': {'text/html; charset=utf-8': 'https://www.gutenberg.org/123.html'}})
        self.assertTrue(book.online_url.endswith('123.html'))
        self.assertIsNone(book.pages)

    def test_invalid_external_id_never_requests_network(self):
        from unittest.mock import patch
        from .online import fetch_book
        with patch('diary.online.get_json') as request:
            with self.assertRaises(ValueError):
                fetch_book('openlibrary', '../../secret')
            request.assert_not_called()

    def test_json_requests_are_cached_and_bounded(self):
        from unittest.mock import patch, MagicMock
        from django.core.cache import cache
        from .online import get_json
        cache.clear()
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'{"results": []}'
        with patch('diary.online.urlopen', return_value=response) as request:
            self.assertEqual(get_json('https://gutendex.com/books/?search=test'), {'results': []})
            get_json('https://gutendex.com/books/?search=test')
        self.assertEqual(request.call_count, 1)
        self.assertEqual(request.call_args.kwargs['timeout'], 8)

    def test_blocked_reader_cannot_attach_book(self):
        from .bot_commands import process_attachment
        Reader.objects.create(telegram_id=77, name='Читатель', is_blocked=True)
        reply = process_attachment(77, 'Читатель', '/new Книга | Автор | 10', 'file', 'book.pdf')
        self.assertIn('заблокирован', reply.text)
        self.assertFalse(Book.objects.exists())

class EditionTests(TestCase):
    def test_import_preserves_each_readers_pagination(self):
        from unittest.mock import patch
        from .online import ExternalBook
        from .bot_commands import process_message
        item = ExternalBook('gutenberg', '123', 'Роман', 'Автор',
                            'https://www.gutenberg.org/ebooks/123', '', None)
        with patch('diary.online.fetch_book', return_value=item):
            process_message(1, 'Первый', '/import gutenberg 123 150')
            process_message(2, 'Второй', '/import gutenberg 123 500')
            process_message(2, 'Второй', '/import gutenberg 123 500')
        first = Entry.objects.get(reader__telegram_id=1)
        second = Entry.objects.get(reader__telegram_id=2)
        self.assertEqual(first.book.pages, 150)
        self.assertEqual(second.book.pages, 500)
        self.assertEqual(Entry.objects.count(), 2)

class FriendlyInterfaceTests(TestCase):
    def send(self, text, user=901):
        from .bot_commands import process_message
        if text == 'ui:skip':
            token = Reader.objects.get(telegram_id=user).ui_state.get('token', 'expired')
            text += ':' + token
        return process_message(user, 'Анна', text)

    def test_start_and_unknown_text_offer_menu(self):
        reply = self.send('/start')
        self.assertIn('кноп', reply.text)
        self.assertNotIn('/progress', reply.text)
        self.assertIn('меню', self.send('что делать?').text.lower())

    def test_personal_book_wizard_retries_and_accepts_attachment(self):
        from .bot_commands import process_attachment
        self.send('➕ Добавить свою')
        self.send('Моя книга')
        self.send('Автор')
        self.assertIn('число', self.send('не знаю').text)
        self.send('120')
        reply = process_attachment(901, 'Анна', '', 'file-901', 'my.epub')
        book = Book.objects.get(title='Моя книга')
        self.assertEqual(book.owner.telegram_id, 901)
        self.assertEqual(book.telegram_file_id, 'file-901')
        self.assertIn('добавлена', reply.text)
        self.assertTrue(reply.buttons)

    def test_back_and_cancel_do_not_create_partial_book(self):
        self.send('➕ Добавить свою')
        self.send('Черновик')
        self.send('ui:back')
        self.send('Исправленная книга')
        self.send('Автор')
        self.send('10')
        self.send('ui:skip')
        self.assertTrue(Book.objects.filter(title='Исправленная книга').exists())
        self.send('➕ Добавить свою')
        self.send('Не сохранять')
        self.send('🏠 Главное меню')
        self.assertFalse(Reader.objects.get(telegram_id=901).ui_state)
        self.assertEqual(Book.objects.count(), 1)

    def test_progress_wizard_validates_and_records_once(self):
        book = Book.objects.create(title='Роман', author='Автор', pages=100)
        self.send(f'/add {book.pk}')
        self.send(f'ui:progress:{book.pk}')
        self.assertIn('1', self.send('101').text)
        self.send('30')
        self.assertIn('1440', self.send('0').text)
        self.send('15')
        entry = Entry.objects.get(book=book)
        self.assertEqual(entry.page, 30)
        self.assertEqual(entry.sessions.count(), 1)
        self.send('15')
        self.assertEqual(entry.sessions.count(), 1)

    def test_old_private_book_buttons_do_not_leak_or_mutate(self):
        owner = Reader.objects.create(telegram_id=900, name='Другой')
        book = Book.objects.create(owner=owner, title='Секрет', pages=10)
        for action in ('book', 'add', 'progress', 'download', 'review'):
            reply = self.send(f'ui:{action}:{book.pk}')
            self.assertNotIn('Секрет', reply.text)
        self.assertFalse(Entry.objects.exists())

    def test_search_returns_buttons_and_import_asks_pages(self):
        from unittest.mock import patch
        from .online import ExternalBook
        item = ExternalBook('gutenberg', '123', 'Онлайн книга', 'Автор',
                            'https://www.gutenberg.org/ebooks/123',
                            'https://www.gutenberg.org/123.html', None)
        self.send('🔎 Найти книгу')
        with patch('diary.online.search_books', return_value=([item], [])):
            reply = self.send('Онлайн книга')
        self.assertTrue(reply.buttons)
        with patch('diary.online.fetch_book', return_value=item):
            reply = self.send('ui:external:gutenberg:123')
        self.assertIn('страниц', reply.text)
        self.send('200')
        self.assertEqual(Entry.objects.get().book.pages, 200)

    def test_blocked_user_cannot_use_buttons(self):
        Reader.objects.create(telegram_id=901, name='Анна', is_blocked=True)
        self.assertIn('заблокирован', self.send('➕ Добавить свою').text)
        self.assertFalse(Book.objects.exists())

class TelegramKeyboardTests(TestCase):
    def test_old_bot_keyboards_are_removed(self):
        from .management.commands.runbot import reply_markup
        from .bot_commands import Reply
        for reply in (Reply('Меню', 1), Reply('Книга', 1, buttons=((('Мои книги', 'ui:my'),),))):
            self.assertTrue(reply_markup(reply).remove_keyboard)

    def test_invalid_input_keeps_question_and_progress_back_works(self):
        from .bot_commands import process_message
        def send(text):
            return process_message(908, 'Анна', text)
        book = Book.objects.create(title='Книга', pages=100)
        send(f'/add {book.pk}')
        send(f'ui:progress:{book.pk}')
        send('20')
        send('ui:back')
        self.assertEqual(Reader.objects.get(telegram_id=908).ui_state['step'], 'page')
        send('30')
        send('10')
        self.assertEqual(Entry.objects.get().page, 30)

    def test_old_skip_button_does_not_create_second_book(self):
        from .bot_commands import process_message
        for text in ['➕ Добавить свою', 'Книга', 'Автор', '10']:
            reply = process_message(909, 'Анна', text)
        skip = reply.buttons[0][0][1]
        process_message(909, 'Анна', skip)
        process_message(909, 'Анна', skip)
        self.assertEqual(Book.objects.count(), 1)

class WizardEdgeTests(TestCase):
    def send(self, text):
        from .bot_commands import process_message
        if text == 'ui:skip':
            text += ':' + Reader.objects.get(telegram_id=910).ui_state.get('token', 'expired')
        return process_message(910, 'Анна', text)

    def test_empty_message_does_not_finish_book_without_file(self):
        for text in ['➕ Добавить свою', 'Книга', 'Автор', '10', '']:
            self.send(text)
        self.assertFalse(Book.objects.exists())
        self.send('ui:skip')
        self.assertEqual(Book.objects.count(), 1)

    def test_malformed_button_is_handled(self):
        for text in ['➕ Добавить свою', 'Книга', 'Автор', '10', 'ui:pages']:
            self.send(text)
        self.assertFalse(Book.objects.exists())


class StaleButtonTests(TestCase):
    def test_suggested_pages_belong_to_selected_import(self):
        from unittest.mock import patch
        from .online import ExternalBook
        from .bot_commands import process_message
        first = ExternalBook('gutenberg', '123', 'Первая', 'Автор', 'https://www.gutenberg.org/ebooks/123', '', 100)
        second = ExternalBook('gutenberg', '456', 'Вторая', 'Автор', 'https://www.gutenberg.org/ebooks/456', '', 500)
        with patch('diary.online.fetch_book', side_effect=[first, second]):
            reply = process_message(911, 'Анна', 'ui:external:gutenberg:123')
            stale = reply.buttons[0][0][1]
            reply = process_message(911, 'Анна', 'ui:external:gutenberg:456')
            current = reply.buttons[0][0][1]
        process_message(911, 'Анна', stale)
        self.assertFalse(Book.objects.exists())
        process_message(911, 'Анна', current)
        self.assertEqual(Book.objects.get().pages, 500)

    def test_skip_button_cannot_finish_later_wizard(self):
        from .bot_commands import process_message
        def wizard(title):
            for text in ['➕ Добавить свою', title, 'Автор', '10']:
                reply = process_message(912, 'Анна', text)
            return reply.buttons[0][0][1]
        stale = wizard('Первая')
        current = wizard('Вторая')
        process_message(912, 'Анна', stale)
        self.assertFalse(Book.objects.exists())
        process_message(912, 'Анна', current)
        self.assertEqual(Book.objects.get().title, 'Вторая')

class LibraryMenuButtonTests(TestCase):
    @override_settings(TELEGRAM_MINI_APP_URL='https://reader.example/app/')
    def test_startup_registers_library_menu_without_start_message(self):
        import asyncio
        from unittest.mock import AsyncMock
        from .management.commands.runbot import configure_library_menu
        bot = AsyncMock()
        asyncio.run(configure_library_menu(bot))
        button = bot.set_chat_menu_button.call_args.kwargs['menu_button']
        self.assertEqual(button.type, 'web_app')
        self.assertEqual(button.web_app.url, 'https://reader.example/app/')
        self.assertEqual(button.text, '📖 Библиотека')

    @override_settings(TELEGRAM_MINI_APP_URL='')
    def test_no_app_url_does_not_register_broken_button(self):
        import asyncio
        from unittest.mock import AsyncMock
        from .management.commands.runbot import configure_library_menu
        bot = AsyncMock()
        asyncio.run(configure_library_menu(bot))
        bot.set_chat_menu_button.assert_not_awaited()
