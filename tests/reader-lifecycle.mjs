// No browser dependency: test ownership/cancellation against the real public adapter.
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import { test } from 'node:test';
const source = await fs.readFile(new URL('../static/diary/reader.js', import.meta.url), 'utf8');
const { openReader } = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));

test('obsolete adapter never removes content belonging to a new reader', async () => {
  let active = false;
  let destructiveWrites = 0;
  const root = { replaceChildren() { destructiveWrites++; }, remove() {} };
  await assert.rejects(openReader({ format: 'unknown' }, {
    root, isActive: () => active, onPosition: async () => {}, onError() {},
  }));
  assert.equal(destructiveWrites, 0);
});

function textFixture() {
  const listeners = new Map();
  const makeNode = () => ({
    className: 'reader-surface', dataset: {}, style: {}, textContent: '', children: [],
    scrollTop: 0, clientHeight: 400,
    replaceChildren(...nodes) { this.children = nodes; },
    getBoundingClientRect() { return { top: 0, bottom: 100, height: 100 }; },
    addEventListener(name, fn) { listeners.set(name, fn); },
    removeEventListener(name) { listeners.delete(name); },
    remove() { this.removed = true; },
  });
  globalThis.NodeFilter = { SHOW_TEXT: 4 };
  globalThis.Option = class { constructor(label, value) { this.label = label; this.value = value; } };
  globalThis.document = {
    createElement: makeNode,
    addEventListener() {}, removeEventListener() {},
    createTreeWalker(node) {
      let seen = false;
      return { nextNode() { if (seen) return null; seen = true; return { length: node.textContent.length }; } };
    },
    createRange() { return { setStart() {}, collapse() {}, getBoundingClientRect() { return { top: 0, height: 12 }; } }; },
  };
  const root = makeNode();
  const toc = { options: [], replaceChildren(...nodes) { this.options = nodes; }, add(node) { this.options.push(node); } };
  return { root, toc };
}

test('text reader preserves its scroll container class', async () => {
  const fixture = textFixture();
  const reader = await openReader({ format: 'txt', paragraphs: [{ text: 'A paragraph', heading: false }] }, {
    ...fixture, position: {}, onPosition: async () => {}, onLocation() {}, onError() {},
  });
  try { assert.ok(fixture.root.className.split(' ').includes('reader-surface')); }
  finally { await reader.destroy(); }
});

test('leaving before debounce flushes the last established position after invalidation', async () => {
  const fixture = textFixture();
  let active = true;
  const saved = [];
  const reader = await openReader({ format: 'txt', paragraphs: [{ text: 'A paragraph', heading: false }] }, {
    ...fixture, position: {}, isActive: () => active,
    onPosition: async locator => saved.push(locator), onLocation() {}, onError() {},
  });
  active = false;
  await reader.destroy();
  assert.equal(saved.length, 1);
  assert.equal(saved[0].type, 'text');
  assert.equal(saved[0].paragraph, 0);
  assert.ok(fixture.root.removed);
});

test('text position includes a book-wide fraction for the library progress bar', async () => {
  const fixture = textFixture();
  const saved = [];
  const reader = await openReader({ format: 'txt', paragraphs: [{ text: 'abcdefghij'.repeat(10), heading: false }] }, {
    ...fixture, position: {}, onPosition: async locator => saved.push(locator), onLocation() {}, onError() {},
  });
  await reader.destroy();
  // The viewport top is eight characters into a hundred-character paragraph.
  assert.equal(saved[0].progress, 0.08);
});
