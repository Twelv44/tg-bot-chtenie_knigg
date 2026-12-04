import fs from 'node:fs/promises';
import vm from 'node:vm';
import assert from 'node:assert/strict';
import { test } from 'node:test';
const source = await fs.readFile(new URL('../static/diary/boot.js', import.meta.url), 'utf8');

test('native launch data reaches app without loading Telegram SDK', () => {
  const data='auth_date=1700000000&user=%7B%22id%22%3A101%7D&hash=signed';
  const sent=[];
  const node={hidden:false,textContent:'Loading'};
  const context={URLSearchParams,JSON,window:{location:{hash:'#tgWebAppData='+encodeURIComponent(data)},TelegramWebviewProxy:{postEvent:(...args)=>sent.push(args)}},document:{getElementById:()=>node},setTimeout:()=>1,clearTimeout(){}};
  context.window.window=context.window;
  vm.runInNewContext(source,context);
  assert.equal(context.window.BookAppLaunch.initData,data);
  assert.ok(sent.some(([event])=>event==='web_app_ready'));
  context.window.BookAppLaunch.done();
  assert.equal(node.hidden,true);
});

test('startup watchdog displays a visible message when application module fails', () => {
  let watchdog;
  const node={hidden:false,textContent:'Loading'};
  const context={URLSearchParams,JSON,window:{location:{hash:''}},document:{getElementById:()=>node},setTimeout:fn=>{watchdog=fn;return 1;},clearTimeout(){}};
  vm.runInNewContext(source,context);
  watchdog();
  assert.match(node.textContent,/загруз/i);
  assert.equal(node.hidden,false);
});
