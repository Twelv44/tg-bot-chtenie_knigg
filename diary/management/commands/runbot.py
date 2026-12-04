"""aiogram transport with per-reader ordering and button-based navigation."""
import asyncio
import os
from weakref import WeakValueDictionary
from asgiref.sync import sync_to_async
from django.core.management.base import BaseCommand, CommandError
from diary.audit import heartbeat, system_event
from diary.bot_commands import process_message, process_attachment, record_delivery


class Command(BaseCommand):
    help = 'Запустить Telegram-бота на aiogram 3'

    def handle(self, *args, **options):
        token = os.environ.get('TELEGRAM_BOT_TOKEN')
        if not token:
            raise CommandError('Задайте TELEGRAM_BOT_TOKEN в .env')
        try:
            asyncio.run(run_polling(token))
        except ImportError as error:
            raise CommandError('Установите зависимости: pip install -r requirements.txt') from error


def reply_markup(reply):
    from aiogram.types import ReplyKeyboardRemove
    # Remove previously installed chat keyboards; the app owns book navigation.
    return ReplyKeyboardRemove()


def library_launch_markup():
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
    from diary.miniapp_links import miniapp_url
    url = miniapp_url()
    if not url:
        return None
    # ReplyKeyboard Web Apps have no user initData. Inline Web Apps do.
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text='📖 Открыть библиотеку', web_app=WebAppInfo(url=url))]])


async def configure_library_menu(bot):
    from aiogram.types import MenuButtonWebApp, WebAppInfo
    from diary.miniapp_links import miniapp_url
    if url := miniapp_url():
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
            text='📖 Библиотека', web_app=WebAppInfo(url=url)))


async def run_polling(token):
    from aiogram import Bot, Dispatcher, F
    from aiogram.types import FSInputFile, Message, CallbackQuery
    bot = Bot(token=token)
    dispatcher = Dispatcher()
    reader_locks = WeakValueDictionary()

    def reader_lock(user_id):
        lock = reader_locks.get(user_id)
        if lock is None:
            lock = asyncio.Lock()
            reader_locks[user_id] = lock
        return lock

    async def send_text(chat_id, text, markup=None):
        # 2000 code points fit the Telegram limit even with emoji.
        chunks = [text[pos:pos + 2000] for pos in range(0, len(text), 2000)] or ['Выберите действие в меню.']
        for index, chunk in enumerate(chunks):
            await bot.send_message(chat_id, chunk, reply_markup=markup if index == len(chunks) - 1 else None)

    async def deliver(chat_id, operation):
        reader_id = None
        try:
            reply = await operation()
            reader_id = reply.reader_id
            if reply.telegram_file_id:
                await bot.send_document(chat_id, reply.telegram_file_id)
            if reply.document_path:
                await bot.send_document(chat_id, FSInputFile(reply.document_path, filename=reply.document_name))
            await send_text(chat_id, reply.text, reply_markup(reply))
            await sync_to_async(record_delivery, thread_sensitive=True)(reader_id, reply.text)
            if launch := library_launch_markup():
                text = '📖 Читалка, ваши книги и цитатник — откройте библиотеку здесь:'
                await send_text(chat_id, text, launch)
                await sync_to_async(record_delivery, thread_sensitive=True)(reader_id, text)
        except Exception as error:
            # Network exception messages may contain credentials.
            await sync_to_async(record_delivery, thread_sensitive=True)(reader_id, type(error).__name__, error=True)
            try:
                await send_text(chat_id, 'Не удалось выполнить действие. Попробуйте ещё раз или вернитесь в главное меню.')
            except Exception:
                pass

    @dispatcher.callback_query(F.data.startswith('ui:'))
    async def clicked(callback: CallbackQuery):
        await callback.answer()
        if not isinstance(callback.message, Message) or callback.message.chat.type != 'private':
            return
        async with reader_lock(callback.from_user.id):
            await deliver(callback.message.chat.id, lambda: sync_to_async(process_message, thread_sensitive=False)(
                callback.from_user.id, callback.from_user.first_name, callback.data))

    @dispatcher.message()
    async def receive(message: Message):
        if message.from_user is None:
            return
        if message.chat.type != 'private':
            await send_text(message.chat.id, 'Дневник доступен в личном чате с ботом.')
            return
        async with reader_lock(message.from_user.id):
            if message.document:
                operation = lambda: sync_to_async(process_attachment, thread_sensitive=False)(
                    message.from_user.id, message.from_user.first_name, message.caption or '',
                    message.document.file_id, message.document.file_name or '')
            else:
                operation = lambda: sync_to_async(process_message, thread_sensitive=False)(
                    message.from_user.id, message.from_user.first_name, message.text or '')
            await deliver(message.chat.id, operation)

    async def monitor():
        while True:
            try:
                await bot.get_me()
                await sync_to_async(heartbeat, thread_sensitive=True)('bot', 'ok', 'Telegram API отвечает; процесс polling запущен')
                if not os.environ.get('MINI_APP_TUNNEL_MANAGED'):
                    await sync_to_async(heartbeat, thread_sensitive=True)('tunnel', 'unused', 'Не используется')
            except Exception as error:
                await sync_to_async(heartbeat, thread_sensitive=True)('bot', 'error', 'Telegram API недоступен')
                await sync_to_async(system_event, thread_sensitive=True)('bot_error', type(error).__name__, component='bot')
            await asyncio.sleep(30)

    if not os.environ.get('MINI_APP_TUNNEL_MANAGED'):
        await sync_to_async(heartbeat, thread_sensitive=True)('tunnel', 'unused', 'Не используется')
    await sync_to_async(system_event, thread_sensitive=True)('startup', 'Запуск polling', component='bot', result='ok')
    try:
        await configure_library_menu(bot)
    except Exception as error:
        await sync_to_async(system_event, thread_sensitive=True)(
            'bot_error', 'Не удалось обновить кнопку библиотеки: ' + type(error).__name__, component='bot')
    monitor_task = asyncio.create_task(monitor())
    try:
        await dispatcher.start_polling(bot, handle_as_tasks=True, close_bot_session=False)
    finally:
        monitor_task.cancel()
        try:
            await monitor_task
        except asyncio.CancelledError:
            pass
        await sync_to_async(heartbeat, thread_sensitive=True)('bot', 'stopped', 'Бот остановлен')
        await sync_to_async(system_event, thread_sensitive=True)('shutdown', 'Бот остановлен', component='bot', result='ok')
        await bot.session.close()
