"""Bounded private uploads and server-only Telegram downloads."""
import io
import json
import os
import posixpath
from pathlib import Path, PurePosixPath
import urllib.parse
import urllib.request
import zipfile
from xml.parsers import expat
from xml.etree import ElementTree as ET
from django.conf import settings
from django.core.files.base import ContentFile
from .models import Book

MAX_FILE = 20 * 1024 * 1024
MAX_UNPACKED = 100 * 1024 * 1024
FORMATS = {'.txt': 'txt', '.fb2': 'fb2', '.epub': 'epub', '.pdf': 'pdf'}


def read_bounded(stream, limit=MAX_FILE):
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Для читалки подходят файлы до 20 МиБ.')
    return data


def safe_xml(data):
    # Expat recognizes declarations even in UTF-16, unlike byte-string filtering.
    parser = expat.ParserCreate()
    def reject(*args):
        raise ValueError('DTD и XML-сущности в книге не поддерживаются.')
    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    try:
        parser.Parse(data, True)
        return ET.fromstring(data)
    except (expat.ExpatError, ET.ParseError):
        raise ValueError('Некорректный XML книги.') from None


def local_name(tag):
    return tag.rsplit('}', 1)[-1]


def decode_text(data):
    for encoding in ('utf-8-sig', 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'cp1251'):
        try:
            text = data.decode(encoding)
            if any(ord(c) < 32 and c not in '\n\r\t' for c in text):
                raise ValueError('Файл не похож на текстовую книгу.')
            return text
        except UnicodeError:
            continue
    raise ValueError('Не удалось прочитать кодировку текста.')


def validate_epub(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 2000 or sum(i.file_size for i in entries) > MAX_UNPACKED:
                raise ValueError('Слишком большой распакованный EPUB (до 100 МиБ и 2000 элементов).')
            names = [i.filename for i in entries]
            if len(set(names)) != len(names):
                raise ValueError('Повторяющиеся пути EPUB.')
            for name in names:
                if '\\' in name or name.startswith('/') or '..' in PurePosixPath(name).parts or ':' in name:
                    raise ValueError('Недопустимый путь в EPUB.')
            if archive.read('mimetype').strip() != b'application/epub+zip':
                raise ValueError('Некорректный формат EPUB.')
            container = safe_xml(archive.read('META-INF/container.xml'))
            rootfile = next((e.get('full-path') for e in container.iter() if local_name(e.tag) == 'rootfile'), None)
            if not rootfile or rootfile not in names:
                raise ValueError('Не найдено оглавление EPUB.')
            package = safe_xml(archive.read(rootfile))
            if local_name(package.tag) != 'package':
                raise ValueError('Некорректная структура EPUB.')
            # Validate readable content and disallow external active documents.
            base = posixpath.dirname(rootfile)
            for element in package.iter():
                if local_name(element.tag) == 'item' and element.get('media-type') in ('application/xhtml+xml', 'image/svg+xml'):
                    href = urllib.parse.unquote(element.get('href', ''))
                    if urllib.parse.urlsplit(href).scheme or href.startswith('/'):
                        raise ValueError('Внешние главы EPUB не поддерживаются.')
                    path = posixpath.normpath(posixpath.join(base, href.split('#')[0]))
                    if path not in names:
                        raise ValueError('В EPUB отсутствует глава.')
                    safe_xml(archive.read(path))
            if archive.testzip():
                raise ValueError('Повреждённый EPUB.')
    except (zipfile.BadZipFile, KeyError, RuntimeError, NotImplementedError, OSError):
        raise ValueError('Не удалось прочитать EPUB.') from None


def inspect_file(name, data):
    fmt = FORMATS.get(Path(name).suffix.lower())
    if not fmt:
        raise ValueError('Подойдут PDF, EPUB, FB2 или TXT.')
    if not data or len(data) > MAX_FILE:
        raise ValueError('Файл должен быть непустым и не больше 20 МиБ.')
    result = {'format': fmt}
    if fmt == 'pdf':
        if not data.startswith(b'%PDF-'):
            raise ValueError('Файл не похож на PDF.')
    elif fmt == 'epub':
        validate_epub(data)
    elif fmt == 'txt':
        text = decode_text(data)
        result['paragraphs'] = [{'text': line.strip(), 'heading': False} for line in text.splitlines() if line.strip()]
    else:
        root = safe_xml(data)
        if local_name(root.tag) != 'FictionBook':
            raise ValueError('Файл не похож на FB2.')
        paragraphs = []
        def visit(node, heading=False):
            name = local_name(node.tag)
            if name in ('binary', 'description'):
                return
            if name in ('p', 'v', 'subtitle'):
                text = ''.join(node.itertext()).strip()
                if text:
                    paragraphs.append({'text': text, 'heading': heading or name == 'subtitle'})
            else:
                for child in node:
                    visit(child, heading or name == 'title')
        for body in root:
            if local_name(body.tag) == 'body':
                visit(body)
        result['paragraphs'] = paragraphs
    if 'paragraphs' in result and not result['paragraphs']:
        raise ValueError('В книге не найден текст.')
    return result


def download_telegram_file(file_id):
    token = settings.TELEGRAM_BOT_TOKEN
    if not token:
        raise ValueError('Для получения старого вложения нужен TELEGRAM_BOT_TOKEN.')
    try:
        payload = urllib.parse.urlencode({'file_id': file_id}).encode()
        with urllib.request.urlopen(f'https://api.telegram.org/bot{token}/getFile', data=payload, timeout=15) as response:
            metadata = json.loads(read_bounded(response, 65536))
        result = metadata.get('result', {})
        if not metadata.get('ok'):
            raise ValueError
        if result.get('file_size', 0) > MAX_FILE:
            raise ValueError('Файл больше 20 МиБ. Скачайте его через бота.')
        path = result.get('file_path', '')
        if not path or path.startswith('/') or '..' in path.split('/') or any(c in path for c in '?#\\'):
            raise ValueError
        with urllib.request.urlopen(f'https://api.telegram.org/file/bot{token}/{urllib.parse.quote(path, safe="/")}', timeout=20) as response:
            return read_bounded(response)
    except Exception:
        # Never expose exception text: URLs can contain the bot token.
        raise ValueError('Не удалось получить файл из Telegram. Проверьте подключение и размер до 20 МиБ или загрузите файл заново.') from None


def prepare_book_file(book):
    if book.file:
        try:
            with book.file.open('rb') as stream:
                data = read_bounded(stream)
        except OSError:
            raise ValueError('Файл книги недоступен. Загрузите его заново.') from None
        result = inspect_file(book.file.name, data)
    elif book.telegram_file_id:
        data = download_telegram_file(book.telegram_file_id)
        result = inspect_file(book.telegram_file_name, data)
        # Save once without overwriting another request's cached file.
        from django.core.files.storage import default_storage
        saved = default_storage.save('books/' + os.path.basename(book.telegram_file_name), ContentFile(data))
        if Book.objects.filter(pk=book.pk, file='').update(file=saved):
            book.file.name = saved
        else:
            default_storage.delete(saved)
    elif book.download_url:
        from .gutenberg import fetch_file
        from django.core.files.storage import default_storage
        data = fetch_file(book.download_url)
        result = inspect_file('book.txt', data)
        saved = default_storage.save(f'books/gutenberg-{book.pk}.txt', ContentFile(data))
        if Book.objects.filter(pk=book.pk, file='').update(file=saved):
            book.file.name = saved
        else:
            default_storage.delete(saved)
    else:
        raise ValueError('У этой книги пока нет файла. Откройте ссылку на источник или добавьте своё издание с файлом.')
    return {**result, 'data': data}
