"""Mini App contracts: auth, ownership, notes and private book content."""
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode
from django.test import TestCase, TransactionTestCase, override_settings
from .models import Reader

TOKEN = '12345:test-token'


def init_data(user_id=101, age=0, **extra):
    values = {'auth_date': str(int(time.time()) - age), 'user': json.dumps({'id': user_id, 'first_name': 'Читатель'})}
    values.update(extra)
    secret = hmac.new(b'WebAppData', TOKEN.encode(), hashlib.sha256).digest()
    values['hash'] = hmac.new(secret, '\n'.join(f'{k}={v}' for k, v in sorted(values.items())).encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


@override_settings(TELEGRAM_BOT_TOKEN=TOKEN, MINI_APP_DEV_READER_ID=None)
class AuthenticationTests(TestCase):
    def request(self, data):
        return self.client.get('/app/api/books/', HTTP_X_TELEGRAM_INIT_DATA=data)

    def test_valid_signature_identifies_reader(self):
        response = self.request(init_data())
        self.assertEqual(response.status_code, 200)
        self.assertTrue(Reader.objects.filter(telegram_id=101).exists())

    def test_forged_missing_expired_future_duplicate_and_malformed_data(self):
        for value in ('', init_data().replace('101', '102'), init_data(age=3601),
                      init_data(age=-120), init_data() + '&auth_date=0',
                      init_data(user='{broken'), init_data(user='[]'), init_data(user='{"id":true}')):
            with self.subTest(value=value[:35]):
                self.assertEqual(self.request(value).status_code, 401)

    def test_blocked_reader_is_denied_after_previous_access(self):
        self.assertEqual(self.request(init_data()).status_code, 200)
        Reader.objects.filter(telegram_id=101).update(is_blocked=True)
        self.assertEqual(self.request(init_data()).status_code, 403)

    @override_settings(DEBUG=False, MINI_APP_DEV_READER_ID=101)
    def test_development_identity_disabled_in_production(self):
        self.assertEqual(self.request('').status_code, 401)

    @override_settings(DEBUG=True, MINI_APP_DEV_READER_ID=101)
    def test_explicit_development_identity(self):
        Reader.objects.create(telegram_id=101, name='Локальный читатель')
        self.assertEqual(self.request('').status_code, 200)

    def test_shell_does_not_require_credentials(self):
        self.assertEqual(self.client.get('/app/').status_code, 200)


@override_settings(TELEGRAM_BOT_TOKEN=TOKEN, MINI_APP_DEV_READER_ID=None)
class LibraryTests(TestCase):
    def setUp(self):
        from .models import Book, Entry
        self.reader = Reader.objects.create(telegram_id=101, name='Первый')
        self.other = Reader.objects.create(telegram_id=202, name='Второй')
        self.public = Book.objects.create(title='Общая', author='Автор', pages=100)
        self.personal = Book.objects.create(owner=self.reader, title='Личная', author='Автор', pages=50)
        self.foreign = Book.objects.create(owner=self.other, title='Чужая', author='Автор', pages=60)
        Entry.objects.create(reader=self.reader, book=self.public)
        Entry.objects.create(reader=self.reader, book=self.personal)

    def call(self, method, path, data=None, user=101):
        return getattr(self.client, method)(path, data=json.dumps(data) if data is not None else None,
            content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=init_data(user))

    def test_library_and_detail_exclude_foreign_books(self):
        response = self.call('get', '/app/api/books/')
        self.assertEqual({b['id'] for b in response.json()['books']}, {self.public.pk, self.personal.pk})
        self.assertEqual(self.call('get', f'/app/api/books/{self.foreign.pk}/').status_code, 404)
        self.assertEqual(self.call('get', f'/app/api/books/{self.public.pk}/').json()['title'], 'Общая')

    def test_notes_crud_search_and_private_access(self):
        from .models import Quote
        old = Quote.objects.create(reader=self.reader, book=self.public, text='Старая цитата')
        payload = {'book_id': self.personal.pk, 'text': 'Текст цитаты', 'title': 'Мысль',
                   'comment': 'Мой вывод', 'tags': ['идеи'], 'locator': {'type': 'text', 'paragraph': 2, 'offset': 5}}
        response = self.call('post', '/app/api/notes/', payload)
        self.assertEqual(response.status_code, 201)
        note_id = response.json()['id']
        self.assertEqual(self.call('get', '/app/api/notes/?q=идеи').json()['notes'][0]['id'], note_id)
        self.assertEqual(len(self.call('get', '/app/api/notes/?q=вывод').json()['notes']), 1)
        self.assertEqual(self.call('get', '/app/api/notes/?q=Старая').json()['notes'][0]['id'], old.pk)
        self.assertEqual(self.call('get', '/app/api/notes/', user=202).json()['notes'], [])
        url = f'/app/api/notes/{note_id}/'
        self.assertEqual(self.call('patch', url, {'comment': 'Взлом'}, user=202).status_code, 404)
        self.assertEqual(self.call('delete', url, user=202).status_code, 404)
        self.assertEqual(self.call('patch', url, {'comment': 'Изменено'}).json()['comment'], 'Изменено')
        self.assertEqual(self.call('delete', url).status_code, 200)
        self.assertFalse(Quote.objects.filter(pk=note_id).exists())

    def test_manual_note_and_validation(self):
        url = '/app/api/notes/'
        valid = {'book_id': self.public.pk, 'comment': 'Заметка без цитаты'}
        self.assertEqual(self.call('post', url, valid).status_code, 201)
        invalid = [ {'book_id': self.foreign.pk, 'text': 'Чужая'},
                    {'book_id': self.public.pk},
                    {**valid, 'tags': 'wrong'}, {**valid, 'tags': ['x' * 51]},
                    {**valid, 'tags': ['x'] * 21}, {**valid, 'text': 'x' * 20001},
                    {**valid, 'locator': []}, {**valid, 'locator': {'x': 'x' * 8193}},
                    {**valid, 'comment': 123}, {**valid, 'book_id': True}]
        for payload in invalid:
            with self.subTest(payload=str(payload)[:80]):
                self.assertIn(self.call('post', url, payload).status_code, (400, 404))

    def test_position_is_private_and_does_not_record_reading_session(self):
        from .models import Entry, ReadingSession
        url = f'/app/api/books/{self.personal.pk}/position/'
        locator = {'type': 'text', 'paragraph': 5, 'offset': 7}
        self.assertEqual(self.call('put', url, {'locator': locator}).status_code, 200)
        self.assertEqual(self.call('get', url).json()['locator'], locator)
        self.assertEqual(self.call('get', url, user=202).status_code, 404)
        self.assertEqual(self.call('put', url, {'locator': []}).status_code, 400)
        self.assertEqual(Entry.objects.get(reader=self.reader, book=self.personal).page, 0)
        self.assertEqual(ReadingSession.objects.count(), 0)


class FileTests(LibraryTests):
    def setUp(self):
        super().setUp()
        import tempfile
        from django.test import override_settings
        self.media = tempfile.TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.settings_override = override_settings(MEDIA_ROOT=self.media.name)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

    def upload(self, name, content, **fields):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return self.client.post('/app/api/books/', {'title': 'Загрузка', 'author': 'Автор', 'pages': '100',
            'file': SimpleUploadedFile(name, content), **fields}, HTTP_X_TELEGRAM_INIT_DATA=init_data())

    def test_upload_txt_read_private_and_list(self):
        response = self.upload('book.txt', 'Первая строка\n\nВторая строка'.encode())
        self.assertEqual(response.status_code, 201)
        pk = response.json()['id']
        url = f'/app/api/books/{pk}/content/'
        content = self.call('get', url)
        self.assertEqual(content.json()['paragraphs'][1]['text'], 'Вторая строка')
        self.assertEqual(self.call('get', url, user=202).status_code, 404)
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertTrue(any(b['id'] == pk for b in self.call('get', '/app/api/books/').json()['books']))

    def test_fb2_is_plain_text_with_chapters(self):
        data = '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0"><body><section><title><p>Глава 1</p></title><p>Привет <strong>мир</strong>.</p></section></body></FictionBook>'
        response = self.upload('book.fb2', data.encode())
        self.assertEqual(response.status_code, 201)
        content = self.call('get', f'/app/api/books/{response.json()["id"]}/content/').json()
        self.assertEqual(content['paragraphs'][0]['heading'], True)
        self.assertEqual(content['paragraphs'][1]['text'], 'Привет мир.')

    def test_invalid_files_rejected_without_orphan_books(self):
        from .models import Book
        before = Book.objects.count()
        invalid = [('x.exe', b'abc'), ('x.pdf', b'not pdf'), ('x.epub', b'not zip'),
                   ('x.fb2', b'<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><FictionBook><body><p>&e;</p></body></FictionBook>'),
                   ('x.txt', b'\x00\x01'), ('x.txt', b'x' * (20 * 1024 * 1024 + 1))]
        for name, data in invalid:
            with self.subTest(name=name, size=len(data)):
                self.assertEqual(self.upload(name, data).status_code, 400)
        self.assertEqual(Book.objects.count(), before)

    @staticmethod
    def epub(extra=None):
        from io import BytesIO
        from zipfile import ZipFile
        output = BytesIO()
        with ZipFile(output, 'w') as archive:
            archive.writestr('mimetype', 'application/epub+zip')
            archive.writestr('META-INF/container.xml', '<container><rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>')
            archive.writestr('OEBPS/book.opf', '<package><manifest><item id="one" href="one.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="one"/></spine></package>')
            archive.writestr('OEBPS/one.xhtml', '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Book</title></head><body><p>Text</p></body></html>')
            for name, data in (extra or {}).items():
                archive.writestr(name, data)
        return output.getvalue()

    def test_epub_and_pdf_binary_and_archive_limits(self):
        for name, data in [('book.epub', self.epub()), ('book.pdf', b'%PDF-1.4\n%%EOF')]:
            response = self.upload(name, data)
            self.assertEqual(response.status_code, 201)
            result = self.call('get', f'/app/api/books/{response.json()["id"]}/content/')
            self.assertEqual(result.status_code, 200)
            self.assertEqual(b''.join(result.streaming_content), data)
        for extra in ({'../evil.xhtml': 'bad'}, {'/evil': 'bad'}, {'x': b'0' * (101 * 1024 * 1024)},
                      {f'x{i}': '' for i in range(2001)}):
            self.assertEqual(self.upload('bad.epub', self.epub(extra)).status_code, 400)

    def test_source_link_and_absent_text(self):
        response = self.client.post('/app/api/books/', {'title': 'Ссылка', 'author': 'Автор', 'pages': 50,
            'online_url': 'https://example.org/book'}, HTTP_X_TELEGRAM_INIT_DATA=init_data())
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['online_url'], 'https://example.org/book')
        self.assertEqual(self.call('get', f'/app/api/books/{response.json()["id"]}/content/').status_code, 400)
        self.assertEqual(self.client.post('/app/api/books/', {'title': 'X', 'author': 'Y', 'pages': 1,
            'online_url': 'javascript:alert(1)'}, HTTP_X_TELEGRAM_INIT_DATA=init_data()).status_code, 400)

    def test_telegram_file_download_cached_and_failure_explained(self):
        from unittest.mock import patch
        from .models import Book
        self.personal.telegram_file_id = 'private-id'
        self.personal.telegram_file_name = 'old.txt'
        self.personal.save()
        url = f'/app/api/books/{self.personal.pk}/content/'
        with patch('diary.miniapp_files.download_telegram_file', return_value=b'Old book'):
            self.assertEqual(self.call('get', url).json()['paragraphs'][0]['text'], 'Old book')
        self.personal.refresh_from_db()
        self.assertTrue(self.personal.file)
        self.assertEqual(self.call('get', url).status_code, 200)
        Book.objects.filter(pk=self.personal.pk).update(file='')
        with patch('diary.miniapp_files.download_telegram_file', side_effect=ValueError('Telegram недоступен.')):
            self.assertEqual(self.call('get', url).status_code, 400)


@override_settings(TELEGRAM_BOT_TOKEN=TOKEN, TELEGRAM_MINI_APP_URL='https://reader.example/app/')
class BotMiniAppTests(LibraryTests):
    def test_book_card_removes_legacy_buttons(self):
        from .interface import book_card
        from .management.commands.runbot import reply_markup
        self.assertTrue(reply_markup(book_card(self.reader, self.personal.pk)).remove_keyboard)

    def test_home_removes_chat_keyboard_and_offers_library(self):
        from .interface import home
        from .management.commands.runbot import reply_markup, library_launch_markup
        reply = home(self.reader)
        self.assertTrue(reply_markup(reply).remove_keyboard)
        self.assertTrue(reply.launch_library)
        launch = library_launch_markup()
        self.assertEqual(len(launch.inline_keyboard), 1)
        self.assertEqual(len(launch.inline_keyboard[0]), 1)
        self.assertEqual(launch.inline_keyboard[0][0].web_app.url, 'https://reader.example/app/')

    def test_unconfigured_or_non_https_url_does_not_add_webapp(self):
        from .interface import home
        from .management.commands.runbot import reply_markup, library_launch_markup
        for url in ('', 'http://localhost:8000/app/', 'javascript:alert(1)'):
            with self.settings(TELEGRAM_MINI_APP_URL=url):
                self.assertIsNone(library_launch_markup())
                self.assertTrue(reply_markup(home(self.reader)).remove_keyboard)


class HardenedInputTests(FileTests):
    def test_invalid_json_number_is_rejected_before_database(self):
        payload = {'book_id': self.public.pk, 'text': 'Цитата', 'locator': {'offset': float('nan')}}
        self.assertEqual(self.call('post', '/app/api/notes/', payload).status_code, 400)

    def test_utf16_dtd_is_rejected(self):
        xml = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE FictionBook [<!ENTITY e "expanded">]><FictionBook><body><p>&e;</p></body></FictionBook>'
        self.assertEqual(self.upload('book.fb2', xml.encode('utf-16')).status_code, 400)

    def test_compressed_archive_expansion_limit(self):
        from io import BytesIO
        from zipfile import ZipFile, ZIP_DEFLATED
        output = BytesIO()
        with ZipFile(output, 'w', compression=ZIP_DEFLATED) as archive:
            archive.writestr('bomb', b'x' * (101 * 1024 * 1024))
        self.assertLess(len(output.getvalue()), 20 * 1024 * 1024)
        self.assertEqual(self.upload('bomb.epub', output.getvalue()).status_code, 400)

    def test_telegram_network_failures_never_expose_token(self):
        from unittest.mock import patch
        from .miniapp_files import download_telegram_file
        with patch('urllib.request.urlopen', side_effect=OSError('secret ' + TOKEN)):
            with self.assertRaises(ValueError) as error:
                download_telegram_file('file')
        self.assertNotIn(TOKEN, str(error.exception))

    def test_blocked_user_cannot_read_cached_file_or_mutate_notes(self):
        pk = self.upload('book.txt', b'private').json()['id']
        Reader.objects.filter(pk=self.reader.pk).update(is_blocked=True)
        self.assertEqual(self.call('get', f'/app/api/books/{pk}/content/').status_code, 403)
        self.assertEqual(self.call('post', '/app/api/notes/', {'book_id': pk, 'text': 'x'}).status_code, 403)


@override_settings(TELEGRAM_BOT_TOKEN=TOKEN, MINI_APP_ALLOWED_TELEGRAM_ID='101', MINI_APP_DEV_READER_ID=None)
class PersonalTunnelTests(TestCase):
    def test_personal_tunnel_accepts_only_selected_signed_account(self):
        good = self.client.get('/app/api/books/', HTTP_X_TELEGRAM_INIT_DATA=init_data(101))
        other = self.client.get('/app/api/books/', HTTP_X_TELEGRAM_INIT_DATA=init_data(202))
        anonymous = self.client.get('/app/api/books/')
        self.assertEqual(good.status_code, 200)
        self.assertEqual(other.status_code, 403)
        self.assertEqual(anonymous.status_code, 401)

    def test_tunnel_environment_disables_local_identity_and_sets_exact_host(self):
        from diary.management.commands.runminiapp import tunnel_environment
        env = tunnel_environment('https://quiet-books.trycloudflare.com', 101)
        self.assertEqual(env['TELEGRAM_MINI_APP_URL'], 'https://quiet-books.trycloudflare.com/app/')
        self.assertEqual(env['DJANGO_ALLOWED_HOSTS'], 'quiet-books.trycloudflare.com,127.0.0.1,localhost')
        self.assertEqual(env['MINI_APP_DEV_READER_ID'], '')
        self.assertEqual(env['MINI_APP_ALLOWED_TELEGRAM_ID'], '101')
        self.assertEqual(env['DJANGO_DEBUG'], '0')
        for url in ('http://evil.test', 'https://user:pass@x.trycloudflare.com', 'https://x.trycloudflare.com.evil.test', 'https://x.trycloudflare.com/path'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                tunnel_environment(url, 101)


class TunnelLauncherTests(TestCase):
    @override_settings(TELEGRAM_BOT_TOKEN=TOKEN, MINI_APP_DEV_READER_ID='101')
    def test_launcher_passes_secure_environment_to_both_children_and_stops_them(self):
        import io
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch, MagicMock
        from django.core.management import call_command
        Reader.objects.create(telegram_id=101, name='Owner')
        tunnel = MagicMock()
        tunnel.stdout = io.StringIO('Your quick Tunnel: https://quiet-books.trycloudflare.com\n')
        tunnel.poll.return_value = None
        server, bot = MagicMock(), MagicMock()
        server.poll.return_value = bot.poll.return_value = None
        processes = [tunnel, server, bot]
        response = MagicMock()
        response.__enter__.return_value = SimpleNamespace(status=200, read=lambda count: b'{"service":"reading-diary-miniapp","status":"ok"}')
        output = io.StringIO()
        module = 'diary.management.commands.runminiapp.'
        with patch(module + 'subprocess.Popen', side_effect=processes) as start, \
             patch(module + 'urlopen', return_value=response), \
             patch(module + 'socket.socket'), patch(module + 'call_command'), \
             patch(module + 'time.sleep', side_effect=KeyboardInterrupt):
            call_command('runminiapp', cloudflared=sys.executable, stdout=output)
        self.assertEqual(len(start.call_args_list), 3)
        for call in start.call_args_list[1:]:
            env = call.kwargs['env']
            self.assertEqual(env['MINI_APP_DEV_READER_ID'], '')
            self.assertEqual(env['DJANGO_DEBUG'], '0')
            self.assertEqual(env['TELEGRAM_MINI_APP_URL'], 'https://quiet-books.trycloudflare.com/app/')
        self.assertIn('runbot', start.call_args_list[2].args[0])
        self.assertIn('--insecure', start.call_args_list[1].args[0])
        for process in processes:
            self.assertTrue(process.terminate.called)
        self.assertNotIn(TOKEN, output.getvalue())
        self.assertIn('Библиотека', output.getvalue())


class MiniAppEmbeddingTests(TestCase):
    def test_shell_can_be_embedded_by_telegram_web(self):
        response = self.client.get('/app/')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('X-Frame-Options', response)
        policy = response.get('Content-Security-Policy', '')
        self.assertIn('frame-ancestors', policy)
        self.assertIn('https://web.telegram.org', policy)
        self.assertNotIn('frame-ancestors *', policy)

    def test_admin_login_keeps_frame_denial(self):
        response = self.client.get('/admin/login/')
        self.assertEqual(response['X-Frame-Options'], 'DENY')


class TunnelReadinessTests(TestCase):
    def test_public_probe_accepts_only_our_origin_health_response(self):
        import io
        from unittest.mock import patch
        from diary.management.commands.runminiapp import probe_public_app
        good = b'{"service":"reading-diary-miniapp","status":"ok"}'
        with patch('diary.management.commands.runminiapp.urlopen', return_value=io.BytesIO(good)):
            probe_public_app('https://quiet-books.trycloudflare.com')
        for bad in (b'<h1>Cloudflare error</h1>', b'{}', b'{"status":"ok","service":"something-else"}'):
            with self.subTest(bad=bad), patch('diary.management.commands.runminiapp.urlopen', return_value=io.BytesIO(bad)):
                with self.assertRaises(ValueError):
                    probe_public_app('https://quiet-books.trycloudflare.com')

    def test_health_requires_no_account_and_exposes_no_personal_data(self):
        response = self.client.get('/app/health/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'service': 'reading-diary-miniapp', 'status': 'ok'})
        self.assertEqual(response['Cache-Control'], 'no-store')


class TunnelFailureTests(TestCase):
    @override_settings(TELEGRAM_BOT_TOKEN=TOKEN, MINI_APP_DEV_READER_ID='101')
    def test_unreachable_public_url_never_starts_bot_or_claims_success(self):
        import io
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch, MagicMock
        from django.core.management import call_command
        from django.core.management.base import CommandError
        Reader.objects.create(telegram_id=101, name='Owner')
        tunnel, server = MagicMock(), MagicMock()
        tunnel.stdout = io.StringIO('https://quiet-books.trycloudflare.com\n')
        tunnel.poll.return_value = server.poll.return_value = None
        response = MagicMock()
        response.__enter__.return_value = SimpleNamespace(status=200)
        module = 'diary.management.commands.runminiapp.'
        output = io.StringIO()
        with patch(module + 'subprocess.Popen', side_effect=[tunnel, server]) as start, \
             patch(module + 'urlopen', return_value=response), patch(module + 'socket.socket'), \
             patch(module + 'call_command'), patch(module + 'time.sleep'), \
             patch(module + 'time.monotonic', side_effect=range(0, 1000, 10)), \
             patch(module + 'probe_public_app', side_effect=OSError('network unavailable')):
            with self.assertRaisesMessage(CommandError, 'Публичный HTTPS-адрес недоступен'):
                call_command('runminiapp', cloudflared=sys.executable, stdout=output)
        self.assertEqual(start.call_count, 2)
        self.assertNotIn('Mini App запущено', output.getvalue())
        self.assertTrue(tunnel.terminate.called)
        self.assertTrue(server.terminate.called)


class ReaderAppFlowTests(LibraryTests):
    def test_catalog_library_and_continue_fields(self):
        from .models import Book, ReadingPosition
        third = Book.objects.create(title='Из каталога', author='Автор', pages=120, genre='Роман', online_url='https://example.org/read')
        self.personal.online_url = 'https://example.org/personal'
        self.personal.save(update_fields=['online_url'])
        ReadingPosition.objects.create(reader=self.reader, book=self.personal, locator={'type': 'text', 'paragraph': 3})
        response = self.call('get', '/app/api/books/?scope=catalog')
        rows = {row['id']: row for row in response.json()['books']}
        self.assertIn(third.pk, rows)
        self.assertNotIn(self.foreign.pk, rows)
        self.assertFalse(rows[third.pk]['in_library'])
        self.assertEqual(rows[third.pk]['genre'], 'Роман')
        self.assertTrue(rows[self.personal.pk]['last_read_at'])
        self.assertEqual(self.call('post', f'/app/api/books/{third.pk}/library/', {}).status_code, 200)
        self.assertTrue(any(b['id'] == third.pk for b in self.call('get', '/app/api/books/').json()['books']))
        self.assertEqual(self.call('post', f'/app/api/books/{self.foreign.pk}/library/', {}).status_code, 404)

    def test_profile_goal_and_progress_share_existing_diary_data(self):
        self.assertEqual(self.call('post', '/app/api/profile/', {'goal': 12}).status_code, 200)
        profile = self.call('get', '/app/api/profile/').json()
        self.assertEqual(profile['goal'], 12)
        self.assertEqual(profile['books'], 2)
        self.assertEqual(profile['name'], 'Первый')
        self.assertEqual(self.call('post', '/app/api/profile/', {'goal': 0}).status_code, 400)
        url = f'/app/api/books/{self.personal.pk}/progress/'
        self.assertEqual(self.call('post', url, {'page': 20, 'minutes': 15}).status_code, 200)
        self.assertEqual(self.call('post', url, {'page': 10, 'minutes': 15}).status_code, 400)
        self.assertEqual(self.call('post', url, {'page': 30, 'minutes': 15}, user=202).status_code, 404)
        profile = self.call('get', '/app/api/profile/').json()
        self.assertEqual(profile['pages'], 20)
        self.assertEqual(profile['minutes'], 15)


class AlternateTunnelTests(TestCase):
    def test_localhost_run_address_and_identity_isolation(self):
        from diary.management.commands.runminiapp import tunnel_environment, tunnel_command
        env = tunnel_environment('https://abcd1234.lhr.life', 101)
        self.assertEqual(env['TELEGRAM_MINI_APP_URL'], 'https://abcd1234.lhr.life/app/')
        command = tunnel_command('localhost-run', 8001, '/usr/bin/ssh')
        self.assertIn('80:127.0.0.1:8001', command)
        self.assertIn('nokey@localhost.run', command)
        self.assertIn('IdentityAgent=none', command)
        self.assertIn('IdentityFile=/dev/null', command)
        self.assertIn('StrictHostKeyChecking=accept-new', command)
        for bad in ('https://admin.localhost.run', 'https://a.lhr.life.evil.test', 'https://localhost.run', 'https://a.lhr.life:443'):
            with self.subTest(url=bad), self.assertRaises(ValueError):
                tunnel_environment(bad, 101)


@override_settings(TELEGRAM_MINI_APP_URL='https://reader.example/app/')
class LibraryLaunchRegressionTests(TestCase):
    def test_persistent_library_text_returns_authenticated_inline_launch(self):
        from .bot_commands import process_message
        from .management.commands.runbot import reply_markup, library_launch_markup
        reply = process_message(101, 'Читатель', '📖 Открыть библиотеку')
        self.assertTrue(reply_markup(reply).remove_keyboard)
        self.assertEqual(library_launch_markup().inline_keyboard[0][0].web_app.url, 'https://reader.example/app/')

    def test_home_persistent_button_is_not_a_keyboard_webapp(self):
        from .interface import home
        from .management.commands.runbot import reply_markup, library_launch_markup
        reader = Reader.objects.create(telegram_id=101, name='Читатель')
        markup = reply_markup(home(reader))
        self.assertTrue(markup.remove_keyboard)
        self.assertTrue(library_launch_markup().inline_keyboard[0][0].web_app)


class BookStatusTests(LibraryTests):
    def test_all_statuses_and_manual_completion_preserve_real_sessions(self):
        from .models import Entry, ReadingSession
        from django.utils import timezone
        url=f'/app/api/books/{self.personal.pk}/status/'
        for status in ('planned','reading','paused','dropped'):
            response=self.call('patch',url,{'status':status})
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json()['status_code'],status)
        response=self.call('patch',url,{'status':'finished'})
        self.assertEqual(response.status_code,200)
        entry=Entry.objects.get(reader=self.reader,book=self.personal)
        self.assertEqual(entry.page,self.personal.pages)
        self.assertEqual(entry.finished_at,timezone.localdate())
        self.assertEqual(ReadingSession.objects.count(),0)
        self.assertEqual(self.call('patch',url,{'status':'reading'}).status_code,200)
        entry.refresh_from_db()
        self.assertIsNone(entry.finished_at)
        self.assertEqual(entry.page,self.personal.pages)

    def test_status_adds_to_library_but_rejects_foreign_and_invalid(self):
        from .models import Book,Entry
        book=Book.objects.create(title='Новая',author='Автор',pages=20)
        self.assertEqual(self.call('patch',f'/app/api/books/{book.pk}/status/',{'status':'planned'}).status_code,200)
        self.assertTrue(Entry.objects.filter(reader=self.reader,book=book,status='planned').exists())
        self.assertEqual(self.call('patch',f'/app/api/books/{self.foreign.pk}/status/',{'status':'reading'}).status_code,404)
        self.assertEqual(self.call('patch',f'/app/api/books/{book.pk}/status/',{'status':'invalid'}).status_code,400)


@override_settings(TELEGRAM_MINI_APP_URL='https://reader.example/app/')
class BookDownloadTests(FileTests):
    def test_original_file_download_and_telegram_headers(self):
        from urllib.parse import urlsplit
        response=self.upload('book.txt','Книга для скачивания'.encode())
        pk=response.json()['id']
        result=self.call('post',f'/app/api/books/{pk}/download/',{})
        self.assertEqual(result.status_code,200)
        self.assertTrue(result.json()['url'].startswith('https://reader.example/app/download/?ticket='))
        parts=urlsplit(result.json()['url'])
        download=self.client.get(parts.path+'?'+parts.query)
        self.assertEqual(download.status_code,200)
        self.assertEqual(b''.join(download.streaming_content),'Книга для скачивания'.encode())
        self.assertIn('attachment',download['Content-Disposition'])
        self.assertEqual(download['Access-Control-Allow-Origin'],'https://web.telegram.org')
        self.assertEqual(download['Cache-Control'],'no-store')
        self.assertNotIn(TOKEN,result.content.decode())

    def test_tickets_expire_and_recheck_blocking_and_ownership(self):
        from unittest.mock import patch
        from urllib.parse import urlsplit
        pk=self.upload('book.txt',b'private').json()['id']
        self.assertEqual(self.call('post',f'/app/api/books/{pk}/download/',{},user=202).status_code,404)
        result=self.call('post',f'/app/api/books/{pk}/download/',{}).json()
        parts=urlsplit(result['url']);path=parts.path+'?'+parts.query
        self.assertEqual(self.client.get('/app/download/?ticket=forged').status_code,403)
        with patch('django.core.signing.time.time',return_value=time.time()+121):
            self.assertEqual(self.client.get(path).status_code,403)
        Reader.objects.filter(pk=self.reader.pk).update(is_blocked=True)
        self.assertEqual(self.client.get(path).status_code,403)

    def test_book_without_file_has_no_download_and_missing_text_is_not_a_website(self):
        self.assertFalse(self.call('get',f'/app/api/books/{self.public.pk}/').json()['has_file'])
        self.assertEqual(self.call('post',f'/app/api/books/{self.public.pk}/download/',{}).status_code,400)
        self.assertEqual(self.call('get',f'/app/api/books/{self.public.pk}/content/').status_code,400)


class BotStatusTests(LibraryTests):
    def test_bot_card_changes_same_entry_status_as_miniapp(self):
        from .bot_commands import process_message
        from .models import Entry
        reply=process_message(101,'Первый',f'ui:status:{self.personal.pk}')
        labels=[label for row in reply.buttons for label,value in row]
        self.assertIn('Отложено',labels)
        process_message(101,'Первый',f'ui:setstatus:{self.personal.pk}:paused')
        self.assertEqual(Entry.objects.get(reader=self.reader,book=self.personal).status,'paused')
        process_message(101,'Первый',f'ui:setstatus:{self.foreign.pk}:reading')
        self.assertFalse(Entry.objects.filter(reader=self.reader,book=self.foreign).exists())


class DownloadAccessRegressionTests(FileTests):
    def test_ticket_rejects_transferred_private_book_and_supports_head(self):
        from urllib.parse import urlsplit
        from .models import Book
        pk=self.upload('book.txt',b'private original').json()['id']
        result=self.call('post',f'/app/api/books/{pk}/download/',{}).json()
        parts=urlsplit(result['url']);path=parts.path+'?'+parts.query
        head=self.client.head(path)
        self.assertEqual(head.status_code,200)
        self.assertIn('attachment',head['Content-Disposition'])
        Book.objects.filter(pk=pk).update(owner=self.other)
        self.assertEqual(self.client.get(path).status_code,404)


class AvailabilityFilterTests(LibraryTests):
    def test_catalog_hides_metadata_and_separates_online_from_downloadable(self):
        from .models import Book
        online = Book.objects.create(title='Онлайн', author='Автор', pages=20, online_url='https://example.org/read')
        downloadable = Book.objects.create(title='Файл', author='Автор', pages=20, telegram_file_id='telegram-file')
        both = Book.objects.create(title='Оба', author='Автор', pages=20, file='books/test.txt', online_url='https://example.org/read')
        Book.objects.create(title='Только источник каталога', pages=20, source_url='https://example.org/catalog')
        Book.objects.create(title='Некорректная ссылка', pages=20, online_url='javascript:alert(1)')
        def ids(suffix=''):
            response = self.call('get', '/app/api/books/?scope=catalog' + suffix)
            self.assertEqual(response.status_code, 200)
            return {book['id'] for book in response.json()['books']}
        self.assertEqual(ids(), {online.pk, downloadable.pk, both.pk})
        self.assertEqual(ids('&access=online'), {online.pk})
        self.assertEqual(ids('&access=download'), {downloadable.pk, both.pk})
        # Existing diary records stay accessible for notes and history.
        self.assertIn(self.public.pk, {book['id'] for book in self.call('get', '/app/api/books/').json()['books']})


class BookRatingTests(LibraryTests):
    def test_rate_finished_book_change_and_clear_updates_average_and_count(self):
        from .models import Entry
        Entry.objects.filter(reader=self.reader, book=self.public).update(status='finished', page=100)
        Entry.objects.create(reader=self.other, book=self.public, status='finished', page=100, rating=3)
        url = f'/app/api/books/{self.public.pk}/rating/'
        response = self.call('patch', url, {'rating': 5})
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.json()['rating'], response.json()['score'], response.json()['rating_count']), (5, 4.0, 2))
        response = self.call('patch', url, {'rating': 1})
        self.assertEqual((response.json()['score'], response.json()['rating_count']), (2.0, 2))
        response = self.call('patch', url, {'rating': None})
        self.assertEqual((response.json()['rating'], response.json()['score'], response.json()['rating_count']), (None, 3.0, 1))
        self.assertEqual(Entry.objects.get(reader=self.other, book=self.public).rating, 3)

    def test_invalid_unfinished_and_foreign_ratings_do_not_mutate(self):
        from .models import Entry
        url = f'/app/api/books/{self.public.pk}/rating/'
        self.assertEqual(self.call('patch', url, {'rating': 5}).status_code, 400)
        Entry.objects.filter(reader=self.reader, book=self.public).update(status='finished')
        for value in [True, '5', 0, 6, 2.5]:
            self.assertEqual(self.call('patch', url, {'rating': value}).status_code, 400)
        self.assertEqual(self.call('patch', f'/app/api/books/{self.foreign.pk}/rating/', {'rating': 5}).status_code, 404)
        self.assertIsNone(Entry.objects.get(reader=self.reader, book=self.public).rating)

    def test_unrated_book_has_no_invented_rating(self):
        data = self.call('get', f'/app/api/books/{self.public.pk}/').json()
        self.assertIsNone(data['score'])
        self.assertEqual(data['rating_count'], 0)


class TunnelExitDiagnosticsTests(TestCase):
    @override_settings(TELEGRAM_BOT_TOKEN=TOKEN, MINI_APP_DEV_READER_ID='101')
    def test_early_exit_keeps_ssh_output_and_exit_code_without_starting_children(self):
        import io
        import sys
        from unittest.mock import patch, MagicMock
        from django.core.management import call_command
        from django.core.management.base import CommandError
        Reader.objects.create(telegram_id=101, name='Owner')
        tunnel = MagicMock()
        # This real SSH error did not match the old live-report filter.
        tunnel.stdout = io.StringIO('kex_exchange_identification: read: Connection reset by peer\n')
        tunnel.poll.return_value = 255
        module = 'diary.management.commands.runminiapp.'
        with patch(module + 'subprocess.Popen', return_value=tunnel) as start, \
             patch(module + 'socket.socket'), patch(module + 'call_command'):
            with self.assertRaises(CommandError) as raised:
                call_command('runminiapp', cloudflared=sys.executable, stdout=io.StringIO())
        self.assertIn('Connection reset by peer', str(raised.exception))
        self.assertIn('255', str(raised.exception))
        self.assertEqual(start.call_count, 1)

    @override_settings(TELEGRAM_BOT_TOKEN=TOKEN, MINI_APP_DEV_READER_ID='101')
    def test_exit_diagnostic_redacts_bot_token(self):
        import io
        import sys
        from unittest.mock import patch, MagicMock
        from django.core.management import call_command
        from django.core.management.base import CommandError
        Reader.objects.create(telegram_id=101, name='Owner')
        tunnel = MagicMock()
        tunnel.stdout = io.StringIO('fatal transport error '+TOKEN+'\n')
        tunnel.poll.return_value = 255
        module = 'diary.management.commands.runminiapp.'
        with patch(module + 'subprocess.Popen', return_value=tunnel), \
             patch(module + 'socket.socket'), patch(module + 'call_command'):
            with self.assertRaises(CommandError) as raised:
                call_command('runminiapp', cloudflared=sys.executable, stdout=io.StringIO())
        self.assertIn('fatal transport error', str(raised.exception))
        self.assertNotIn(TOKEN, str(raised.exception))


@override_settings(TELEGRAM_BOT_TOKEN=TOKEN, MINI_APP_DEV_READER_ID=None, MINI_APP_ALLOWED_TELEGRAM_ID='')
class BookLoadingConcurrencyTests(TransactionTestCase):
    def test_loading_remote_book_does_not_block_saving_reading_position(self):
        self.check_remote_request('get', 'content')

    def test_downloading_remote_book_does_not_block_saving_reading_position(self):
        self.check_remote_request('post', 'download')

    def check_remote_request(self, method, endpoint):
        import tempfile
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        from django.db import close_old_connections
        from django.test import Client
        from .models import Book
        Reader.objects.create(telegram_id=101, name='Читатель')
        book = Book.objects.create(title='Remote book', pages=100, download_url='https://www.gutenberg.org/ebooks/1342.txt.utf-8')
        statuses = []
        def save_position():
            try:
                return Client().put(f'/app/api/books/{book.pk}/position/',
                    json.dumps({'locator': {'type': 'text', 'paragraph': 1}}),
                    content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=init_data()).status_code
            finally:
                close_old_connections()
        def fetch(url):
            with ThreadPoolExecutor(max_workers=1) as executor:
                statuses.append(executor.submit(save_position).result(timeout=10))
            return b'Chapter one\nBook text'
        with tempfile.TemporaryDirectory() as root, override_settings(MEDIA_ROOT=root), patch('diary.gutenberg.fetch_file', side_effect=fetch):
            response = getattr(self.client, method)(f'/app/api/books/{book.pk}/{endpoint}/', HTTP_X_TELEGRAM_INIT_DATA=init_data())
        self.assertEqual(statuses, [200])
        self.assertEqual(response.status_code, 200)
        if endpoint == 'content':
            self.assertEqual(response.json()['paragraphs'][1]['text'], 'Book text')
        else:
            self.assertIn('url', response.json())


class LauncherShutdownTests(TestCase):
    def test_second_ctrl_c_kills_remaining_children_and_reaps_them(self):
        from unittest.mock import MagicMock
        from .management.commands.runminiapp import stop_processes
        child = MagicMock()
        child.poll.return_value = None
        child.wait.side_effect = [KeyboardInterrupt(), 0]
        stop_processes([child])
        child.kill.assert_called_once()
        self.assertEqual(child.wait.call_count, 2)


class ReadingProgressDisplayTests(LibraryTests):
    def test_saved_reader_percentage_is_returned_in_library(self):
        url = f'/app/api/books/{self.personal.pk}/position/'
        self.assertEqual(self.call('put', url, {'locator': {'type': 'text', 'paragraph': 12, 'progress': 0.6}}).status_code, 200)
        rows = self.call('get', '/app/api/books/').json()['books']
        self.assertEqual(next(row for row in rows if row['id'] == self.personal.pk)['reading_progress'], 60)
        self.assertEqual(self.call('get', f'/app/api/books/{self.personal.pk}/').json()['reading_progress'], 60)

    def test_manual_progress_is_kept_when_reader_moves_back(self):
        self.call('post', f'/app/api/books/{self.personal.pk}/progress/', {'page': 25, 'minutes': 10})
        self.call('put', f'/app/api/books/{self.personal.pk}/position/', {'locator': {'type': 'text', 'progress': 0.2}})
        self.assertEqual(self.call('get', f'/app/api/books/{self.personal.pk}/').json()['reading_progress'], 50)

    def test_reader_progress_is_private_and_invalid_values_do_not_break_library(self):
        from .models import ReadingPosition
        ReadingPosition.objects.create(reader=self.other, book=self.public, locator={'progress': 0.9})
        for value in (True, 'bad', -1, 2):
            ReadingPosition.objects.update_or_create(reader=self.reader, book=self.public, defaults={'locator': {'progress': value}})
            self.assertEqual(self.call('get', f'/app/api/books/{self.public.pk}/').json()['reading_progress'], 0)

    def test_legacy_text_bookmark_uses_cached_file_without_network(self):
        import tempfile
        from django.core.files.base import ContentFile
        from .models import ReadingPosition
        with tempfile.TemporaryDirectory() as root, override_settings(MEDIA_ROOT=root):
            self.personal.file.save('legacy.txt', ContentFile(b'First\nSecond'), save=True)
            ReadingPosition.objects.create(reader=self.reader, book=self.personal, locator={'type': 'text', 'paragraph': 1, 'offset': 0})
            self.assertAlmostEqual(self.call('get', f'/app/api/books/{self.personal.pk}/').json()['reading_progress'], 100 * 5 / 11, places=2)


class MiniappForecastTests(LibraryTests):
    def test_forecast_uses_saved_reading_sessions_and_digital_progress(self):
        from .models import ReadingPosition
        self.call('post', f'/app/api/books/{self.personal.pk}/progress/', {'page': 20, 'minutes': 10})
        ReadingPosition.objects.create(reader=self.reader, book=self.personal, locator={'type': 'text', 'progress': 0.6})
        response = self.call('get', f'/app/api/books/{self.personal.pk}/forecast/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('2.0 стр/мин', response.json()['forecast'])
        self.assertIn('10 минут', response.json()['forecast'])

    def test_no_sessions_gives_miniapp_instructions_and_finished_book_is_complete(self):
        url = f'/app/api/books/{self.personal.pk}/forecast/'
        response = self.call('get', url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('Записать прогресс', response.json()['forecast'])
        self.assertNotIn('/progress', response.json()['forecast'])
        self.call('patch', f'/app/api/books/{self.personal.pk}/status/', {'status': 'finished'})
        self.assertEqual(self.call('get', url).json()['forecast'], 'Книга прочитана!')

    def test_forecast_does_not_disclose_another_readers_book_or_sessions(self):
        self.assertEqual(self.call('get', f'/app/api/books/{self.foreign.pk}/forecast/').status_code, 404)
        self.assertEqual(self.call('get', f'/app/api/books/{self.personal.pk}/forecast/', user=202).status_code, 404)
        from .models import Entry
        from .services import record_progress
        Entry.objects.create(reader=self.other, book=self.public)
        record_progress(self.other, self.public.pk, 20, 10)
        response = self.call('get', f'/app/api/books/{self.public.pk}/forecast/')
        self.assertIn('Записать прогресс', response.json()['forecast'])


class BookCoverTests(LibraryTests):
    def test_gutenberg_cover_is_in_book_api(self):
        self.personal.source_url = 'https://www.gutenberg.org/ebooks/1342'
        self.personal.save(update_fields=['source_url'])
        book = self.call('get', f'/app/api/books/{self.personal.pk}/').json()
        self.assertEqual(book['cover_url'], 'https://www.gutenberg.org/cache/epub/1342/pg1342.cover.medium.jpg')
        self.assertEqual(self.call('get', f'/app/api/books/{self.public.pk}/').json()['cover_url'], '')

    def test_untrusted_or_unrecognized_sources_do_not_generate_covers(self):
        from .covers import book_cover_url
        for source in ('', 'https://evil.test/ebooks/1342', 'javascript:alert(1)',
                       'https://user:password@www.gutenberg.org/ebooks/1342',
                       'https://www.gutenberg.org/ebooks/no-id', 'https://www.gutenberg.org/ebooks/1342?private=x'):
            self.personal.source_url = source
            self.assertEqual(book_cover_url(self.personal), '')
