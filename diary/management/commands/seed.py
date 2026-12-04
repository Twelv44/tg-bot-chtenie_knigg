from django.core.management.base import BaseCommand
from diary.models import Book
class Command(BaseCommand):
    help = 'Добавить стартовый каталог без файлов книг'
    def handle(self, *args, **options):
        for title, author, genre, pages in [
            ('Евгений Онегин', 'Александр Пушкин', 'Классика', 224),
            ('Преступление и наказание', 'Фёдор Достоевский', 'Классика', 672),
            ('Вокруг света за восемьдесят дней', 'Жюль Верн', 'Приключения', 320),
            ('Алиса в Стране чудес', 'Льюис Кэрролл', 'Фэнтези', 160),
            ('Маленькие женщины', 'Луиза Мэй Олкотт', 'Роман', 480),
        ]:
            Book.objects.get_or_create(title=title, author=author, defaults={'genre': genre, 'pages': pages, 'description': 'Число страниц примерное; укажите объём вашего издания.'})
        self.stdout.write(self.style.SUCCESS('Каталог подготовлен.'))
