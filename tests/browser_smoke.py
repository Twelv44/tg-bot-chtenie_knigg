import os,re,json,time,pathlib,subprocess,tempfile,sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
# Runs real DOM/UI code against in-memory HTTP fixtures; no server/network required.
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django
django.setup()
from django.template.loader import render_to_string
root=pathlib.Path.cwd()
html=render_to_string('diary/miniapp.html')
css=(root/'static/diary/miniapp.css').read_text()
html=re.sub(r'<link rel="stylesheet"[^>]+>',lambda m:'<style>'+css+'</style>',html)
reader=(root/'static/diary/reader.js').read_text().replace('export async function','async function').replace('export function','function').replace('await import(CDN + `pdfjs-dist@${PDF_VERSION}/build/pdf.mjs`)', 'window.__pdfLib')
app=(root/'static/diary/miniapp.js').read_text()
app=app.replace("import { openReader, loadScript } from './reader.js';", 'const {openReader,loadScript}=window.ReaderBundle;')
app=app.replace("import { openSource, requestDownload } from './book-actions.js';", 'const {openSource,requestDownload}=window.BookActions;')
actions=(root/'static/diary/book-actions.js').read_text().replace('export function','function')
boot=(root/'static/diary/boot.js').read_text()
fixtures=r'''
window.location.hash='tgWebAppData='+encodeURIComponent('auth_date=1700000000&hash=browser-fixture')+'&tgWebAppVersion=9.0';
window.__nativeEvents=[];window.TelegramWebviewProxy={postEvent:function(name,data){window.__nativeEvents.push([name,JSON.parse(data)]);}};
window.__books=[
{id:1,tags:['Классика','Детям'],title:'Маленький принц',author:'Антуан де Сент-Экзюпери',pages:100,page:12,genre:'Повесть',description:'История о дружбе и о том, что по-настоящему важно.',has_file:true,in_library:true,status:'Читаю',status_code:'reading',score:4.8,last_read_at:'2026-10-22T18:00:00Z'},
{id:2,tags:['Философия'],online_url:'https://archive.org/details/example',title:'Письма к Луцилию',author:'Сенека',pages:200,page:0,genre:'Философия',description:'Письма о жизни.',has_file:false,in_library:false,status:'В каталоге',status_code:'',score:4.9,last_read_at:''},
{id:3,title:'Алиса в Стране чудес',author:'Льюис Кэрролл',pages:150,page:0,genre:'Фэнтези',has_file:false,in_library:false,status:'В каталоге',status_code:'',score:4.7,last_read_at:''},
{id:4,title:'Гордость и предубеждение',author:'Джейн Остин',pages:350,page:0,genre:'Роман',has_file:false,in_library:false,status:'В каталоге',status_code:'',score:4.8,last_read_at:''}
];
window.__books[0].cover_url='data:image/svg+xml,'+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="300"><rect width="200" height="300" fill="purple"/><text x="20" y="50" fill="white">Book cover</text></svg>');
window.__notes=[];window.__goal=12;window.__contentAttempts=0;window.__positions=[];
window.fetch=async function(url,options={}){
 if(options.headers['X-Telegram-Init-Data']!=='auth_date=1700000000&hash=browser-fixture')throw Error('Native auth data missing');
 const path=url.replace('/app/api/','');
 if(path.startsWith('books/?')&&window.__delayBooks)await new Promise(resolve=>{window.__releaseBooks=resolve;});
 const body=options.body?JSON.parse(options.body):{};let value;
 if(path.startsWith('books/?'))value={books:window.__books};
 else if(path==='books/1/')value=window.__books[0];
 else if(path==='books/2/')value=window.__books[1];
 else if(path==='books/1/status/'){window.__books[0].status_code=body.status;window.__books[0].status=body.status==='paused'?'Отложено':'Читаю';value=window.__books[0];}
 else if(path==='books/1/forecast/')value={forecast:window.__books[0].status_code==='finished'?'Книга прочитана!':'Осталось ~44 минут. Примерная дата завершения: 01.11.2026.'};
 else if(path==='books/1/rating/'){window.__books[0].rating=body.rating;window.__books[0].score=body.rating;window.__books[0].rating_count=body.rating===null?0:1;value=window.__books[0];}
 else if(path==='books/1/download/')value={url:'https://reader.example/app/download/?ticket=fixture',file_name:'book.txt'};
 else if(path==='books/1/content/'&&window.__contentAttempts++===0)return new Response(JSON.stringify({error:'Book temporarily unavailable'}),{status:503,headers:{'Content-Type':'application/json'}});
 else if(path==='books/1/content/')value={format:'txt',paragraphs:[{text:'Глава первая',heading:true},{text:'Самого главного глазами не увидишь.',heading:false},{text:'Это текст книги для проверки чтения. '.repeat(90),heading:false}]};
 else if(path==='books/1/position/'){if(!options.method)return new Response(JSON.stringify({error:'Position temporarily unavailable'}),{status:503,headers:{'Content-Type':'application/json'}});window.__positions.push(body.locator);window.__books[0].reading_progress=body.locator.progress*100;value={locator:{}};}
 else if(path==='books/1/progress/'){window.__books[0].page=body.page;value=window.__books[0];}
 else if(path==='notes/'&&options.method==='POST'){value={...body,id:1,book_title:'Маленький принц',created_at:'2026-10-22T18:00:00Z'};window.__notes.push(value);}
 else if(path==='notes/')value={notes:window.__notes};
 else if(path==='profile/'){if(options.method==='POST')window.__goal=body.goal;value={name:'Читатель',year:2026,goal:window.__goal,books:1,finished:0,finished_year:0,reading:1,pages:window.__books[0].page,minutes:20,quotes:window.__notes.length};}
 else throw Error('Unhandled route '+path);
 return new Response(JSON.stringify(value),{status:200,headers:{'Content-Type':'application/json'}});
};
'''
test=r'''
(async function(){
 const pause=()=>new Promise(r=>setTimeout(r,30));
 async function until(fn,label){for(let i=0;i<160;i++){if(fn())return;await pause();}throw Error('Timed out: '+label);}
 function assert(value,label){if(!value)throw Error(label);}
 function clickText(root,text){const node=[...root.querySelectorAll('button')].find(b=>b.textContent===text);assert(node,'Missing button: '+text);node.click();}
 await until(()=>document.querySelectorAll('#catalog-list .cover-card').length===2,'catalog');
 await until(()=>document.querySelector('#catalog-list .book-cover.has-cover img'),'Catalog cover loaded');
 const cover=document.querySelector('#catalog-list .book-cover.has-cover');
 cover.querySelector('img').dispatchEvent(new Event('error'));
 assert(!cover.querySelector('img')&&!cover.classList.contains('has-cover'),'Unavailable cover falls back to designed cover');
 assert(getComputedStyle(cover.querySelector('.cover-title')).opacity!=='0','Fallback title visible');
 const tag=root=>[...document.querySelectorAll(root+' [data-tag]')].find(node=>node.dataset.tag==='Классика');
 assert(tag('#catalog-panel'),'Book tag filter restored');tag('#catalog-panel').click();
 await until(()=>document.querySelectorAll('#catalog-list .cover-card').length===1,'Tags filter books');
 document.querySelector('#catalog-panel [data-access=download]').click();
 assert(tag('#catalog-panel').getAttribute('aria-pressed')==='true'&&document.querySelectorAll('#catalog-list .cover-card').length===1,'Tags combine with download filter');
 document.querySelector('#catalog-panel [data-access=online]').click();
 assert(document.querySelector('#catalog-list').textContent.includes('Сенека'),'Unavailable tag resets for online filter');
 document.querySelector('#catalog-panel [data-access=all]').click();
 assert(!document.querySelector('#catalog-list').textContent.includes('Алиса'),'Books without files or reading links hidden');
 document.querySelector('#catalog-panel [data-access=online]').click();
 assert(document.querySelectorAll('#catalog-list .cover-card').length===1&&document.querySelector('#catalog-list').textContent.includes('Сенека'),'Online-only filter');
 document.querySelector('#catalog-panel [data-access=download]').click();
 assert(document.querySelectorAll('#catalog-list .cover-card').length===1&&document.querySelector('#catalog-list').textContent.includes('Маленький принц'),'Download filter');
 document.querySelector('#catalog-panel [data-access=all]').click();
 assert(document.querySelectorAll('#navigation button').length===4,'Four navigation tabs');
 assert(document.querySelector('#featured').textContent.includes('Продолжить'),'Continue reading hero');
 assert(document.querySelector('#startup').hidden,'Startup dismissed without SDK');
 dump('DOM_SNAPSHOT:'+btoa(unescape(encodeURIComponent(document.documentElement.outerHTML)))+'\n');
 if(location.search.includes('preview')){dump('BROWSER_TEST_RESULT:'+JSON.stringify({passed:true,checks:['catalog preview without external SDK'],viewport:[innerWidth,innerHeight],navigation:JSON.stringify(document.querySelector('#navigation').getBoundingClientRect())})+'\n');return;}
 document.querySelector('#catalog-list .cover-button').click();
 await until(()=>document.querySelector('#book-dialog').open,'file book dialog');
 await until(()=>document.querySelector('#book-detail .detail-cover img')?.naturalWidth>0,'Book detail cover loaded');
 clickText(document.querySelector('#book-dialog'),'Прогноз чтения');
 await until(()=>document.querySelector('.book-forecast')?.textContent.includes('Осталось ~44 минут'),'Reading forecast shown in book card');
 const status=document.querySelector('.book-status');status.value='paused';status.dispatchEvent(new Event('change'));
 await until(()=>window.__books[0].status_code==='paused'&&document.querySelector('#book-dialog').open,'status saved');
 clickText(document.querySelector('#book-dialog'),'Скачать на устройство');
 await until(()=>window.__nativeEvents.some(([name])=>name==='web_app_request_file_download'),'native file download');
 document.querySelector('[data-close="book-dialog"]').click();
 document.querySelectorAll('#catalog-list .cover-button')[1].click();
 await until(()=>document.querySelector('#book-dialog').open,'metadata-only dialog');
 assert(![...document.querySelectorAll('#book-dialog button')].some(node=>node.textContent==='Скачать на устройство'),'No download for metadata-only book');
 assert(document.querySelector('#book-dialog').textContent.includes('Файл книги не добавлен'),'Missing file explained');
 clickText(document.querySelector('#book-dialog'),'Источник: archive.org ↗');
 await until(()=>window.__nativeEvents.some(([name])=>name==='web_app_open_link'),'source opens native external browser');
 assert(location.protocol==='file:','Source does not replace the app');
 document.querySelector('[data-close="book-dialog"]').click();
 document.querySelector('[data-panel="search"]').click();await until(()=>!document.querySelector('#search-panel').hidden,'search panel');
 const search=document.querySelector('#book-search');search.value='Сенека';search.dispatchEvent(new Event('input'));
 assert(document.querySelectorAll('#search-list .cover-card').length===1,'Search filters books');
 document.querySelector('[data-panel="catalog"]').click();await until(()=>!document.querySelector('#catalog-panel').hidden,'catalog panel');
 // A slow list response must not move a user who already scrolled.
 const originalBooks=[...window.__books];
 window.__books.push(...Array.from({length:24},(_,i)=>({...originalBooks[0],id:100+i,title:'Дополнительная книга '+i})));
 document.querySelector('[data-panel="library"]').click();
 await until(()=>document.querySelectorAll('#book-list .cover-card').length===25,'long library');
 window.__delayBooks=true;
 document.querySelector('[data-panel="library"]').click();
 await until(()=>window.__releaseBooks,'delayed library request');
 window.scrollTo({top:500,behavior:'instant'});
 assert(scrollY>=450,'Library can be scrolled while loading');
 window.__releaseBooks();window.__delayBooks=false;
 await new Promise(resolve=>setTimeout(resolve,600));
 assert(scrollY>=450,'Late library response must preserve user scroll');
 window.__books=originalBooks;
 document.querySelector('[data-panel="catalog"]').click();
 await until(()=>document.querySelectorAll('#catalog-list .cover-card').length===2,'restore catalogue');
 clickText(document.querySelector('#featured'),'Продолжить');
 await until(()=>document.querySelector('.reader-error'),'book loading error');
 clickText(document.querySelector('.reader-error'),'Повторить загрузку');
 await until(()=>document.querySelector('.text-reader p'),'reader');
 const paragraph=document.querySelector('.text-reader p');const range=document.createRange();range.setStart(paragraph.firstChild,0);range.setEnd(paragraph.firstChild,18);getSelection().removeAllRanges();getSelection().addRange(range);document.dispatchEvent(new Event('selectionchange'));
 assert(!document.querySelector('#save-selection').hidden,'Quote selection action appears');
 document.querySelector('#reader-note').click();assert(document.querySelector('#note-dialog').open,'Quote editor opens from reader note button');
 assert(document.querySelector('#note-text').value==='Самого главного гл','Selected text is carried into the quote editor');
 document.querySelector('#close-note').click();
 document.querySelector('#save-selection').click();assert(document.querySelector('#note-dialog').open,'Quote editor opens from selection action');
 assert(document.querySelector('#note-text').value==='Самого главного гл','Selection survives opening and closing the editor');
 document.querySelector('#note-comment').value='Мысль о важном';document.querySelector('#note-tags').value='дружба, идеи';document.querySelector('#note-form').requestSubmit(document.querySelector('#note-form button[type=submit]'));
 await until(()=>window.__notes.length===1&&!document.querySelector('#note-dialog').open,'quote saved');
 assert(window.__notes[0].text==='Самого главного гл','Selected quote text saved');
 assert(window.__notes[0].book_id===1,'Quote belongs to the open book');
 assert(window.__notes[0].locator.type==='text'&&window.__notes[0].locator.paragraph===1&&window.__notes[0].locator.offset===0&&window.__notes[0].locator.endParagraph===1&&window.__notes[0].locator.endOffset===18,'Quote range preserved');
 assert(window.__notes[0].tags.length===2,'Quote tags preserved');
 const surface=document.querySelector('.text-reader');
 surface.scrollTop=(surface.scrollHeight-surface.clientHeight)/2;surface.dispatchEvent(new Event('scroll'));
 document.querySelector('#reader-progress').click();
 await until(()=>window.__positions.length>0&&window.__positions.at(-1).progress>0.2,'text position saved');
 assert(!document.querySelector('#progress-dialog').open,'Text reader does not ask for a page number');
 document.querySelector('#reader-back').click();await until(()=>!document.querySelector('#library-panel').hidden,'library for manual page progress');
 await until(()=>document.querySelector('#book-list progress')?.value>20,'Saved reader position fills the library bar');
 assert(document.querySelector('#book-list progress').value<90,'Halfway through book is not marked finished');
 assert(document.querySelector('#book-list .cover-status span:last-child').textContent!=='0%','Library percentage is visible');
 document.querySelector('#book-list .cover-button').click();await until(()=>document.querySelector('#book-dialog').open,'book for manual page progress');
 clickText(document.querySelector('#book-dialog'),'Записать прогресс');document.querySelector('#progress-page').value=25;document.querySelector('#progress-minutes').value=20;document.querySelector('#progress-form').requestSubmit();
 await until(()=>window.__books[0].page===25&&!document.querySelector('#progress-dialog').open,'progress saved');
 await until(()=>document.querySelector('#featured progress').value>=25,'Manual and reader progress update cards');
 document.querySelector('#book-list .cover-button').click();await until(()=>document.querySelector('#book-dialog').open,'second manual progress');clickText(document.querySelector('#book-dialog'),'Записать прогресс');document.querySelector('#progress-page').value=30;document.querySelector('#progress-minutes').value=5;document.querySelector('#progress-form').requestSubmit(document.querySelector('#progress-form button[type=submit]'));
 await until(()=>window.__books[0].page===30&&!document.querySelector('#progress-dialog').open,'second progress saved with button');
 document.querySelector('#reader-back').click();await until(()=>!document.querySelector('#library-panel').hidden,'library');
 document.querySelector('#library-notes').click();await until(()=>document.querySelector('#notes-list .note-card'),'notebook');
 assert(document.querySelector('#notes-list blockquote').textContent==='Самого главного гл','Selected quote visible in notebook');
 assert(document.querySelector('#notes-list').textContent.includes('Мысль о важном'),'Comment visible in structured notebook');
 document.querySelector('[data-panel="profile"]').click();await until(()=>document.querySelector('#profile-name').textContent==='Читатель','profile');
 document.querySelector('#goal-input').value=24;document.querySelector('#goal-form').requestSubmit(document.querySelector('#goal-form button'));
 await until(()=>window.__goal===24,'goal');
 document.querySelector('[data-panel="catalog"]').click();await until(()=>!document.querySelector('#catalog-panel').hidden,'return catalog');
 document.querySelector('#catalog-list .cover-button').click();await until(()=>document.querySelector('#book-dialog').open,'rating card');
 assert(document.querySelector('[data-rating="4"]').disabled,'Rating requires finished book');
 const finished=document.querySelector('.book-status');finished.value='finished';finished.dispatchEvent(new Event('change'));
 await until(()=>document.querySelector('[data-rating="4"]')&&!document.querySelector('[data-rating="4"]').disabled,'rating enabled after finish');
 clickText(document.querySelector('#book-dialog'),'Прогноз чтения');await until(()=>document.querySelector('.book-forecast')?.textContent.includes('Книга прочитана!'),'Finished book forecast');
 document.querySelector('[data-rating="4"]').click();
 await until(()=>window.__books[0].rating===4&&document.querySelector('.rating-summary').textContent.includes('Оценок: 1'),'rating saved');
 assert(document.querySelector('[data-rating="4"]').getAttribute('aria-pressed')==='true','Personal rating selected');
 document.querySelector('[data-rating="2"]').click();await until(()=>window.__books[0].rating===2&&document.querySelector('[data-rating="2"]').getAttribute('aria-pressed')==='true','rating changed');
 clickText(document.querySelector('#book-dialog'),'Удалить мою оценку');await until(()=>window.__books[0].rating===null&&document.querySelector('.rating-summary').textContent==='Пока нет оценок','rating removed');
 // Exercise real PDF scrolling with only the external PDF renderer stubbed.
 document.querySelector('[data-close="book-dialog"]').click();
 let pdfRenders=0;
 const pdfPage={getViewport:({scale})=>({width:200*scale,height:2000*scale}),render:()=>{pdfRenders++;return {promise:Promise.resolve(),cancel(){}};},getTextContent:async()=>({items:[{str:'PDF text'}]})};
 window.__pdfLib={GlobalWorkerOptions:{},getDocument:()=>({promise:Promise.resolve({numPages:2,getPage:async()=>pdfPage}),destroy:async()=>{}}),TextLayer:class{async render(){}cancel(){}}};
 const pdfRoot=document.createElement('div');pdfRoot.style.cssText='height:200px;width:200px;overflow:auto';document.body.append(pdfRoot);
 const pendingPdf=window.ReaderBundle.openReader({format:'pdf',data:new ArrayBuffer(0)},{root:pdfRoot,toc:document.createElement('select'),position:{},onPosition:async()=>{},onLocation(){},onError(error){throw error;}});
 const pdfStyle=document.querySelector('link[href$="pdf_viewer.css"]');assert(pdfStyle,'PDF stylesheet requested');pdfStyle.dispatchEvent(new Event('load'));
 const pdf=await pendingPdf;
 pdfRoot.scrollTop=300;assert(pdfRoot.scrollTop===300,'PDF scroll established');
 window.dispatchEvent(new Event('resize'));await new Promise(resolve=>setTimeout(resolve,400));
 assert(pdfRoot.scrollTop===300&&pdfRenders===1,'Viewport height changes must not reset PDF scroll');
 pdfRoot.style.width='240px';window.dispatchEvent(new Event('resize'));
 await until(()=>pdfRenders===2,'PDF rerenders at a new width');await pause();
 assert(pdfRoot.scrollTop>250,'PDF keeps reading position after width change');
 await pdf.destroy();
 dump('BROWSER_TEST_RESULT:'+JSON.stringify({passed:true,checks:['personal rating create/change/remove and average display','restored book tags combined with access filters','availability filters and hidden unavailable books','progress keyboard submission and immediate card refresh','status change','native device download','metadata-only/source separation','catalog','search','native auth without external SDK','reader retry after failed content request','reader opens despite unavailable saved position','selection','quote/comment/tags/locator','progress','notebook','profile','goal']})+'\n');
})().catch(function(error){document.body.insertAdjacentHTML('afterbegin','<p style="background:red;color:white">TEST FAILURE</p>');dump('BROWSER_TEST_RESULT:'+JSON.stringify({passed:false,error:error.message+'\n'+error.stack})+'\n');});
'''
html=re.sub(r'<script src="[^"]*boot\.js" defer></script>',lambda m:'<script>'+fixtures+'</script><script>'+boot+'</script>',html)
html=re.sub(r'<script type="module" src="[^"]*miniapp\.js"></script>',lambda m:'<script>window.ReaderBundle=(function(){'+reader+';return {openReader,loadScript};})();window.BookActions=(function(){'+actions+';return {openSource,requestDownload};})();</script><script>{'+app+'}</script><script>'+test+'</script>',html)
path=pathlib.Path('/tmp/reader-browser-fixture.html');path.write_text(html)
with tempfile.TemporaryDirectory(prefix='reader-firefox-') as directory:
 profile=pathlib.Path(directory)
 (profile/'user.js').write_text('user_pref("browser.dom.window.dump.enabled",true);\nuser_pref("ui.prefersReducedMotion",1);\nuser_pref("browser.shell.checkDefaultBrowser",false);\nuser_pref("browser.startup.homepage_override.mstone","ignore");\n')
 logpath=pathlib.Path('/tmp/reader-file-browser.log')
 preview=bool(os.environ.get('PREVIEW'))
 screenshot_path=pathlib.Path('/tmp/reader-new-preview.png')
 if preview:screenshot_path.unlink(missing_ok=True)
 env={**os.environ,'MOZ_ENABLE_WAYLAND':'0','GDK_BACKEND':'x11','MOZ_WEBRENDER':'0','LIBGL_ALWAYS_SOFTWARE':'1','MOZ_HEADLESS':'1','MOZ_CRASHREPORTER_DISABLE':'1'}
 with logpath.open('w') as log:
  process=subprocess.Popen(['firefox','--headless','--no-remote','--profile',str(profile),'--window-size','390,844'] + [path.as_uri()+ ('?preview' if os.environ.get('PREVIEW') else '')],env=env,stdout=log,stderr=log)
  try:
   for i in range(250):
    content=logpath.read_text()
    if 'BROWSER_TEST_RESULT:' in content:
     line=next(x for x in content.splitlines() if x.startswith('BROWSER_TEST_RESULT:'))
     result=json.loads(line.split(':',1)[1]);print(json.dumps(result,ensure_ascii=False));
     if not result['passed']:raise SystemExit(1)
     snapshot=next((x for x in content.splitlines() if x.startswith('DOM_SNAPSHOT:')),None)
     if snapshot:
      import base64
      snapshot_html=base64.b64decode(snapshot.split(':',1)[1]).decode()
      snapshot_html=re.sub(r'<script\b[^>]*>.*?</script>','',snapshot_html,flags=re.S|re.I)
      pathlib.Path('/tmp/reader-static-preview.html').write_text('<!doctype html>'+snapshot_html)
     time.sleep(.2);break
    if process.poll() is not None:raise RuntimeError('Firefox exited before browser test; see '+str(logpath))
    time.sleep(.1)
   else:raise RuntimeError('No browser test result; see '+str(logpath))
  finally:
   process.terminate()
   try:process.wait(timeout=2)
   except subprocess.TimeoutExpired:process.kill();process.wait()

if os.environ.get('PREVIEW'):
 with tempfile.TemporaryDirectory(prefix='reader-preview-') as directory:
  profile=pathlib.Path(directory)
  (profile/'user.js').write_text('user_pref("ui.prefersReducedMotion",1);\n')
  with open('/tmp/reader-preview-firefox.log','w') as log:
   process=subprocess.Popen(['firefox','--headless','--no-remote','--profile',directory,'--window-size','390,844','--screenshot','/tmp/reader-new-preview.png','file:///tmp/reader-static-preview.html'],env=env,stdout=log,stderr=log)
   try:
    for i in range(100):
     if pathlib.Path('/tmp/reader-new-preview.png').exists():time.sleep(.5);break
     if process.poll() is not None:break
     time.sleep(.1)
    if not pathlib.Path('/tmp/reader-new-preview.png').exists():raise RuntimeError('Screenshot not created')
    print('Browser preview: /tmp/reader-new-preview.png')
   finally:
    process.terminate()
    try:process.wait(timeout=2)
    except subprocess.TimeoutExpired:process.kill();process.wait()
