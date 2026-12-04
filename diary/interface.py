"""Button-based navigation and persistent, per-reader conversations."""
from dataclasses import asdict, replace, replace
from pathlib import Path
from uuid import uuid4
from django.db import transaction
from django.db.models import Q, Avg
from .models import Book, Entry
from .bot_commands import Reply, create_personal_book, execute_command
from .services import record_progress, recommendations, forecast, set_book_status
from . import online
from .miniapp_links import miniapp_url

MAIN_MENU = (
    ('🔎 Найти книгу', '📚 Мои книги'),
    ('➕ Добавить свою', '📊 Мой прогресс'),
    ('📖 Каталог', '❓ Помощь'),
    ('🏠 Главное меню',),
)
HOME = ('🏠 Главное меню', 'ui:home')
BACK = ('⬅️ Назад', 'ui:back')
NAV = ((BACK, HOME),)


def answer(reader, text, rows=()):
    return Reply(text, reader.pk, buttons=tuple(rows))


def visible(reader):
    return Book.objects.filter(Q(owner__isnull=True) | Q(owner=reader))


def state(reader, step, **data):
    previous = dict(reader.ui_state)
    history = previous.pop('history', [])
    if previous:
        history = (history + [previous])[-10:]
    reader.ui_state = {'step': step, **data, 'token': uuid4().hex[:12], 'history': history}
    reader.save(update_fields=['ui_state'])


def clear(reader):
    reader.ui_state = {}
    reader.save(update_fields=['ui_state'])


def home(reader):
    clear(reader)
    return replace(answer(reader, '📚 Ваша библиотека и цитатник\n\n'
                  'Книги, цитаты и прогресс доступны в мини-приложении. '
                  'Откройте его кнопкой «📖 Библиотека» в меню Telegram '
                  'или кнопкой под сообщением.'), launch_library=True)


def prompt(reader):
    data = reader.ui_state
    step = data.get('step')
    texts = {
        'search': '🔎 Напишите название книги или имя автора.',
        'new_title': '➕ Добавим вашу книгу. Она будет доступна только вам.\n\nКак называется книга?',
        'new_author': 'Кто автор книги? Напишите имя автора.',
        'new_pages': 'Сколько страниц в вашем издании? Введите целое число от 1 до 100000.',
        'new_source': 'Отправьте файл книги (PDF, EPUB, FB2 или TXT) или ссылку для чтения.\n'
                      'Можно нажать «Без файла и ссылки» и просто вести дневник.',
        'minutes': 'Сколько минут вы читали? Введите целое число от 1 до 1440.',
        'goal': 'Сколько книг хотите прочитать за этот год? Введите число от 1 до 10000.',
        'review': 'Напишите ваш отзыв. Новый отзыв заменит предыдущий.',
        'note': 'Напишите заметку о книге. Новая заметка заменит предыдущую.',
        'quote': 'Пришлите текст цитаты, которую хотите сохранить.',
    }
    if step == 'page':
        entry = Entry.objects.select_related('book').get(reader=reader, book_id=data['book_id'])
        text = f'📖 «{entry.book.title}»\nДо какой страницы дочитали? Введите число от {entry.page + 1} до {entry.book.pages}.'
    elif step == 'import_pages':
        item = data['item']
        text = f'📚 «{item["title"]}»\nСколько страниц в вашем издании? Введите число от 1 до 100000.'
        if item.get('pages'):
            return answer(reader, text, ((('Использовать ' + str(item['pages']), f'ui:pages:{item["pages"]}:{data["token"]}'),),) + NAV)
    else:
        text = texts.get(step, 'Выберите действие в главном меню.')
    rows = ((('Без файла и ссылки', f'ui:skip:{data["token"]}'),),) + NAV if step == 'new_source' else NAV
    return answer(reader, text, rows)


def book_card(reader, book_id, notice=''):
    book = visible(reader).get(pk=book_id)
    entry = Entry.objects.filter(reader=reader, book=book).first()
    text = f'📖 {book.title}\n✍️ {book.author}\n📄 {book.pages} страниц'
    if entry:
        text += f'\n{entry.get_status_display()} · {entry.page}/{book.pages} стр.'
        if entry.rating:
            text += f'\n⭐ Оценка: {entry.rating}/5'
        if entry.review:
            text += '\n\nОтзыв: ' + entry.review[:800]
        if entry.notes:
            text += '\n\nЗаметка: ' + entry.notes[:800]
    elif book.description:
        text += '\n\n' + book.description[:800]
    rows = []
    if not book.has_readable_file:
        text += '\n\nФайл книги пока не добавлен. Для чтения и скачивания загрузите своё издание; внешний источник открывается отдельно.'
    if miniapp_url():
        label = '📖 Открыть в читалке' if book.has_readable_file else '📚 Карточка и заметки'
        rows.append(((label, f'miniapp:{book.pk}'),))
        rows.append((('📓 Цитатник и заметки', 'miniapp:notes'),))
    if book.online_url:
        rows.append((('🌐 Внешний источник книги', book.online_url),))
    if book.has_readable_file:
        rows.append((('📥 Скачать книгу', f'ui:download:{book.pk}'),))
    if not entry:
        rows.append((('➕ В мои книги', f'ui:add:{book.pk}'),))
    else:
        if entry.page < book.pages:
            rows.append((('📖 Записать прогресс', f'ui:progress:{book.pk}'),))
        rows.append((('✍️ Отзыв', f'ui:review:{book.pk}'), ('📝 Заметка', f'ui:note:{book.pk}')))
        rows.append((('💬 Сохранить цитату', f'ui:quote:{book.pk}'), ('🔮 Прогноз', f'ui:forecast:{book.pk}')))
        if entry.status == 'finished':
            rows.append(tuple((f'⭐ {rating}', f'ui:rate:{book.pk}:{rating}') for rating in range(1, 6)))
    rows.append((('📌 Изменить статус', f'ui:status:{book.pk}'),))
    rows.append((('⬅️ Мои книги', 'ui:my'), HOME))
    return answer(reader, (notice + '\n\n' if notice else '') + text, rows)


def book_list(reader, mode='my', page=0):
    page = max(0, page)
    if mode == 'my':
        books = visible(reader).filter(entry__reader=reader).order_by('entry__status', 'title', 'pk')
        heading = '📚 Мои книги'
    elif mode == 'recommend':
        books = list(recommendations(reader))
        heading = '✨ Рекомендуем почитать'
    elif mode == 'top':
        books = Book.objects.filter(owner__isnull=True).annotate(score=Avg('entry__rating')).filter(score__isnull=False).order_by('-score', 'title', 'pk')
        heading = '⭐ Рейтинг читателей'
    else:
        books = visible(reader).order_by('title', 'pk')
        heading = '📖 Каталог'
    batch = list(books[page * 8:page * 8 + 9])
    rows = [((f'{book.title[:45]} — {book.author[:25]}', f'ui:book:{book.pk}'),) for book in batch[:8]]
    navigation = []
    if page:
        navigation.append(('⬅️ Предыдущие', f'ui:list:{mode}:{page-1}'))
    if len(batch) > 8:
        navigation.append(('Следующие ➡️', f'ui:list:{mode}:{page+1}'))
    if navigation:
        rows.append(tuple(navigation))
    if not batch:
        heading += '\n\nЗдесь пока нет книг. Найдите книгу или добавьте свою.'
    else:
        heading += '\n\nНажмите на книгу, чтобы открыть её карточку.'
    rows += [(('🔎 Найти книгу', 'ui:search'), ('➕ Добавить свою', 'ui:new')), (HOME,)]
    return answer(reader, heading, rows)


def search(reader, query):
    if not query.strip() or len(query) > 200:
        raise ValueError('Напишите название или автора: от 1 до 200 символов.')
    local = list(visible(reader).filter(Q(title__icontains=query) | Q(author__icontains=query)).order_by('title')[:8])
    items, errors = online.search_books(query)
    rows = [((f'📖 {b.title[:42]} — {b.author[:22]}', f'ui:book:{b.pk}'),) for b in local]
    rows += [((f'🌐 {b.title[:42]} — {b.author[:22]}', f'ui:external:{b.provider}:{b.identifier}'),) for b in items]
    text = '🔎 Результаты поиска\n\nВыберите книгу.' if rows else 'Ничего не найдено. Попробуйте другое название или добавьте свою книгу.'
    if errors:
        text += '\n\nНекоторые источники сейчас недоступны. Можно повторить поиск позже.'
    state(reader, 'search')
    rows += [(('🔎 Другой поиск', 'ui:search'), ('➕ Добавить свою', 'ui:new')), (HOME,)]
    return answer(reader, text, rows)


@transaction.atomic
def save_import(reader, item, pages):
    book, _ = Book.objects.get_or_create(source_url=item['source_url'], defaults={
        'title': item['title'][:250], 'author': item['author'][:200], 'genre': 'Без жанра',
        'pages': pages, 'online_url': item['online_url'], 'download_url': item.get('download_url', ''), 'tags': list(item.get('tags', []))})
    if pages != book.pages:
        book, _ = Book.objects.get_or_create(owner=reader, title=item['title'][:250],
            author=item['author'][:200], pages=pages, description=f'Источник: {item["source_url"]}',
            defaults={'genre': 'Личное издание', 'online_url': item['online_url'], 'download_url': item.get('download_url', ''), 'tags': list(item.get('tags', []))})
    elif item['online_url'] and not book.online_url:
        book.online_url = item['online_url']
        book.save(update_fields=['online_url'])
    Entry.objects.get_or_create(reader=reader, book=book)
    return book


def finish_personal(reader, source='', file_id='', file_name=''):
    data = reader.ui_state
    # Reuse validation without interpreting separators inside the wizard's free text.
    book = create_personal_book(reader, f'{data["title"]} | {data["author"]} | {data["pages"]}' +
                                (f' | {source}' if source else ''), file_id, file_name)
    clear(reader)
    return book_card(reader, book.pk, '✅ Личная книга добавлена!')


def handle_attachment(reader, file_id, file_name):
    if reader.ui_state.get('step') != 'new_source':
        return None
    if Path(file_name).suffix.lower() not in ('.pdf', '.epub', '.fb2', '.txt'):
        return replace(answer(reader, 'Подойдёт файл PDF, EPUB, FB2 или TXT. Пришлите другой файл или ссылку.', NAV), outcome='error')
    return finish_personal(reader, file_id=file_id, file_name=file_name)


def handle_message(reader, text):
    try:
        with transaction.atomic():
            return route(reader, text.strip())
    except (Book.DoesNotExist, Entry.DoesNotExist):
        clear(reader)
        return replace(answer(reader, 'Эта книга не найдена или недоступна. Выберите другую в меню.', ((('📚 Мои книги', 'ui:my'), HOME),)), outcome='error')
    except (ValueError, TypeError) as error:
        return replace(answer(reader, str(error) or 'Проверьте ответ и попробуйте ещё раз.', NAV), outcome='error')


def route(reader, text):
    aliases = {'🔎 Найти книгу': 'ui:search', '📚 Мои книги': 'ui:my',
               '➕ Добавить свою': 'ui:new', '📊 Мой прогресс': 'ui:stats',
               '📖 Каталог': 'ui:catalog', '❓ Помощь': 'ui:help',
               '📖 Открыть библиотеку': 'ui:library'}
    text = aliases.get(text, text)
    if text in ('/start', '/menu', '/cancel', '🏠 Главное меню', 'ui:home'):
        return home(reader)
    if text == 'ui:back':
        history = reader.ui_state.get('history', [])
        if not history:
            return home(reader)
        previous = history[-1]
        reader.ui_state = {**previous, 'history': history[:-1]}
        reader.save(update_fields=['ui_state'])
        return prompt(reader)
    if text.startswith('ui:'):
        parts = text.split(':')
        action = parts[1]
        if action == 'status' and len(parts) == 3:
            book = visible(reader).get(pk=int(parts[2]))
            rows = tuple(((label, f'ui:setstatus:{book.pk}:{value}'),) for value, label in Entry.STATUSES)
            return answer(reader, f'📌 «{book.title}»\nВыберите статус. Прочитанная книга будет отмечена завершённой.', rows + ((HOME,),))
        if action == 'setstatus' and len(parts) == 4:
            entry = set_book_status(reader, int(parts[2]), parts[3])
            return book_card(reader, entry.book_id, '✅ Статус сохранён.')
        if action == 'library':
            clear(reader)
            if not miniapp_url():
                return answer(reader, 'Читалка пока не запущена. Запустите start-miniapp.sh и отправьте /start.')
            return answer(reader, 'Откройте библиотеку кнопкой ниже — Telegram передаст ваш аккаунт.',
                          ((('📖 Открыть библиотеку', 'miniapp:library'),),))
        if action in ('search', 'new', 'goal'):
            clear(reader)
            state(reader, {'new': 'new_title'}.get(action, action))
            return prompt(reader)
        if action in ('my', 'catalog', 'recommend', 'top'):
            clear(reader)
            return book_list(reader, action)
        if action == 'list' and len(parts) == 4 and parts[2] in ('my', 'catalog', 'recommend', 'top'):
            clear(reader)
            return book_list(reader, parts[2], min(10000, int(parts[3])))
        if action == 'help':
            clear(reader)
            return answer(reader, '❓ Как пользоваться\n\n1. Нажмите «Найти книгу» и напишите название.\n'
                          '2. Выберите книгу и добавьте её в «Мои книги».\n'
                          '3. В карточке можно читать онлайн, скачать файл или записать прогресс.\n'
                          '4. Если книги нет, нажмите «Добавить свою» — я задам вопросы по очереди.\n\n'
                          '«Назад» возвращает к предыдущему вопросу. «Главное меню» отменяет ввод.',
                          ((('✨ Рекомендации', 'ui:recommend'), ('⭐ Рейтинг', 'ui:top')),
                           (('💬 Мои цитаты', 'ui:quotes'), HOME)))
        if action in ('stats', 'quotes'):
            clear(reader)
            result = execute_command(reader, '/stats' if action == 'stats' else '/quotes')
            text_result = result.text.replace('Задайте цель: /goal число', 'Поставьте цель кнопкой ниже').replace('Цитат пока нет. /quote ID текст', 'Цитат пока нет. Откройте книгу в «Мои книги» и нажмите «Сохранить цитату».')
            return answer(reader, text_result, ((('🎯 Цель на год', 'ui:goal'), ('✨ Рекомендации', 'ui:recommend')), (HOME,)))
        if action == 'external' and len(parts) == 4:
            try:
                item = online.fetch_book(parts[2], parts[3])
            except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
                return answer(reader, 'Источник сейчас недоступен. Повторите поиск позже.', ((('🔎 Поиск', 'ui:search'), HOME),))
            state(reader, 'import_pages', item=asdict(item))
            return prompt(reader)
        if action in ('skip', 'pages'):
            expected = 'new_source' if action == 'skip' else 'import_pages'
            valid_length = len(parts) == (3 if action == 'skip' else 4)
            if (reader.ui_state.get('step') != expected or not valid_length
                    or parts[-1] != reader.ui_state.get('token')):
                return answer(reader, 'Эта кнопка относится к завершённому шагу. Выберите действие в меню.', ((HOME,),))
            return consume(reader, '' if action == 'skip' else parts[2])
        if action in ('book', 'add', 'download', 'progress', 'review', 'note', 'quote', 'forecast', 'rate') and len(parts) >= 3:
            book = visible(reader).get(pk=int(parts[2]))
            if action == 'book':
                clear(reader)
                return book_card(reader, book.pk)
            if action == 'add':
                Entry.objects.get_or_create(reader=reader, book=book)
                clear(reader)
                return book_card(reader, book.pk, '✅ Книга в вашей библиотеке!')
            if action == 'download':
                return execute_command(reader, f'/download {book.pk}')
            entry = Entry.objects.get(reader=reader, book=book)
            if action == 'forecast':
                result = forecast(entry).replace('Сначала запишите сеанс чтения: /progress ID страница минуты.', 'Сначала нажмите «Записать прогресс» в карточке книги.')
                return answer(reader, result, ((('⬅️ К книге', f'ui:book:{book.pk}'), HOME),))
            if action == 'rate' and len(parts) == 4:
                rating = int(parts[3])
                if entry.status != 'finished' or not 1 <= rating <= 5:
                    raise ValueError('Оценить можно прочитанную книгу: от 1 до 5 звёзд.')
                entry.rating = rating
                entry.save(update_fields=['rating'])
                return book_card(reader, book.pk, '✅ Оценка сохранена!')
            if action == 'progress' and entry.page >= book.pages:
                return book_card(reader, book.pk, 'Эта книга уже прочитана!')
            if action in ('progress', 'review', 'note', 'quote'):
                clear(reader)
                state(reader, 'page' if action == 'progress' else action, book_id=book.pk)
                return prompt(reader)
        return answer(reader, 'Эта кнопка больше не действует. Выберите действие в меню.', ((HOME,),))
    if text.startswith('/'):
        clear(reader)
        return None  # Keep existing text commands for experienced readers.
    if reader.ui_state:
        if not text:
            return answer(reader, 'Пришлите текст ответа или файл книги подходящего формата. Чтобы отменить ввод, нажмите «Главное меню».', NAV)
        return consume(reader, text)
    return answer(reader, 'Выберите действие в меню под полем ввода. Для поиска нажмите «🔎 Найти книгу».')


def integer(text, maximum, minimum=1):
    try:
        value = int(text)
    except (ValueError, TypeError):
        raise ValueError(f'Введите целое число от {minimum} до {maximum}.')
    if not minimum <= value <= maximum:
        raise ValueError(f'Введите целое число от {minimum} до {maximum}.')
    return value


def consume(reader, text):
    data = reader.ui_state
    step = data.get('step')
    if step == 'search':
        return search(reader, text)
    if step in ('new_title', 'new_author'):
        maximum = 250 if step == 'new_title' else 200
        if not text or len(text) > maximum or '|' in text:
            raise ValueError(f'Введите текст от 1 до {maximum} символов без знака |.')
        if step == 'new_title':
            state(reader, 'new_author', title=text)
        else:
            state(reader, 'new_pages', title=data['title'], author=text)
        return prompt(reader)
    if step == 'new_pages':
        pages = integer(text, 100000)
        state(reader, 'new_source', title=data['title'], author=data['author'], pages=pages)
        return prompt(reader)
    if step == 'new_source':
        if text:
            online.valid_link(text)
        return finish_personal(reader, text)
    if step == 'import_pages':
        pages = integer(text, 100000)
        book = save_import(reader, data['item'], pages)
        clear(reader)
        return book_card(reader, book.pk, '✅ Книга добавлена в вашу библиотеку!')
    if step == 'page':
        entry = Entry.objects.select_related('book').get(reader=reader, book_id=data['book_id'])
        page = integer(text, entry.book.pages, entry.page + 1)
        state(reader, 'minutes', book_id=entry.book_id, page=page)
        return prompt(reader)
    if step == 'minutes':
        minutes = integer(text, 1440)
        entry = record_progress(reader, data['book_id'], data['page'], minutes)
        clear(reader)
        return book_card(reader, entry.book_id, '✅ Прогресс сохранён!' + (' Книга прочитана! 🎉' if entry.status == 'finished' else ''))
    if step == 'goal':
        target = integer(text, 10000)
        execute_command(reader, f'/goal {target}')
        clear(reader)
        return answer(reader, f'🎯 Ваша цель на год: {target} книг. Успехов в чтении!', ((('📊 Мой прогресс', 'ui:stats'), HOME),))
    if step in ('review', 'note', 'quote'):
        if not text or len(text) > 4000:
            raise ValueError('Введите текст от 1 до 4000 символов.')
        execute_command(reader, f'/{step} {data["book_id"]} {text}')
        book_id = data['book_id']
        clear(reader)
        return book_card(reader, book_id, '✅ Сохранено!')
    return home(reader)
