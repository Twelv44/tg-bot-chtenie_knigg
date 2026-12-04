import json
import re
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from diary.gutenberg import STARTER, MAX_API, fetch_catalog, import_documents


class Command(BaseCommand):
    help = 'Каталог полных текстов Gutendex / Project Gutenberg: чтение онлайн и скачивание TXT'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=40)
        parser.add_argument('--language', default='all', help='Двухбуквенный код языка или all')
        group = parser.add_mutually_exclusive_group()
        group.add_argument('--starter', action='store_true', help='Сохранённая выдача API: минимум 30 книг, без сети')
        group.add_argument('--input', help='JSON-ответ Gutendex из файла')

    def handle(self, *args, **options):
        if not 1 <= options['limit'] <= 300 or not re.fullmatch(r'(?:all|[a-z]{2})', options['language']):
            raise CommandError('limit: 1–300; language: двухбуквенный код или all.')
        try:
            if options['starter'] or options['input']:
                path = STARTER if options['starter'] else Path(options['input'])
                with path.open('rb') as stream:
                    raw = stream.read(MAX_API + 1)
                if len(raw) > MAX_API:
                    raise ValueError('Каталог превышает 5 МиБ.')
                payload = json.loads(raw)
                if not isinstance(payload, dict) or not isinstance(payload.get('results'), list):
                    raise ValueError('Ожидается JSON Gutendex с массивом results.')
                documents = payload['results'][:options['limit']]
            else:
                documents = fetch_catalog(options['limit'], options['language'])
            created, existing, skipped = import_documents(documents)
        except (OSError, ValueError, TypeError) as error:
            raise CommandError(f'Импорт не выполнен: {error}. Доступен импорт без сети: --starter') from error
        self.stdout.write(self.style.SUCCESS(f'Добавлено: {created}; уже в каталоге: {existing}; пропущено: {skipped}.'))
        self.stdout.write('Полный TXT загружается и кешируется при первом чтении или скачивании. Объём в дневнике условный: 100 страниц.')
