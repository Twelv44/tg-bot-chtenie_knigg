"""Firefox DOM checks of real Django-rendered screens, without a listening socket.

Backend operations/CSRF/permissions are covered by diary.test_admin_panel.
Run: venv/bin/python tests/admin_panel_browser.py
"""
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
os.environ['DJANGO_DEBUG'] = '1'

CHECKS = r'''
(async () => {
  const assert=(value,message)=>{if(!value)throw new Error(message);};
  const until=async(fn,label)=>{for(let i=0;i<100;i++){if(fn())return;await new Promise(r=>setTimeout(r,30));}throw new Error(label);};
  assert(document.documentElement.scrollWidth<=innerWidth+1,'Page overflows viewport');
  assert(document.querySelector('h1').textContent===fixture.title,'Screen title');
  assert(document.querySelector('nav [aria-current=page]'),'Active navigation');
  if(fixture.kind==='overview'){
    assert(document.querySelectorAll('.stats article').length===4,'Four overview counters');
    assert(document.querySelectorAll('.components article').length===3,'Three component states');
    assert(document.querySelectorAll('.chart .column').length===14,'Fourteen-day chart');
  }
  if(fixture.kind==='users'){
    assert(document.querySelector('tbody').textContent.includes('Анна'),'User search result');
    assert(!document.querySelector('tbody').textContent.includes('Борис'),'Search excludes other user');
  }
  if(fixture.kind==='user'){
    assert(document.querySelector('main').textContent.includes('Книга для проверки'),'Reader book');
    const form=document.querySelector('.moderation');
    assert(form.method==='post'&&form.querySelector('[name=csrfmiddlewaretoken]'),'Moderation has CSRF');
    assert(form.querySelector('[name=reason]').required,'Moderation reason required');
    assert(document.querySelectorAll('.record').length===3,'Books, notes and goals');
  }
  if(fixture.kind==='edit'){
    assert(document.querySelector('.errorlist').textContent.includes('100'),'Invalid page feedback');
    assert(document.querySelector('[name=reason]').value==='Проверка','Submitted reason preserved');
  }
  if(fixture.kind==='delete'){
    assert(document.querySelector('.warning').textContent.includes('Подтвердить удаление'),'Deletion warning');
    assert(document.querySelector('[name=confirm]').required,'Deletion confirmation required');
  }
  const root=document.querySelector('[data-live]');
  if(root){
    const details=document.querySelector('.event details');
    if(details)details.open=true;
    const id=details?.closest('[data-event-id]').dataset.eventId;
    await until(()=>document.querySelector('.live-status').textContent.includes('Обновлено'),'Live update');
    assert(window.__intervals.includes(5000),'Five-second polling interval');
    if(id)assert(document.querySelector(`[data-event-id="${id}"] details`).open,'Expanded event remains open');
    if(fixture.kind==='events'){
      assert(document.querySelector('#live-events').textContent.includes('Новое событие браузера'),'New events displayed');
      const url=new URL(window.__lastUrl);
      assert(url.searchParams.get('q')==='501'&&url.searchParams.get('source')==='bot','Polling preserves filters');
      assert(document.querySelector('[name=q]').value==='501','Search input preserved');
      assert(!document.querySelector('#live-events').textContent.includes('Борис'),'Polling result filtered');
    }
    const button=document.querySelector('[data-pause]');button.click();
    assert(button.getAttribute('aria-pressed')==='true','Polling paused');
    assert(document.querySelector('.live-status').textContent.includes('приостановлено'),'Pause status');
    window.__fail=true;button.click();
    await until(()=>document.querySelector('.live-status').classList.contains('failed'),'Connection failure visible');
    assert(document.querySelectorAll('.event').length>0,'Events retained during failure');
    window.__fail=false;
    await until(()=>!document.querySelector('.live-status').classList.contains('failed'),'Connection recovery');
  }
  parent.postMessage({kind:fixture.kind,passed:true},'*');
})().catch(error=>parent.postMessage({kind:fixture.kind,passed:false,error:error.stack},'*'));
'''


def main():
    if not shutil.which('firefox'):
        raise SystemExit('Firefox is required')
    with tempfile.TemporaryDirectory(prefix='admin-panel-browser-') as temporary:
        directory = Path(temporary)
        from django.conf import settings
        settings.DATABASES['default']['NAME'] = str(directory / 'test.sqlite3')
        settings.ALLOWED_HOSTS = ['testserver', 'localhost', '127.0.0.1']
        import django
        django.setup()
        from django.core.management import call_command
        from django.contrib.auth import get_user_model
        from django.test import Client
        from diary.models import Reader, Book, Entry, Quote, Goal
        from diary.audit import log_event, heartbeat
        call_command('migrate', verbosity=0)
        user = get_user_model().objects.create_superuser('browser-admin', 'browser@example.test', 'test-password')
        client = Client()
        client.force_login(user)
        reader = Reader.objects.create(telegram_id=501, name='Анна')
        other = Reader.objects.create(telegram_id=502, name='Борис')
        book = Book.objects.create(title='Книга для проверки', author='Автор', pages=100)
        entry = Entry.objects.create(reader=reader, book=book)
        Quote.objects.create(reader=reader, book=book, title='Тестовая цитата', text='Текст')
        Goal.objects.create(reader=reader, year=2026, books=12)
        log_event('input', reader=reader, source='bot', detail='/start')
        log_event('input', reader=other, source='bot', detail='/start')
        log_event('error', source='system', result='error', detail='RuntimeError: проверка')
        heartbeat('bot', 'ok', 'Telegram API отвечает')
        pages = {
            'overview': client.get('/'),
            'events': client.get('/events/?q=501&source=bot'),
            'users': client.get('/users/?q=501'),
            'user': client.get(f'/users/{reader.pk}/'),
            'edit': client.post(f'/users/{reader.pk}/entry/{entry.pk}/edit/', {
                'status': 'reading', 'page': 101, 'reason': 'Проверка'}),
            'delete': client.get(f'/users/{reader.pk}/entry/{entry.pk}/delete/'),
            'system': client.get('/system/'),
        }
        log_event('input', reader=reader, source='bot', detail='Новое событие браузера')
        css = (ROOT / 'static/diary/panel.css').read_text()
        panel_js = (ROOT / 'static/diary/panel.js').read_text()
        frames = []
        for kind, response in pages.items():
            assert response.status_code == 200, (kind, response.status_code)
            content = response.content.decode()
            title = re.search(r'<h1>(.*?)</h1>', content).group(1)
            mode = kind if kind in ('events', 'system') else 'overview'
            query = '&q=501&source=bot' if kind == 'events' else ''
            payload = client.get('/panel/api/overview/?mode='+mode+query).json()
            fixture = {'kind': kind, 'title': title, 'poll': payload}
            bootstrap = 'const fixture='+json.dumps(fixture, ensure_ascii=False).replace('<', '\\u003c')+';'
            bootstrap += "window.__intervals=[];const realInterval=window.setInterval;window.setInterval=(fn,ms)=>{window.__intervals.push(ms);return realInterval(fn,ms===5000?120:ms);};"
            bootstrap += "window.fetch=async(url)=>{window.__lastUrl=String(url);return {ok:!window.__fail,json:async()=>fixture.poll};};"
            content = re.sub(r'<link rel="stylesheet"[^>]+>', lambda m: '<style>'+css+'</style>', content)
            content = re.sub(r'<script defer src="[^"]+"></script>', '', content)
            # file:// origins cannot construct root-relative URLs; inject an HTTP base only for URL resolution.
            content = content.replace('<head>', '<head><base href="http://panel.test/">')
            content = content.replace('</body>', '<script>'+bootstrap+'</script><script>'+panel_js.replace("window.location.origin", "'http://panel.test'").replace('window.location.search', json.dumps('?q=501&source=bot' if kind == 'events' else ''))+'</script><script>'+CHECKS+'</script></body>')
            frames.append('<iframe title="'+kind+'" srcdoc="'+html.escape(content, quote=True)+'"></iframe>')
            if kind == 'overview':
                preview = re.sub(r'<script\b[^>]*>.*?</script>', '', content, flags=re.S)
                Path('/tmp/admin-panel-preview.html').write_text(preview)
        wrapper = '<!doctype html><html><head><meta charset="utf-8"><style>body{margin:0}iframe{display:block;border:0;width:100%;height:1000px}</style><script>const results=[];addEventListener("message",event=>{results.push(event.data);if(results.length===7)dump("ADMIN_BROWSER_RESULT:"+JSON.stringify(results)+"\\n");});</script></head><body>'+''.join(frames)+'</body></html>'
        path = directory / 'fixtures.html'
        path.write_text(wrapper)
        for width in (1440, 390):
            profile = directory / f'profile-{width}'
            profile.mkdir()
            (profile / 'user.js').write_text('user_pref("browser.dom.window.dump.enabled",true);\nuser_pref("browser.shell.checkDefaultBrowser",false);\nuser_pref("browser.startup.homepage_override.mstone","ignore");\n')
            logpath = directory / f'firefox-{width}.log'
            with logpath.open('w') as log:
                process = subprocess.Popen(['firefox', '--headless', '--no-remote', '--profile', str(profile),
                    '--window-size', f'{width},960', path.as_uri()], env={**os.environ, 'MOZ_HEADLESS': '1',
                    'MOZ_ENABLE_WAYLAND': '0', 'GDK_BACKEND': 'x11', 'MOZ_CRASHREPORTER_DISABLE': '1',
                    'LIBGL_ALWAYS_SOFTWARE': '1'}, stdout=log, stderr=log)
                try:
                    deadline = time.monotonic() + 25
                    while time.monotonic() < deadline:
                        text = logpath.read_text()
                        match = re.search(r'ADMIN_BROWSER_RESULT:(\[.*\])', text)
                        if match:
                            results = json.loads(match.group(1))
                            print(json.dumps({'width': width, 'results': results}, ensure_ascii=False))
                            assert all(row['passed'] for row in results), results
                            break
                        if process.poll() is not None:
                            raise RuntimeError('Firefox exited: '+text[-2000:])
                        time.sleep(.1)
                    else:
                        raise RuntimeError('Firefox test timed out: '+logpath.read_text()[-2000:])
                finally:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()


if __name__ == '__main__':
    main()
