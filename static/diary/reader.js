/* Format adapters share selection, stable locators and private content fetches. */
const CDN = 'https://cdn.jsdelivr.net/npm/';
const PDF_VERSION = '4.10.38';
const loadedAssets = new Map();
function loadAsset(url, stylesheet, timeout) {
  if (loadedAssets.has(url)) return loadedAssets.get(url);
  const pending = new Promise((resolve, reject) => {
    const asset = document.createElement(stylesheet ? 'link' : 'script');
    if (stylesheet) { asset.rel = 'stylesheet'; asset.href = url; }
    else { asset.src = url; asset.async = true; }
    let settled = false;
    const finish = error => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      asset.onload = asset.onerror = null;
      if (error) { loadedAssets.delete(url); asset.remove(); reject(error); }
      else resolve();
    };
    const failure = () => finish(new Error('Не удалось загрузить внешний компонент. Проверьте подключение к интернету и повторите открытие.'));
    const timer = setTimeout(failure, timeout);
    asset.onload = () => finish();
    asset.onerror = failure;
    document.head.append(asset);
  });
  loadedAssets.set(url, pending);
  return pending;
}
export function loadScript(url, timeout = 10000) { return loadAsset(url, false, timeout); }
export function loadStyles(url, timeout = 10000) { return loadAsset(url, true, timeout); }
const clamp = (value, max) => Math.max(0, Math.min(max, Number.isFinite(Number(value)) ? Math.floor(Number(value)) : 0));
function textPoint(parent, offset) {
  const walker = document.createTreeWalker(parent, NodeFilter.SHOW_TEXT);
  let node, last;
  while ((node = walker.nextNode())) {
    last = node;
    if (offset <= node.length) return [node, offset];
    offset -= node.length;
  }
  return last ? [last, last.length] : [parent, 0];
}
function textOffset(parent, node, offset) {
  const range = document.createRange();
  range.selectNodeContents(parent);
  range.setEnd(node, offset);
  return range.toString().length;
}
function selectText(parent, start, end) {
  const range = document.createRange();
  range.setStart(...textPoint(parent, start));
  range.setEnd(...textPoint(parent, end));
  const selection = window.getSelection();
  selection.removeAllRanges();
  selection.addRange(range);
  return range;
}
function createContext(options) {
  const { root, onPosition, onError } = options;
  let timer, dirty = false, closed = false, chain = Promise.resolve(), current = {};
  const cleanup = [];
  return {
    ...options,
    get current() { return current; },
    get closed() { return closed || Boolean(options.isActive && !options.isActive()); },
    listen(target, event, handler) { target.addEventListener(event, handler); cleanup.push(() => target.removeEventListener(event, handler)); },
    save(locator) {
      if (closed || (options.isActive && !options.isActive())) return;
      current = locator;
      dirty = true;
      clearTimeout(timer);
      timer = setTimeout(() => this.flush(), 650);
    },
    flush() {
      clearTimeout(timer);
      if (!dirty) return chain;
      const locator = current;
      dirty = false;
      chain = chain.then(() => onPosition(locator)).catch(error => {
        if (!closed) { dirty = true; onError(error); }
      });
      return chain;
    },
    async destroy() {
      await this.flush();
      closed = true;
      clearTimeout(timer);
      cleanup.forEach(fn => fn());
      root.remove();
    },
  };
}
function captureSelection(context, locator) {
  const selection = window.getSelection();
  if (!selection?.rangeCount || selection.isCollapsed) return;
  const range = selection.getRangeAt(0);
  if (!context.root.contains(range.startContainer) || !context.root.contains(range.endContainer)) return;
  const text = selection.toString().trim();
  if (text && text.length <= 20000) context.onSelection({ text, locator: locator(range) });
  else if (text.length > 20000) context.onError(new Error('Выделите фрагмент до 20 000 символов.'));
}
async function textReader(payload, context) {
  const { root, toc } = context;
  root.className = 'reader-surface text-reader';
  let textLength = 0;
  const textStarts = payload.paragraphs.map(paragraph => { const start = textLength; textLength += paragraph.text.length; return start; });
  const nodes = payload.paragraphs.map((paragraph, index) => {
    const node = document.createElement(paragraph.heading ? 'h3' : 'p');
    node.textContent = paragraph.text;
    node.dataset.paragraph = index;
    return node;
  });
  root.replaceChildren(...nodes);
  toc.replaceChildren(new Option('Оглавление', ''));
  payload.paragraphs.forEach((paragraph, index) => { if (paragraph.heading) toc.add(new Option(paragraph.text.slice(0, 100), index)); });
  toc.disabled = toc.options.length === 1;
  const paragraphOf = node => (node.nodeType === 1 ? node : node.parentElement)?.closest('[data-paragraph]');
  function position() {
    const top = root.getBoundingClientRect().top + 8;
    let low = 0, high = nodes.length - 1;
    while (low < high) { const mid = (low + high) >> 1; if (nodes[mid].getBoundingClientRect().bottom < top) low = mid + 1; else high = mid; }
    const node = nodes[low];
    const box = node.getBoundingClientRect();
    // Fraction inside one paragraph is converted to character offset, not stored as scroll pixels.
    const offset = clamp((top - box.top) / Math.max(1, box.height) * node.textContent.length, node.textContent.length);
    const atEnd = root.scrollTop > 0 && root.scrollTop + root.clientHeight >= root.scrollHeight - 2;
    const progress = atEnd ? 1 : (textStarts[low] + offset) / Math.max(1, textLength);
    return { type: 'text', paragraph: low, offset, progress };
  }
  function report() {
    const locator = position();
    context.save(locator);
    context.onLocation(`Абзац ${locator.paragraph + 1} из ${nodes.length}`);
  }
  async function go(locator) {
    if (locator === '') return;
    if (typeof locator !== 'object') locator = { paragraph: Number(locator), offset: 0 };
    const node = nodes[clamp(locator.paragraph, nodes.length - 1)];
    const point = textPoint(node, clamp(locator.offset, node.textContent.length));
    const range = document.createRange();
    range.setStart(...point);
    range.collapse(true);
    const box = range.getBoundingClientRect();
    const y = box.height ? box.top : node.getBoundingClientRect().top;
    root.scrollTop += y - root.getBoundingClientRect().top - 20;
    if (Number.isInteger(locator.endParagraph)) {
      const end = nodes[clamp(locator.endParagraph, nodes.length - 1)];
      range.setEnd(...textPoint(end, clamp(locator.endOffset, end.textContent.length)));
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
    }
    report();
  }
  function selection() {
    captureSelection(context, range => {
      const start = paragraphOf(range.startContainer), end = paragraphOf(range.endContainer);
      if (!start || !end) return {};
      return { type: 'text', paragraph: Number(start.dataset.paragraph), offset: textOffset(start, range.startContainer, range.startOffset), endParagraph: Number(end.dataset.paragraph), endOffset: textOffset(end, range.endContainer, range.endOffset) };
    });
  }
  context.listen(root, 'scroll', report);
  context.listen(document, 'selectionchange', selection);
  await go(context.position?.type === 'text' ? context.position : { paragraph: 0 });
  return {
    position, go,
    async prev() { root.scrollTop -= root.clientHeight * .85; },
    async next() { root.scrollTop += root.clientHeight * .85; },
    font(size) { const old = position(); root.style.fontSize = size + 'px'; void go(old); },
    theme() {}, flush: () => context.flush(), destroy: () => context.destroy(),
  };
}
function stripActiveEpub(document) {
  for (const node of document.querySelectorAll('script,iframe,object,embed,form,input,button,textarea,select,meta[http-equiv],base')) node.remove();
  for (const node of document.querySelectorAll('*')) {
    for (const attr of [...node.attributes]) {
      if (/^on/i.test(attr.name) || ['srcdoc', 'action', 'formaction'].includes(attr.name)) node.removeAttribute(attr.name);
      if (['href', 'src', 'xlink:href'].includes(attr.name) && /^(?:javascript|vbscript):/i.test(attr.value.trim())) node.removeAttribute(attr.name);
    }
  }
  const meta = document.createElement('meta');
  meta.setAttribute('http-equiv', 'Content-Security-Policy');
  meta.setAttribute('content', "default-src 'none'; img-src blob: data:; style-src 'unsafe-inline' blob:; font-src blob: data:; script-src 'none'; form-action 'none'; base-uri 'none'");
  document.querySelector('head')?.prepend(meta);
}
async function epubReader(payload, context) {
  await loadScript(CDN + 'jszip@3.10.1/dist/jszip.min.js');
  await loadScript(CDN + 'epubjs@0.3.93/dist/epub.min.js');
  const { root, toc } = context;
  root.className = 'reader-surface epub-reader';
  root.replaceChildren();
  toc.disabled = false;
  const book = window.ePub(payload.data, { replacements: 'blobUrl' });
  // Content hook runs on detached documents before serialization into a sandboxed iframe.
  book.spine.hooks.content.register(stripActiveEpub);
  const viewer = document.createElement('div');
  root.append(viewer);
  const rendition = book.renderTo(viewer, { width: '100%', height: '100%', spread: 'none', flow: 'paginated', allowScriptedContent: false, allowPopups: false });
  let current = context.position?.type === 'epub' ? context.position : { type: 'epub' };
  function theme(mode) {
    rendition.themes.default({ body: { color: mode === 'dark' ? '#eee9f2' : '#2d283a', background: mode === 'dark' ? '#1c1923' : '#f7f5f0' }, '::selection': { background: '#b69cd388' } });
  }
  theme(context.theme);
  rendition.themes.fontSize(context.font + 'px');
  rendition.on('relocated', location => {
    const chapters = Math.max(1, book.spine.length || book.spine.spineItems?.length || 1);
    const chapterFraction = (location.start.displayed.page - 1) / Math.max(1, location.start.displayed.total);
    const progress = location.atEnd ? 1 : Math.max(0, Math.min(1, (location.start.index + chapterFraction) / chapters));
    current = { type: 'epub', cfi: location.start.cfi, progress };
    context.save(current);
    context.onLocation(`Глава ${location.start.index + 1} · ${location.start.displayed.page} / ${location.start.displayed.total}`);
  });
  rendition.on('selected', async (cfi, contents) => {
    const text = contents.window.getSelection()?.toString().trim();
    if (text && text.length <= 20000) context.onSelection({ text, locator: { type: 'epub', cfi } });
    else if (text?.length > 20000) context.onError(new Error('Выделите фрагмент до 20 000 символов.'));
  });
  rendition.on('displayError', error => context.onError(new Error('Не удалось открыть главу EPUB. ' + (error?.message || ''))));
  // Restrict links from book content to internal navigation.
  rendition.hooks.content.register(contents => {
    contents.document.addEventListener('click', event => {
      const link = event.target.closest?.('a');
      if (link && /^(?:[a-z]+:|\/\/)/i.test(link.getAttribute('href') || '')) { event.preventDefault(); event.stopImmediatePropagation(); }
    }, true);
  });
  try {
    await rendition.display(current.cfi || undefined);
    const navigation = await book.loaded.navigation;
    toc.replaceChildren(new Option('Оглавление', ''));
    function add(items, depth = 0) { items.forEach(item => { toc.add(new Option('— '.repeat(depth) + item.label.trim(), item.href)); if (item.subitems?.length) add(item.subitems, depth + 1); }); }
    add(navigation.toc);
    toc.disabled = toc.options.length === 1;
    if (context.position?.cfi?.includes(',')) rendition.annotations.highlight(context.position.cfi);
  } catch {
    rendition.destroy(); book.destroy();
    throw new Error('Не удалось прочитать EPUB. Возможно, файл повреждён или защищён.');
  }
  return {
    position: () => current,
    async go(target) { if (!target) return; if (typeof target !== 'string' || /^(?:[a-z]+:|\/\/)/i.test(target)) return; await rendition.display(target); },
    async prev() { await rendition.prev(); }, async next() { await rendition.next(); },
    font(size) { rendition.themes.fontSize(size + 'px'); }, theme,
    flush: () => context.flush(),
    async destroy() { await context.destroy(); rendition.destroy(); book.destroy(); },
  };
}
async function pdfReader(payload, context) {
  const { root, toc } = context;
  await loadStyles(CDN + `pdfjs-dist@${PDF_VERSION}/web/pdf_viewer.css`);
  let lib;
  try { lib = await import(CDN + `pdfjs-dist@${PDF_VERSION}/build/pdf.mjs`); }
  catch { throw new Error('Не удалось загрузить PDF-читалку. Проверьте доступ к CDN.'); }
  lib.GlobalWorkerOptions.workerSrc = CDN + `pdfjs-dist@${PDF_VERSION}/build/pdf.worker.mjs`;
  const task = lib.getDocument({ data: new Uint8Array(payload.data), isEvalSupported: false, enableXfa: false,
    cMapUrl: CDN + `pdfjs-dist@${PDF_VERSION}/cmaps/`, cMapPacked: true,
    standardFontDataUrl: CDN + `pdfjs-dist@${PDF_VERSION}/standard_fonts/` });
  task.onPassword = () => { task.destroy(); context.onError(new Error('PDF защищён паролем. Используйте незашифрованную копию.')); };
  let pdf;
  try { pdf = await task.promise; }
  catch { throw new Error('Не удалось открыть PDF. Файл повреждён или защищён паролем.'); }
  root.className = 'reader-surface pdf-reader';
  toc.replaceChildren();
  for (let i = 1; i <= pdf.numPages; i++) toc.add(new Option(`Страница ${i}`, i));
  toc.disabled = false;
  let currentPage = 1, zoom = 1, renderTask, textLayer, generation = 0;
  async function render(pageNumber, locator = null, preserveScroll = false) {
    const scrollFraction = preserveScroll ? root.scrollTop / Math.max(1, root.scrollHeight - root.clientHeight) : 0;
    const thisRender = ++generation;
    renderTask?.cancel();
    textLayer?.cancel();
    currentPage = Math.max(1, Math.min(pdf.numPages, Number(pageNumber) || 1));
    const page = await pdf.getPage(currentPage);
    if (thisRender !== generation || context.closed) return;
    const base = page.getViewport({ scale: 1 });
    const scale = Math.min(3, Math.max(.2, (root.clientWidth - 8) / base.width * zoom));
    const viewport = page.getViewport({ scale });
    const wrapper = document.createElement('div');
    wrapper.className = 'pdf-page';
    wrapper.style.width = viewport.width + 'px'; wrapper.style.height = viewport.height + 'px';
    wrapper.style.setProperty('--scale-factor', scale);
    const canvas = document.createElement('canvas');
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = Math.floor(viewport.width * ratio); canvas.height = Math.floor(viewport.height * ratio);
    canvas.style.width = viewport.width + 'px'; canvas.style.height = viewport.height + 'px';
    const layer = document.createElement('div'); layer.className = 'textLayer';
    wrapper.append(canvas, layer); root.replaceChildren(wrapper);
    renderTask = page.render({ canvasContext: canvas.getContext('2d'), viewport, transform: ratio === 1 ? null : [ratio, 0, 0, ratio, 0, 0] });
    try {
      await renderTask.promise;
      if (thisRender !== generation || context.closed) return;
      const text = await page.getTextContent();
      if (thisRender !== generation || context.closed) return;
      textLayer = new lib.TextLayer({ textContentSource: text, container: layer, viewport });
      await textLayer.render();
      if (thisRender !== generation || context.closed) return;
      if (!text.items.some(item => item.str?.trim())) {
        const info = document.createElement('p'); info.className = 'pdf-message';
        info.textContent = 'На этой странице нет текстового слоя. Можно читать и добавить заметку кнопкой ✎.'; root.append(info);
      }
      if (locator && Number.isInteger(locator.start) && Number.isInteger(locator.end)) selectText(layer, locator.start, locator.end);
      root.scrollTop = scrollFraction * Math.max(0, root.scrollHeight - root.clientHeight);
      toc.value = String(currentPage);
      context.onTocValue?.(String(currentPage));
      context.onLocation(`Страница ${currentPage} из ${pdf.numPages}`);
      context.save({ type: 'pdf', page: currentPage, progress: currentPage / pdf.numPages });
    } catch (error) { if (error.name !== 'RenderingCancelledException' && error.name !== 'AbortException') throw error; }
  }
  context.listen(document, 'selectionchange', () => captureSelection(context, range => {
    const layer = root.querySelector('.textLayer');
    if (!layer?.contains(range.startContainer) || !layer.contains(range.endContainer)) return {};
    return { type: 'pdf', page: currentPage, start: textOffset(layer, range.startContainer, range.startOffset), end: textOffset(layer, range.endContainer, range.endOffset) };
  }));
  let resizeTimer, lastWidth = root.clientWidth;
  context.listen(window, 'resize', () => {
    // Telegram and mobile browsers change viewport height while scrolling.
    // PDF scale depends on width; height-only changes need no rerender.
    const width = root.clientWidth;
    if (width === lastWidth) return;
    lastWidth = width;
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => render(currentPage, null, true).catch(context.onError), 250);
  });
  await render(context.position?.type === 'pdf' ? context.position.page : 1, context.position);
  lastWidth = root.clientWidth;
  return {
    position: () => ({ type: 'pdf', page: currentPage }),
    async go(target) { if (target) await render(Number(target)); },
    async prev() { await render(Math.max(1, currentPage - 1)); }, async next() { await render(Math.min(pdf.numPages, currentPage + 1)); },
    font(size) { zoom = size / 19; render(currentPage).catch(context.onError); }, theme() {},
    flush: () => context.flush(),
    async destroy() { clearTimeout(resizeTimer); generation++; renderTask?.cancel(); textLayer?.cancel(); await context.destroy(); await task.destroy(); },
  };
}
export async function openReader(payload, options) {
  const context = createContext(options);
  try {
    if (['txt', 'fb2'].includes(payload.format)) return await textReader(payload, context);
    if (payload.format === 'epub') return await epubReader(payload, context);
    if (payload.format === 'pdf') return await pdfReader(payload, context);
    throw new Error('Формат книги не поддерживается.');
  } catch (error) { await context.destroy(); throw error; }
}
