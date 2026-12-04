import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {test} from 'node:test';
const source=await fs.readFile(new URL('../static/diary/book-actions.js',import.meta.url),'utf8');
const {openSource,requestDownload}=await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'));

test('external source uses Telegram browser without replacing the reader',()=>{
 const events=[];let externalWindows=0;
 openSource('https://archive.org/details/book',{launch:{sendEvent:(name,data)=>{events.push([name,data]);return true;}},openWindow:()=>externalWindows++});
 assert.equal(events[0][0],'web_app_open_link');
 assert.equal(events[0][1].url,'https://archive.org/details/book');
 assert.equal(externalWindows,0);
 assert.throws(()=>openSource('javascript:alert(1)'),/ссылк/i);
});

test('iPhone download uses native dialog with signed file URL and file name',()=>{
 let params;
 const result=requestDownload({url:'https://reader.example/app/download/?ticket=short',file_name:'book.epub'},
  {telegram:{downloadFile:value=>{params=value;},isVersionAtLeast:()=>true}});
 assert.equal(result,'native');
 assert.equal(params.file_name,'book.epub');
 assert.equal(params.url,'https://reader.example/app/download/?ticket=short');
});

test('native download works without external SDK, old clients open a file externally',()=>{
 const events=[];
 const info={url:'https://reader.example/app/download/?ticket=short',file_name:'book.txt'};
 const result=requestDownload(info,{launch:{version:'9.0',sendEvent:(name,data)=>{events.push([name,data]);return true;}}});
 assert.equal(result,'native');
 assert.equal(events[0][0],'web_app_request_file_download');
 let opened;
 assert.equal(requestDownload(info,{openWindow:url=>{opened=url;}}),'browser');
 assert.equal(opened,info.url);
});
