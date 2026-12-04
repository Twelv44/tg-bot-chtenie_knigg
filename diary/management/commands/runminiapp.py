"""Temporary personal Telegram Mini App without a domain or hosting account (SSH or Cloudflare)."""
import os
from collections import deque
import json
from pathlib import Path
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
from urllib.request import urlopen
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from diary.models import Reader
from diary.audit import heartbeat, system_event, redact


def tunnel_environment(url, reader_id):
    parts = urlsplit(url)
    if (parts.scheme != 'https' or not parts.hostname or not re.fullmatch(r'[a-z0-9-]+\.(?:trycloudflare\.com|lhr\.life|localhost\.run)', parts.hostname)
            or parts.hostname in ('admin.localhost.run', 'www.localhost.run')
            or parts.username or parts.password or parts.netloc != parts.hostname or parts.path not in ('', '/') or parts.query or parts.fragment):
        raise ValueError('Некорректный адрес временного туннеля.')
    if type(reader_id) is not int or reader_id <= 0:
        raise ValueError('Нужен числовой Telegram ID читателя.')
    env = os.environ.copy()
    env.update(MINI_APP_TUNNEL_MANAGED='1', DJANGO_DEBUG='0', MINI_APP_DEV_READER_ID='', MINI_APP_ALLOWED_TELEGRAM_ID=str(reader_id),
               DJANGO_ALLOWED_HOSTS=f'{parts.hostname},127.0.0.1,localhost',
               TELEGRAM_MINI_APP_URL=f'https://{parts.hostname}/app/', PYTHONUNBUFFERED='1')
    return env


def tunnel_command(provider, port, executable):
    if provider == 'cloudflare':
        return [executable, 'tunnel', '--no-autoupdate', '--protocol', 'http2', '--url', f'http://127.0.0.1:{port}']
    directory = settings.BASE_DIR / '.tools'
    directory.mkdir(exist_ok=True)
    return [executable, '-T', '-o', 'BatchMode=yes', '-o', 'ExitOnForwardFailure=yes',
            '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=30', '-o', 'ServerAliveCountMax=3',
            '-o', 'IdentityAgent=none', '-o', 'IdentitiesOnly=yes', '-o', 'IdentityFile=/dev/null',
            '-o', 'StrictHostKeyChecking=accept-new', '-o', f'UserKnownHostsFile={directory / "tunnel_known_hosts"}',
            '-R', f'80:127.0.0.1:{port}', 'nokey@localhost.run']


def probe_public_app(url):
    """A printed tunnel URL is not proof that Cloudflare can reach Django."""
    with urlopen(url + '/app/health/', timeout=5) as response:
        data = json.loads(response.read(4096))
    if data != {'service': 'reading-diary-miniapp', 'status': 'ok'}:
        raise ValueError('Получен ответ другого сервиса или страница ошибки Cloudflare.')


def tunnel_lines(process, messages, report=None, recent=None):
    try:
        for line in process.stdout:
            if recent is not None:
                recent.append(redact(line.strip())[:1200])
            try:
                messages.put_nowait(line)
            except queue.Full:
                pass
            if report and re.search(r'\b(?:ERR|WRN)\b|Connection (?:closed|refused)|Could not resolve|Permission denied|remote port forwarding failed', line, re.I):
                report('[Туннель] ' + line.strip()[:1200])
            if report and 'Registered tunnel connection' in line:
                report('[Туннель] Соединение туннеля установлено.')
    finally:
        process.stdout.close()


def stop_processes(processes):
    for process in reversed(processes):
        if process.poll() is None:
            process.terminate()
    for process in reversed(processes):
        try:
            process.wait(timeout=5)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            process.kill()
            process.wait()


class Command(BaseCommand):
    help = 'Запустить личное Mini App внутри Telegram через временный HTTPS-туннель'

    def add_arguments(self, parser):
        parser.add_argument('--provider', choices=['cloudflare', 'localhost-run'], default='cloudflare')
        parser.add_argument('--port', type=int, default=8000)
        parser.add_argument('--reader-id', type=int, help='Ваш Telegram ID; по умолчанию MINI_APP_DEV_READER_ID из .env')
        parser.add_argument('--cloudflared', default='', help='Путь к cloudflared')

    def handle(self, *args, **options):
        port = options['port']
        if not 1 <= port <= 65535:
            raise CommandError('Порт должен быть от 1 до 65535.')
        if not settings.TELEGRAM_BOT_TOKEN:
            raise CommandError('Задайте TELEGRAM_BOT_TOKEN в .env.')
        try:
            reader_id = options['reader_id'] or int(settings.MINI_APP_DEV_READER_ID or 0)
        except (TypeError, ValueError):
            raise CommandError('В MINI_APP_DEV_READER_ID нужен числовой Telegram ID, а не имя.') from None
        if not reader_id or not Reader.objects.filter(telegram_id=reader_id, is_blocked=False).exists():
            raise CommandError('Укажите ID существующего читателя через --reader-id. Сначала отправьте боту /start.')
        provider = options['provider']
        executable = (options['cloudflared'] or shutil.which('cloudflared')) if provider == 'cloudflare' else shutil.which('ssh')
        if not executable or not Path(executable).is_file() or not os.access(executable, os.X_OK):
            raise CommandError('cloudflared не установлен. Запустите bash start-miniapp.sh из папки проекта.')
        with socket.socket() as probe:
            try:
                probe.bind(('127.0.0.1', port))
            except OSError:
                raise CommandError(f'Порт {port} занят. Остановите старый runserver или укажите --port 8001.') from None
        call_command('migrate', interactive=False, verbosity=0)
        call_command('import_gutenberg', starter=True, verbosity=0, stdout=self.stdout)
        self.stdout.write('Получаю временный HTTPS-адрес…')
        processes = []
        try:
            tunnel = subprocess.Popen(tunnel_command(provider, port, executable),
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')
            processes.append(tunnel)
            messages = queue.Queue(maxsize=200)
            recent = deque(maxlen=20)
            def report_tunnel(line):
                from django.db import close_old_connections
                from diary.audit import redact
                close_old_connections()
                try:
                    self.stderr.write(redact(line))
                    system_event('error', line, component='tunnel')
                finally:
                    close_old_connections()
            reader_thread = threading.Thread(target=tunnel_lines, args=(tunnel, messages, report_tunnel, recent), daemon=True)
            reader_thread.start()
            alternative = 'cloudflare' if provider == 'localhost-run' else 'localhost-run'
            deadline, url = time.monotonic() + 60, None
            while time.monotonic() < deadline:
                exit_code = tunnel.poll()
                if exit_code is not None:
                    # An exited process can still have unread output in its pipe.
                    reader_thread.join(timeout=1)
                    diagnostic = '\n'.join(list(recent)) or 'Процесс не вывел подробностей.'
                    raise CommandError(f'Туннель {provider} завершился (код {exit_code}).\n'
                                       f'{diagnostic}\n'
                                       f'Альтернативный запуск: bash start-miniapp.sh --provider {alternative}')
                try:
                    line = messages.get(timeout=.25)
                except queue.Empty:
                    continue
                matches = re.findall(r'https://[a-z0-9-]+\.(?:trycloudflare\.com|lhr\.life|localhost\.run)\b', line)
                for candidate in matches:
                    try:
                        tunnel_environment(candidate, reader_id)
                        url = candidate
                        break
                    except ValueError:
                        continue
                if url:
                    break
            if not url:
                diagnostic = '\n'.join(list(recent)) or 'Процесс не вывел подробностей.'
                raise CommandError(f'Сервис туннеля не выдал адрес за 60 секунд.\n{diagnostic}\n'
                                   f'Альтернативный запуск: bash start-miniapp.sh --provider {alternative}')
            env = tunnel_environment(url, reader_id)
            manage = str(settings.BASE_DIR / 'manage.py')
            server = subprocess.Popen([sys.executable, manage, 'runserver', '--noreload', '--insecure', f'127.0.0.1:{port}'],
                                      cwd=settings.BASE_DIR, env=env)
            processes.append(server)
            deadline = time.monotonic() + 15
            while True:
                if server.poll() is not None:
                    raise CommandError('Не удалось запустить сайт. Ошибка показана выше.')
                try:
                    with urlopen(f'http://127.0.0.1:{port}/app/', timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    raise CommandError('Сайт не запустился за 15 секунд.')
                time.sleep(.2)
            self.stdout.write(f'Временный адрес: {url}/app/')
            self.stdout.write('Проверяю, что публичный HTTPS-адрес действительно доходит до Django…')
            deadline = time.monotonic() + 45
            last_error = ''
            while True:
                if tunnel.poll() is not None or server.poll() is not None:
                    raise CommandError('Туннель или сайт остановился во время проверки доступности.')
                try:
                    probe_public_app(url)
                    break
                except (OSError, ValueError) as error:
                    last_error = type(error).__name__
                    if getattr(error, 'code', None):
                        last_error += f' HTTP {error.code}'
                if time.monotonic() >= deadline:
                    raise CommandError(f'Публичный HTTPS-адрес недоступен ({last_error}). '
                                       'Бот не запущен: сначала проверьте подключение к сервису туннеля. '
                                       'Причина соединения показана в строках [Туннель].')
                time.sleep(1)
            self.stdout.write(self.style.SUCCESS('Публичный адрес проверен: Django отвечает через туннель.'))
            bot = subprocess.Popen([sys.executable, manage, 'runbot'], cwd=settings.BASE_DIR, env=env)
            processes.append(bot)
            self.stdout.write(self.style.SUCCESS('Mini App запущено. Откройте чат с ботом и нажмите «📖 Библиотека» рядом с полем ввода.'))
            self.stdout.write('Вход — только с выбранного Telegram-аккаунта. Ctrl+C остановит сайт, бот и туннель.')
            self.stdout.write('Если Telegram сообщает Conflict, остановите ранее запущенный экземпляр runbot.')
            last_probe = 0
            while True:
                if time.monotonic() - last_probe >= 30:
                    try:
                        probe_public_app(url)
                        heartbeat('tunnel', 'ok', 'Публичный адрес отвечает')
                    except (OSError, ValueError) as error:
                        heartbeat('tunnel', 'error', 'Публичный адрес недоступен')
                        system_event('error', type(error).__name__, component='tunnel')
                    last_probe = time.monotonic()
                for process, label in zip(processes, ('туннель', 'сайт', 'бот')):
                    if process.poll() is not None:
                        raise CommandError(f'Завершился {label}. Перезапустите bash start-miniapp.sh.')
                time.sleep(.5)
        except KeyboardInterrupt:
            self.stdout.write('\nОстанавливаю Mini App…')
        except CommandError as error:
            system_event('error', str(error), component='launcher')
            raise
        finally:
            stop_processes(processes)
            heartbeat('tunnel', 'stopped', 'Туннель остановлен')
            heartbeat('bot', 'stopped', 'Бот остановлен')
