import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import { test } from 'node:test';
const source = await fs.readFile(new URL('../static/diary/reader.js', import.meta.url), 'utf8');
const module = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));

test('unresponsive external SDK times out and can be retried', async () => {
  const assets = [];
  globalThis.document = {
    createElement() { return { remove() { this.removed = true; } }; },
    head: { append(node) { assets.push(node); } },
  };
  assert.equal(typeof module.loadScript, 'function');
  await assert.rejects(module.loadScript('https://telegram.org/js/telegram-web-app.js', 5), /загруз/i);
  assert.ok(assets[0].removed);
  const retry = module.loadScript('https://telegram.org/js/telegram-web-app.js', 100);
  assert.equal(assets.length, 2);
  assets[1].onload();
  await retry;
});

test('PDF styles are loaded only when explicitly requested', async () => {
  const assets = [];
  globalThis.document = {
    createElement(tag) { return { tag, remove() {} }; },
    head: { append(node) { assets.push(node); } },
  };
  assert.equal(typeof module.loadStyles, 'function');
  const loading = module.loadStyles('https://cdn.example.test/pdf.css', 100);
  assert.equal(assets[0].tag, 'link');
  assert.equal(assets[0].rel, 'stylesheet');
  assets[0].onload();
  await loading;
});
