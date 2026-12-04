"""Cover locations derived from the catalogue's Gutenberg identifiers."""
import re
from urllib.parse import urlsplit
from .gutenberg import gutenberg_url


def book_cover_url(book):
    source = book.source_url or ''
    if not gutenberg_url(source):
        return ''
    match = re.fullmatch(r'/ebooks/([1-9][0-9]*)/?', urlsplit(source).path)
    if not match:
        return ''
    number = match.group(1)
    return f'https://www.gutenberg.org/cache/epub/{number}/pg{number}.cover.medium.jpg'
