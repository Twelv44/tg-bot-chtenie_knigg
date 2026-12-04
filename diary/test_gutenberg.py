"""Full-text catalog import and bounded, trusted book-file loading."""
import io
import json
import tempfile
from pathlib import Path
from unittest.mock import patch
from django.core.management import call_command
from django.test import TestCase, override_settings
from .models import Book, Entry, Reader
from .test_miniapp import TOKEN, init_data


def document(pk=1342, **changes):
    return {'id': pk, 'title': 'Pride and Prejudice', 'authors': [{'name': 'Austen, Jane'}],
            'copyright': False, 'media_type': 'Text', 'languages': ['en'],
            'bookshelves': ['Category: Romance', 'Category: Classics of Literature'],
            'subjects': ['Love stories'], 'formats': {
                'text/html': f'https://www.gutenberg.org/ebooks/{pk}.html.images',
                'text/plain; charset=utf-8': f'https://www.gutenberg.org/ebooks/{pk}.txt.utf-8'}, **changes}


@override_settings(TELEGRAM_BOT_TOKEN=TOKEN, MINI_APP_DEV_READER_ID=None)
class GutenbergTests(TestCase):
    def test_import_requires_both_links_and_preserves_progress_and_corrections(self):
        from .gutenberg import import_documents
        self.assertEqual(import_documents([document(), document(2, copyright=True), document(3, formats={})]), (1, 0, 2))
        book = Book.objects.get(source_url='https://www.gutenberg.org/ebooks/1342')
        self.assertTrue(book.download_url.endswith('.txt.utf-8'))
        self.assertIn('Романтика', book.tags)
        self.assertIn('Английский', book.tags)
        reader = Reader.objects.create(telegram_id=101, name='Читатель')
        Entry.objects.create(reader=reader, book=book, page=12)
        book.title = 'Моё название'; book.save()
        self.assertEqual(import_documents([document()]), (0, 1, 0))
        book.refresh_from_db()
        self.assertEqual(book.title, 'Моё название')
        self.assertEqual(book.entry_set.get().page, 12)
        rows = self.client.get('/app/api/books/?scope=catalog&access=download', HTTP_X_TELEGRAM_INIT_DATA=init_data()).json()['books']
        self.assertEqual(rows[0]['tags'], book.tags)
        self.assertTrue(rows[0]['has_file'])

    def test_bundled_real_catalog_has_at_least_30_books_with_both_links(self):
        from .gutenberg import STARTER, import_documents
        payload = json.loads(STARTER.read_text())
        import_documents(payload['results'])
        self.assertGreaterEqual(Book.objects.exclude(download_url='').exclude(online_url='').count(), 30)
        self.assertFalse(Book.objects.filter(tags=[]).exists())
        call_command('import_gutenberg', starter=True, verbosity=0, stdout=io.StringIO())
        self.assertEqual(Book.objects.count(), len([d for d in payload['results'] if d['copyright'] is False]))

    def test_only_trusted_https_downloads_and_no_unsafe_redirects(self):
        from .gutenberg import trusted_file_url, SafeRedirect
        self.assertTrue(trusted_file_url(document()['formats']['text/plain; charset=utf-8']))
        for url in ['http://www.gutenberg.org/ebooks/1.txt.utf-8', 'https://gutenberg.org.evil.test/a.txt',
                    'https://127.0.0.1/a.txt', 'https://www.gutenberg.org:123/a.txt',
                    'https://user@www.gutenberg.org/a.txt', 'https://www.gutenberg.org/ebooks/1.html']:
            self.assertFalse(trusted_file_url(url), url)
        with self.assertRaises(ValueError):
            SafeRedirect().redirect_request(None, None, 302, '', {}, 'http://127.0.0.1/private')

    def test_remote_file_cached_for_reading_and_device_download(self):
        from .gutenberg import import_documents
        from .miniapp_files import prepare_book_file
        import_documents([document()])
        book = Book.objects.get()
        data = b'Chapter one\n\nThe complete text of the test book.'
        with tempfile.TemporaryDirectory() as root, override_settings(MEDIA_ROOT=root):
            with patch('diary.gutenberg.fetch_file', return_value=data) as fetch:
                result = prepare_book_file(book)
                self.assertEqual(result['data'], data)
                self.assertEqual(result['format'], 'txt')
                book.refresh_from_db()
                self.assertTrue(book.file)
                self.assertEqual(prepare_book_file(book)['data'], data)
                fetch.assert_called_once()
            response = self.client.post(f'/app/api/books/{book.pk}/download/', HTTP_X_TELEGRAM_INIT_DATA=init_data())
            self.assertEqual(response.status_code, 200)
            downloaded = self.client.get(response.json()['url'])
            self.assertEqual(b''.join(downloaded.streaming_content), data)

    def test_tags_and_access_filters_work_together(self):
        from .gutenberg import import_documents
        import_documents([document()])
        header = {'HTTP_X_TELEGRAM_INIT_DATA': init_data()}
        response = self.client.get('/app/api/books/?scope=catalog&access=download&tag=Романтика', **header)
        self.assertEqual(len(response.json()['books']), 1)
        self.assertEqual(self.client.get('/app/api/books/?scope=catalog&access=online&tag=Романтика', **header).json()['books'], [])
        self.assertEqual(self.client.get('/app/api/books/?scope=catalog&tag=Детектив', **header).json()['books'], [])

    def test_existing_bot_import_keeps_download_and_tags(self):
        from dataclasses import asdict
        from .online import parse_gutenberg
        from .interface import save_import
        item = parse_gutenberg(document())
        self.assertTrue(item.download_url)
        reader = Reader.objects.create(telegram_id=101, name='Читатель')
        book = save_import(reader, asdict(item), 250)
        self.assertEqual(book.download_url, item.download_url)
        self.assertIn('Романтика', book.tags)
        self.assertTrue(book.has_readable_file)

    def test_provider_failure_does_not_cache_error_page(self):
        from .gutenberg import import_documents
        from .miniapp_files import prepare_book_file
        import_documents([document()])
        book = Book.objects.get()
        with patch('diary.gutenberg.fetch_file', side_effect=ValueError('Источник недоступен')):
            with self.assertRaises(ValueError):
                prepare_book_file(book)
        book.refresh_from_db()
        self.assertFalse(book.file)

    def test_gutenberg_http_alias_redirect_is_upgraded_to_https(self):
        from urllib.request import Request
        from .gutenberg import SafeRedirect
        redirect = SafeRedirect().redirect_request(Request('https://www.gutenberg.org/ebooks/49297.txt.utf-8'),
            None, 302, '', {}, 'http://www.gutenberg.org/cache/epub/49297/pg49297.txt')
        self.assertEqual(redirect.full_url, 'https://www.gutenberg.org/cache/epub/49297/pg49297.txt')

    def test_import_backfills_links_on_existing_catalog_without_resetting_diary(self):
        from .gutenberg import import_documents
        book = Book.objects.create(source_url='https://www.gutenberg.org/ebooks/1342',
            title='Исправленное название', author='Автор', pages=250)
        reader = Reader.objects.create(telegram_id=101, name='Читатель')
        Entry.objects.create(reader=reader, book=book, page=40)
        self.assertEqual(import_documents([document()]), (0, 1, 0))
        book.refresh_from_db()
        self.assertTrue(book.download_url)
        self.assertTrue(book.online_url)
        self.assertIn('Романтика', book.tags)
        self.assertEqual((book.title, book.pages, book.entry_set.get().page), ('Исправленное название', 250, 40))
