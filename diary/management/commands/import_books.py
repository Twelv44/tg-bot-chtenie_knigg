import json
import re
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from django.core.management.base import BaseCommand, CommandError
from diary.catalog import import_documents

MAX_BYTES = 5 * 1024 * 1024


class Command(BaseCommand):
    help = 'Импорт метаданных Open Library (до 100 книг за запрос, без файлов книг)'

    def add_arguments(self, parser):
        parser.add_argument('--query', default='subject:fiction')
        parser.add_argument('--language', default='rus', help='Трёхбуквенный код; all — без фильтра')
        parser.add_argument('--limit', type=int, default=40)
        parser.add_argument('--page', type=int, default=1)
        parser.add_argument('--input', help='Путь к сохранённому JSON-ответу Search API (без сети)')

    def handle(self, *args, **options):
        if not 1 <= options['limit'] <= 100 or options['page'] < 1:
            raise CommandError('limit: 1–100; page: от 1.')
        language = options['language']
        if not re.fullmatch('[a-z]{3}', language):
            raise CommandError('language: трёхбуквенный код или all.')
        try:
            if options['input']:
                with Path(options['input']).open('rb') as source:
                    raw = source.read(MAX_BYTES + 1)
            else:
                query = options['query']
                if language != 'all':
                    query = f'({query}) AND language:{language}'
                params = urlencode({'q': query, 'limit': options['limit'], 'page': options['page'],
                                    'fields': 'key,title,author_name,subject,number_of_pages_median'})
                request = Request('https://openlibrary.org/search.json?' + params,
                                  headers={'User-Agent': 'ReadingDiary/1.0', 'Accept': 'application/json'})
                with urlopen(request, timeout=30) as source:
                    raw = source.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise CommandError('Ответ превышает 5 МиБ. Уменьшите limit.')
            payload = json.loads(raw)
        except (OSError, URLError, ValueError) as error:
            raise CommandError(f'Не удалось прочитать каталог: {error}') from error
        if not isinstance(payload, dict) or not isinstance(payload.get('docs'), list):
            raise CommandError('Ожидается JSON-объект с массивом docs от Open Library Search API.')
        created, existing, skipped = import_documents(payload['docs'][:options['limit']])
        self.stdout.write(self.style.SUCCESS(
            f'Добавлено: {created}; уже в каталоге: {existing}; пропущено: {skipped}.'))
        self.stdout.write('Пропускаются записи без автора, названия, идентификатора или числа страниц. '
                          'Объём — медиана изданий; при необходимости уточните в админке.')
