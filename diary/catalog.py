"""Import metadata from Open Library Search API; never download book contents."""
import re
from django.db import transaction
from .models import Book


@transaction.atomic
def import_documents(documents):
    created = existing = skipped = 0
    for document in documents:
        if not isinstance(document, dict):
            skipped += 1
            continue
        key = document.get('key', '')
        if isinstance(key, str) and re.fullmatch(r'OL\d+W', key):
            key = '/works/' + key
        title = document.get('title')
        pages = document.get('number_of_pages_median')
        authors = document.get('author_name')
        if (not isinstance(key, str) or not re.fullmatch(r'/works/OL\d+W', key)
                or not isinstance(title, str) or not title.strip()
                or type(pages) is not int or not 1 <= pages <= 100000
                or not isinstance(authors, list) or not authors
                or not all(isinstance(author, str) for author in authors)):
            skipped += 1
            continue
        subjects = document.get('subject', [])
        genre = subjects[0] if isinstance(subjects, list) and subjects and isinstance(subjects[0], str) else 'Без жанра'
        url = 'https://openlibrary.org' + key
        # Preserve librarian corrections and existing reader progress on repeat imports.
        _, added = Book.objects.get_or_create(source_url=url, defaults={
            'title': title.strip()[:250], 'author': ', '.join(authors)[:200],
            'genre': genre[:100], 'pages': pages,
            'description': f'Источник: {url}\nОбъём {pages} стр. — медиана по изданиям Open Library. '
                           'Уточните объём вашего издания перед чтением. Файл книги не импортирован.',
        })
        created += int(added)
        existing += int(not added)
    return created, existing, skipped
