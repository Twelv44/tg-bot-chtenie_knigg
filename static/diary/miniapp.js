import { openReader, loadScript } from './reader.js';
import { openSource, requestDownload } from './book-actions.js';

const $ = id => document.getElementById(id);
let tg = window.Telegram?.WebApp;
const state = { books: [], notes: [], book: null, reader: null, selection: null, editing: null, locator: {}, panel: 'catalog', font: 19, opening: 0, genre: 'Все', shelf: 'all', access: 'all', tag: 'Все теги', profile: null };
let noticeTimer;
function notice(message, sticky = false) {
  clearTimeout(noticeTimer);
  $('notice').textContent = message;
  $('notice').hidden = !message;
  if ($('book-dialog')?.open && $('book-action-notice')) { $('book-action-notice').textContent = message; $('book-action-notice').hidden = !message; }
  if (!sticky) noticeTimer = setTimeout(() => { $('notice').hidden = true; }, 6500);
}
function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function button(text, handler, className = 'secondary') {
  const node = element('button', className, text);
  node.type = 'button';
  node.addEventListener('click', () => Promise.resolve().then(handler).catch(error => notice(error.message)));
  return node;
}
async function api(path, options = {}) {
  const headers = { 'X-Telegram-Init-Data': tg?.initData || window.BookAppLaunch?.initData || new URLSearchParams(location.hash.slice(1)).get('tgWebAppData') || '', ...options.headers };
  if (options.body && !(options.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
    options = { ...options, body: JSON.stringify(options.body) };
  }
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  let response;
  try { response = await fetch('/app/api/' + path, { ...options, headers, signal: controller.signal, cache: 'no-store', credentials: 'same-origin' }); }
  catch (error) { if (error.name === 'AbortError') throw new Error('Сервер не ответил за 15 секунд. Проверьте соединение и повторите попытку.'); throw error; }
  finally { clearTimeout(timeout); }
  if (!response.ok) {
    let message = 'Не удалось выполнить запрос. Попробуйте ещё раз.';
    try { message = (await response.json()).error || message; } catch { /* proxy error */ }
    throw new Error(message);
  }
  return response;
}
const json = async (path, options) => (await api(path, options)).json();
function empty(root, message, action) {
  const block = element('div', 'empty');
  block.append(element('p', '', message));
  if (action) block.append(button(action[0], action[1]));
  root.append(block);
}
async function leaveReader() {
  state.opening++;
  const reader = state.reader;
  state.reader = null;
  if (reader) await reader.destroy();
  state.selection = null;
  $('save-selection').hidden = true;
}
const panels = ['catalog', 'search', 'library', 'profile', 'notes', 'add', 'reader'];
function openDialog(id) {
  const node = $(id);
  if (node.showModal) node.showModal(); else node.setAttribute('open', '');
}
function closeDialog(id) {
  const node = $(id);
  if (node.close) node.close(); else node.removeAttribute('open');
}
async function showPanel(panel) {
  await leaveReader();
  state.panel = panel;
  document.body.classList.remove('reading');
  $('navigation').hidden = false;
  for (const name of panels) $(name + '-panel').hidden = name !== panel;
  for (const node of document.querySelectorAll('[data-panel]')) {
    const active = node.dataset.panel === panel || (['notes', 'add'].includes(panel) && node.dataset.panel === 'library');
    node.classList.toggle('active', active);
    if (active) node.setAttribute('aria-current', 'page'); else node.removeAttribute('aria-current');
  }
  tg?.BackButton?.hide();
  // Reset when entering the panel, before a slow request lets the user scroll.
  window.scrollTo({ top: 0, left: 0, behavior: 'instant' });
  if (panel === 'notes') await loadNotes();
  if (['library', 'catalog', 'search'].includes(panel)) await loadBooks();
  if (panel === 'profile') await loadProfile();
}
const palettes = ['linear-gradient(150deg,#6b7d57,#adb783)', 'linear-gradient(150deg,#5b6588,#a19fbd)', 'linear-gradient(150deg,#a35f4e,#dda980)', 'linear-gradient(150deg,#4d706e,#88ada1)', 'linear-gradient(150deg,#8b6684,#c3a0a7)', 'linear-gradient(150deg,#3c506e,#8596af)'];
function addCoverImage(book, container, eager = false) {
  if (!book.cover_url) return;
  const img = element('img', 'book-cover-image');
  img.alt = 'Обложка книги «' + book.title + '»';
  img.loading = eager ? 'eager' : 'lazy'; img.decoding = 'async';
  img.referrerPolicy = 'no-referrer';
  img.addEventListener('load', () => container.classList.add('has-cover'));
  img.addEventListener('error', () => { img.remove(); container.classList.remove('has-cover'); });
  img.src = book.cover_url;
  container.append(img);
}
function cover(book) {
  const node = element('div', 'book-cover');
  node.style.setProperty('--cover-bg', palettes[book.id % palettes.length]);
  node.append(element('span', 'cover-orbit'), element('span', 'cover-leaf'), element('span', 'cover-author', book.author), element('span', 'cover-title', book.title), element('span', 'cover-imprint', 'КНИЖНАЯ ПОЛКА'));
  const score = element('span', 'cover-score', book.score ? '★ ' + book.score + '/5' : '☆ —');
  score.title = book.score ? 'Средняя оценка читателей' : 'Пока нет оценок'; node.append(score);
  addCoverImage(book, node);
  return node;
}
function bookProgress(book) {
  const manual = book.pages > 0 ? book.page / book.pages * 100 : 0;
  const digital = Number.isFinite(book.reading_progress) ? book.reading_progress : 0;
  return Math.max(0, Math.min(100, Math.max(manual, digital)));
}
function progressLabel(book) {
  return bookProgress(book) > book.page / book.pages * 100
    ? Math.round(bookProgress(book)) + '%' : book.page + ' / ' + book.pages;
}
function bookCard(book) {
  const card = element('article', 'cover-card');
  const trigger = button('', () => showBook(book), 'cover-button');
  trigger.setAttribute('aria-label', 'Открыть книгу «' + book.title + '»');
  trigger.append(cover(book), element('h3', '', book.title), element('p', '', book.author));
  card.append(trigger);
  if (book.in_library) {
    const progress = element('progress'); progress.max = 100; progress.value = bookProgress(book);
    const status = element('div', 'cover-status');
    status.append(element('span', '', book.status), element('span', '', Math.round(bookProgress(book)) + '%'));
    card.append(progress, status);
  } else card.append(element('span', 'badge', book.genre));
  return card;
}
function renderCollection(id, rows, message) {
  const root = $(id); root.replaceChildren();
  if (!rows.length) return empty(root, message, ['Добавить книгу', () => showPanel('add')]);
  rows.forEach(book => root.append(bookCard(book)));
}
function renderBooks() {
  const accessible = state.books.filter(book => (book.has_file || safeLink(book.online_url)) &&
    (state.access === 'all' || (state.access === 'download' ? book.has_file : !book.has_file && safeLink(book.online_url))));
  const bookTags = book => book.tags?.length ? book.tags : [book.genre];
  const tags = ['Все теги', ...new Set(accessible.flatMap(bookTags).filter(Boolean))];
  if (!tags.includes(state.tag)) state.tag = 'Все теги';
  document.querySelectorAll('[data-tag-filters]').forEach(root => root.replaceChildren(...tags.map(tag => {
    const node = button(tag, () => { state.tag = tag; renderBooks(); }, 'chip' + (tag === state.tag ? ' active' : ''));
    node.dataset.tag = tag; node.setAttribute('aria-pressed', String(tag === state.tag)); return node;
  })));
  const available = accessible.filter(book => state.tag === 'Все теги' || bookTags(book).includes(state.tag));
  document.querySelectorAll('[data-access]').forEach(node => {
    node.classList.toggle('active', node.dataset.access === state.access);
    node.setAttribute('aria-pressed', String(node.dataset.access === state.access));
  });
  const mine = available.filter(book => book.in_library);
  $('book-count').textContent = mine.length;
  renderCollection('book-list', mine.filter(book => state.shelf === 'all' || book.status_code === state.shelf), 'Здесь появятся ваши книги. Добавьте книгу из каталога или загрузите свою.');
  const query = $('book-search').value.toLocaleLowerCase().trim();
  renderCollection('search-list', available.filter(book => (book.title + ' ' + book.author + ' ' + bookTags(book).join(' ')).toLocaleLowerCase().includes(query)), 'По этому запросу книги не найдены.');
  const genres = ['Все', ...new Set(available.map(book => book.genre))];
  if (!genres.includes(state.genre)) state.genre = 'Все';
  renderCollection('catalog-list', available.filter(book => state.genre === 'Все' || book.genre === state.genre), 'Нет доступных книг по выбранным фильтрам. Загрузите файл или добавьте ссылку на чтение.');
  $('genre-filters').replaceChildren(...genres.map(genre => button(genre, () => { state.genre = genre; renderBooks(); }, 'chip' + (genre === state.genre ? ' active' : ''))));
  const continuing = mine.filter(book => book.last_read_at && book.status_code !== 'finished').sort((a, b) => b.last_read_at.localeCompare(a.last_read_at));
  const featured = continuing[0] || mine.find(book => book.status_code === 'reading') || available.find(book => book.has_file) || available[0];
  const root = $('featured'); root.replaceChildren();
  if (!featured) { root.className = 'featured-placeholder'; root.append(element('p', '', 'Ваша история начинается с первой книги.'), button('Добавить книгу', () => showPanel('add'), 'primary')); return; }
  root.className = 'featured-card';
  root.style.setProperty('--cover-bg', palettes[featured.id % palettes.length]);
  const art = element('div', 'featured-art'); art.setAttribute('aria-hidden', 'true');
  art.append(element('span', 'cover-orbit'), element('span', 'cover-leaf'), element('span', 'cover-letter', featured.title[0]));
  addCoverImage(featured, art, true);
  const info = element('div', 'featured-content');
  info.append(element('span', 'featured-tag', featured.genre));
  if (featured.score) info.append(element('span', 'featured-tag', '★ ' + featured.score + '/5'));
  info.append(element('h2', '', featured.title), element('p', '', featured.author + ' · ' + featured.pages + ' страниц'));
  info.append(button(featured.last_read_at ? 'Продолжить' : featured.has_file ? 'Читать' : 'О книге', () => featured.has_file ? readBook(featured.id) : showBook(featured), 'primary'));
  if (featured.in_library) {
    const progress = element('progress'); progress.value = bookProgress(featured); progress.max = 100;
    const row = element('div', 'featured-progress'); row.append(progress, element('span', '', progressLabel(featured))); info.append(row);
  }
  root.append(art, info);
}
function updateBookSelects() {
  const previous = $('note-filter').value;
  $('note-filter').replaceChildren(new Option('Все книги', ''));
  $('note-book').replaceChildren(new Option('Выберите книгу', ''));
  for (const book of state.books.filter(book => book.in_library)) {
    $('note-filter').add(new Option(book.title, book.id));
    $('note-book').add(new Option(book.title, book.id));
  }
  $('note-filter').value = previous;
}
async function loadBooks() {
  const result = await json('books/?scope=catalog');
  state.books = result.books;
  renderBooks();
  updateBookSelects();
}
async function showBook(book) {
  state.book = book;
  const root = $('book-detail'); root.replaceChildren();
  const artwork = element('div', 'detail-cover'); artwork.append(cover(book));
  root.append(artwork, element('h2', 'detail-title', book.title), element('p', 'detail-author', book.author));
  const meta = element('div', 'detail-meta');
  [book.genre, book.pages + (book.pages_estimated ? ' условных страниц' : ' страниц'), book.score ? '★ ' + book.score : ''].filter(Boolean).forEach(text => meta.append(element('span', '', text)));
  root.append(meta);
  const tags = element('div', 'book-tags');
  for (const tag of book.tags || []) tags.append(element('span', 'chip', tag));
  root.append(tags);
  if (book.description) root.append(element('p', 'detail-description', book.description));
  if (book.in_library) root.append(element('p', 'muted', book.status + ' · ' + progressLabel(book) + (bookProgress(book) > book.page / book.pages * 100 ? ' прочитано' : ' страниц')));
  const statusLabel = element('label', 'book-status-label', 'Статус книги');
  const selector = element('select', 'book-status'); selector.setAttribute('aria-label', 'Статус книги');
  if (!book.in_library) { const placeholder = new Option('Выберите статус, чтобы добавить книгу', ''); placeholder.disabled = true; selector.add(placeholder); }
  for (const [value, label] of [['planned','Буду читать'],['reading','Читаю'],['finished','Прочитано'],['paused','Отложено'],['dropped','Брошено']]) selector.add(new Option(label, value));
  selector.value = book.status_code || '';
  selector.addEventListener('change', async () => {
    selector.disabled = true;
    try {
      const updated = await json('books/' + book.id + '/status/', { method: 'PATCH', body: { status: selector.value } });
      closeDialog('book-dialog'); await loadBooks(); await showBook(updated); notice('Статус сохранён.');
    } catch (error) { selector.value = book.status_code || ''; notice(error.message); }
    finally { selector.disabled = false; }
  });
  statusLabel.append(selector, element('small', '', '«Прочитано» отмечает книгу завершённой. Остальные статусы сохраняют текущую страницу.'));
  root.append(statusLabel);
  const ratingBox = element('section', 'book-rating');
  ratingBox.append(element('h3', '', 'Рейтинг читателей'), element('p', 'rating-summary',
    book.score ? '★ ' + book.score + ' / 5 · Оценок: ' + (book.rating_count || 0) : 'Пока нет оценок'));
  ratingBox.append(element('p', 'muted', book.rating ? 'Ваша оценка: ' + book.rating + ' / 5' : 'Ваша оценка пока не выставлена'));
  const stars = element('div', 'rating-stars'); stars.setAttribute('role', 'group'); stars.setAttribute('aria-label', 'Ваша оценка книги');
  let savingRating = false;
  async function saveRating(rating) {
    if (savingRating) return;
    savingRating = true;
    ratingBox.querySelectorAll('button').forEach(node => { node.disabled = true; });
    try {
      const updated = await json('books/' + book.id + '/rating/', { method: 'PATCH', body: { rating } });
      state.books = state.books.map(row => row.id === book.id ? updated : row); renderBooks();
      await showBook(updated); notice(rating === null ? 'Оценка удалена.' : 'Оценка сохранена.');
    } catch (error) {
      notice(error.message);
      ratingBox.querySelectorAll('button').forEach(node => { node.disabled = node.dataset.rating && book.status_code !== 'finished'; });
    } finally { savingRating = false; }
  }
  for (let value = 1; value <= 5; value++) {
    const star = button(value <= (book.rating || 0) ? '★' : '☆', () => saveRating(value), 'rating-star');
    star.dataset.rating = value; star.disabled = book.status_code !== 'finished';
    star.setAttribute('aria-label', 'Оценить на ' + value + ' из 5'); star.setAttribute('aria-pressed', String(book.rating === value));
    stars.append(star);
  }
  ratingBox.append(stars);
  if (book.status_code !== 'finished') ratingBox.append(element('small', 'muted', 'Оценку можно поставить после выбора статуса «Прочитано».'));
  if (book.rating) ratingBox.append(button('Удалить мою оценку', () => saveRating(null), 'text-button'));
  root.append(ratingBox);
  const actions = element('div', 'card-actions');
  if (book.has_file) actions.append(button(book.last_read_at ? 'Продолжить чтение' : 'Читать', async () => { closeDialog('book-dialog'); await readBook(book.id); }, 'primary'));
  if (!book.in_library) actions.append(button('Добавить в мои книги', async () => {
    await json('books/' + book.id + '/library/', { method: 'POST', body: {} });
    closeDialog('book-dialog'); await loadBooks(); notice('Книга добавлена в вашу библиотеку.');
  }, book.has_file ? 'secondary' : 'primary'));
  if (book.has_file) {
    const download = button('Скачать на устройство', async () => {
      download.disabled = true;
      try {
        const info = await json('books/' + book.id + '/download/', { method: 'POST', body: {} });
        const mode = requestDownload(info, actionContext());
        notice(mode === 'native' ? 'Подтвердите скачивание в Telegram.' : 'Открываем файл. На iPhone выберите «Поделиться → Сохранить в Файлы».');
      } finally { download.disabled = false; }
    });
    actions.append(download);
  }
  if (safeLink(book.online_url)) actions.append(button('Источник: ' + new URL(book.online_url).hostname + ' ↗', () => openSource(book.online_url, actionContext())));
  if (!book.has_file) root.append(element('p', 'file-unavailable', 'Файл книги не добавлен. Читать и скачать её здесь можно после загрузки PDF, EPUB, FB2 или TXT. Внешний источник открывается отдельно.'));
  actions.append(button('Цитаты и заметки', async () => { closeDialog('book-dialog'); await showPanel('notes'); $('note-filter').value = String(book.id); renderNotes(); }));
  if (book.in_library) actions.append(button('Записать прогресс', () => { closeDialog('book-dialog'); openProgress(book); }));
  if (book.in_library) {
    const forecastBox = element('section', 'book-forecast'); forecastBox.hidden = true;
    forecastBox.setAttribute('aria-live', 'polite');
    const forecastText = element('p');
    forecastBox.append(element('h3', '', 'Прогноз чтения'), forecastText);
    root.append(forecastBox);
    const forecastAction = button('Прогноз чтения', async () => {
      forecastAction.disabled = true;
      try {
        const result = await json('books/' + book.id + '/forecast/');
        forecastText.textContent = result.forecast;
        forecastBox.hidden = false;
        forecastBox.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      } finally { forecastAction.disabled = false; }
    });
    actions.append(forecastAction);
  }

  actions.append(button('Загрузить свой файл', async () => { closeDialog('book-dialog'); await prefillBook(book); }));
  const feedback = element('p', 'notice'); feedback.id = 'book-action-notice'; feedback.hidden = true; feedback.setAttribute('role', 'status');
  root.append(feedback, actions);
  openDialog('book-dialog');
}
async function loadProfile() {
  const data = await json('profile/'); state.profile = data;
  $('profile-name').textContent = data.name;
  $('profile-avatar').textContent = data.name[0] || 'Ч';
  $('profile-stats').replaceChildren(...[[data.finished, 'прочитано'], [data.pages, 'страниц'], [data.quotes, 'заметок']].map(([value, label]) => {
    const block = element('div', 'stat'); block.append(element('strong', '', value), element('span', '', label)); return block;
  }));
  $('goal-year').textContent = data.year;
  $('goal-label').textContent = data.finished_year + ' / ' + (data.goal || '—');
  $('goal-progress').value = data.finished_year; $('goal-progress').max = data.goal || 1;
  $('goal-copy').textContent = data.goal ? 'Ещё ' + Math.max(0, data.goal - data.finished_year) + ' книг до цели' : 'Выберите, сколько книг хотите прочитать за год';
  $('goal-input').value = data.goal || '';
}
function openProgress(book) {
  state.book = book;
  $('progress-page').min = book.page + 1; $('progress-page').max = book.pages;
  $('progress-page').value = ''; $('progress-minutes').value = ''; $('progress-error').hidden = true;
  $('progress-unit-hint').textContent = book.pages_estimated ? 'Для этого электронного текста используется условный объём 100 страниц. Сохранено: ' + book.page + ' из ' + book.pages + '.' : 'Сохранено: ' + book.page + ' из ' + book.pages + ' страниц.';
  if (book.page >= book.pages) return notice('Книга уже прочитана.');
  openDialog('progress-dialog');
}
function locatorLabel(locator) {
  if (locator?.type === 'pdf') return `Страница ${locator.page}`;
  if (locator?.type === 'epub') return 'Место в электронной книге';
  if (locator?.type === 'text') return `Абзац ${Number(locator.paragraph || 0) + 1}`;
  return 'Заметка без привязки к месту';
}
function renderNotes() {
  const root = $('notes-list');
  root.replaceChildren();
  const query = $('note-search').value.toLocaleLowerCase();
  const bookId = $('note-filter').value;
  const notes = state.notes.filter(note => (!bookId || String(note.book_id) === bookId) && [note.title, note.text, note.comment, note.book_title, ...note.tags].join('\n').toLocaleLowerCase().includes(query));
  if (!notes.length) return empty(root, 'Пока нет заметок по этому запросу. Выделите текст в книге или запишите свою мысль.', ['Создать заметку', () => editNote()]);
  const groups = new Map();
  for (const note of notes) {
    let group = groups.get(note.book_id);
    if (!group) {
      group = element('section', 'note-group');
      group.append(element('h3', '', note.book_title));
      groups.set(note.book_id, group);
      root.append(group);
    }
    const card = element('article', 'note-card');
    if (note.title) card.append(element('h4', '', note.title));
    if (note.text) card.append(element('blockquote', '', note.text));
    if (note.comment) card.append(element('p', 'note-comment', note.comment));
    const tags = element('div', 'note-tags');
    note.tags.forEach(tag => tags.append(element('span', '', '#' + tag)));
    card.append(tags, element('p', 'note-date', new Date(note.created_at).toLocaleDateString('ru-RU') + ' · ' + locatorLabel(note.locator)));
    const actions = element('div', 'note-actions');
    if (Object.keys(note.locator).length) actions.append(button('К месту в книге ↗', () => readBook(note.book_id, note.locator)));
    actions.append(button('Изменить', () => editNote(note)), button('Удалить', async () => {
      if (!window.confirm('Удалить эту заметку?')) return;
      await json(`notes/${note.id}/`, { method: 'DELETE' });
      await loadNotes();
      notice('Заметка удалена.');
    }));
    card.append(actions);
    group.append(card);
  }
}
async function loadNotes() {
  state.notes = (await json('notes/')).notes;
  // Old command quotes may belong to public books outside the current library.
  for (const note of state.notes) {
    if (![...$('note-filter').options].some(option => option.value === String(note.book_id))) $('note-filter').add(new Option(note.book_title, note.book_id));
    if (![...$('note-book').options].some(option => option.value === String(note.book_id))) $('note-book').add(new Option(note.book_title, note.book_id));
  }
  renderNotes();
}
function editNote(note = null, selection = null) {
  state.editing = note?.id || null;
  state.locator = note?.locator || selection?.locator || {};
  $('note-form').reset();
  $('note-error').hidden = true;
  $('note-dialog-title').textContent = note ? 'Редактировать заметку' : selection ? 'Сохранить цитату' : 'Новая заметка';
  const book = note?.book_id || selection?.book_id || (state.panel === 'reader' ? state.book?.id : $('note-filter').value);
  if (book && ![...$('note-book').options].some(option => option.value === String(book))) $('note-book').add(new Option(state.book?.title || 'Книга', book));
  $('note-book').value = book || '';
  $('note-book').disabled = Boolean(note || selection);
  $('note-title').value = note?.title || '';
  $('note-text').value = note?.text || selection?.text || '';
  $('note-comment').value = note?.comment || '';
  $('note-tags').value = (note?.tags || []).join(', ');
  $('note-location').textContent = locatorLabel(state.locator);
  openDialog('note-dialog');
}
async function saveNote(event) {
  event.preventDefault();
  const submit = event.submitter;
  submit.disabled = true;
  $('note-error').hidden = true;
  try {
    const data = { book_id: Number($('note-book').value), title: $('note-title').value,
      text: $('note-text').value, comment: $('note-comment').value,
      tags: $('note-tags').value.split(',').map(s => s.trim()).filter(Boolean), locator: state.locator };
    await json(state.editing ? `notes/${state.editing}/` : 'notes/', { method: state.editing ? 'PATCH' : 'POST', body: data });
    closeDialog('note-dialog');
    state.selection = null;
    $('save-selection').hidden = true;
    window.getSelection()?.removeAllRanges();
    notice('Заметка сохранена в цитатнике.');
    if (state.panel === 'notes') await loadNotes();
  } catch (error) {
    $('note-error').textContent = error.message;
    $('note-error').hidden = false;
  } finally { submit.disabled = false; }
}
function actionContext() {
  return { telegram: tg, launch: window.BookAppLaunch, openWindow: url => window.open(url, '_blank', 'noopener,noreferrer'), onAccepted: accepted => { if (!accepted) notice('Скачивание отменено.'); } };
}
async function prefillBook(book) {
  await showPanel('add');
  const form = $('book-form');
  form.elements.title.value = book.title; form.elements.author.value = book.author; form.elements.pages.value = book.pages;
  form.elements.online_url.value = '';
  notice('Файл будет добавлен как ваше личное издание.');
}
function safeLink(url) {
  try { return ['http:', 'https:'].includes(new URL(url).protocol); } catch { return false; }
}
function showReaderError(message, book) {
  const root = $('reading-area');
  root.className = '';
  root.replaceChildren();
  const block = element('div', 'reader-error');
  block.append(element('p', '', message));
  const actions = element('div', 'card-actions');
  if (book?.id) actions.append(button('Повторить загрузку', () => readBook(book.id), 'primary'));
  if (safeLink(book?.online_url)) {
    actions.append(button('Внешний источник ↗', () => openSource(book.online_url, actionContext()), 'primary'));
  }
  actions.append(button('Добавить своё издание', () => showPanel('add')), button('Создать заметку', () => editNote()));
  block.append(actions);
  root.append(block);
  $('reader-location').textContent = 'Заметки доступны без файла';
}
async function readBook(id, requestedPosition = null) {
  await leaveReader();
  const generation = state.opening;
  state.panel = 'reader';
  document.body.classList.add('reading');
  $('notice').hidden = true;
  for (const name of panels.filter(name => name !== 'reader')) $(name + '-panel').hidden = true;
  $('reader-panel').hidden = false;
  $('navigation').hidden = true;
  $('reader-title').textContent = 'Открываем книгу…';
  $('reader-author').textContent = '';
  const surface = element('div', 'reader-surface');
  const readerToc = document.createElement('select');
  $('reading-area').className = '';
  surface.append(element('p', 'empty', 'Подготавливаем книгу…'));
  $('reading-area').replaceChildren(surface);
  $('reader-toc').replaceChildren(new Option('Оглавление', ''));
  $('reader-location').textContent = 'Загрузка…';
  $('reader-progress-label').textContent = 'Записать прогресс';
  $('reader-prev').disabled = $('reader-next').disabled = true;
  tg?.BackButton?.show();
  state.book = null;
  try {
    let book = await json(`books/${id}/`);
    if (generation !== state.opening) return;
    if (!book.has_file) { await showPanel('library'); await showBook(book); return; }
    if (!book.in_library) book = await json(`books/${id}/library/`, { method: 'POST', body: {} });
    if (generation !== state.opening) return;
    state.book = book;
    $('reader-title').textContent = book.title;
    $('reader-author').textContent = book.author;
    // A failed progress lookup must not prevent opening the book itself.
    const saved = requestedPosition || await json(`books/${id}/position/`)
      .then(result => result.locator).catch(() => ({}));
    const response = await api(`books/${id}/content/`);
    if (generation !== state.opening) return;
    let payload;
    if (response.headers.get('Content-Type').includes('application/json')) payload = await response.json();
    else payload = { format: response.headers.get('X-Book-Format'), data: await response.arrayBuffer() };
    if (generation !== state.opening) return;
    const reader = await openReader(payload, {
      root: surface, toc: readerToc, position: saved, font: state.font,
      isActive: () => generation === state.opening,
      theme: document.documentElement.dataset.theme,
      onPosition: locator => json(`books/${book.id}/position/`, { method: 'PUT', body: { locator } }),
      onSelection: selection => {
        if (generation !== state.opening) return;
        state.selection = selection && { ...selection, book_id: book.id };
        $('save-selection').hidden = !selection;
      },
      onTocValue: value => { if (generation === state.opening) $('reader-toc').value = value; },
      onLocation: label => {
        if (generation !== state.opening) return;
        $('reader-location').textContent = label;
        $('reader-progress-label').textContent = payload.format === 'pdf' ? 'Записать прогресс' : 'Сохранить место';
      },
      onError: error => { if (generation === state.opening) notice(error.message); },
    });
    if (generation !== state.opening) { await reader.destroy(); return; }
    state.reader = reader;
    const tocValue = readerToc.value;
    $('reader-toc').replaceChildren(...readerToc.childNodes);
    $('reader-toc').disabled = readerToc.disabled;
    $('reader-toc').value = tocValue;
    $('reader-prev').disabled = $('reader-next').disabled = false;
  } catch (error) { if (generation === state.opening) showReaderError(error.message, state.book); }
}
function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem('reading-theme', theme); } catch { /* optional storage */ }
  state.reader?.theme(theme);
}
function wire() {
  document.querySelectorAll('[data-panel]').forEach(node => node.addEventListener('click', () => showPanel(node.dataset.panel).catch(error => notice(error.message))));
  document.querySelectorAll('[data-open]').forEach(node => node.addEventListener('click', () => showPanel(node.dataset.open).catch(error => notice(error.message))));
  document.querySelectorAll('[data-close]').forEach(node => node.addEventListener('click', () => closeDialog(node.dataset.close)));
  $('all-books').addEventListener('click', () => showPanel('search').catch(error => notice(error.message)));
  $('library-notes').addEventListener('click', () => showPanel('notes').catch(error => notice(error.message)));
  document.querySelectorAll('[data-shelf]').forEach(node => node.addEventListener('click', () => {
    state.shelf = node.dataset.shelf;
    document.querySelectorAll('[data-shelf]').forEach(item => item.classList.toggle('active', item === node));
    renderBooks();
  }));
  $('reader-settings').addEventListener('click', () => { $('reader-tools').hidden = !$('reader-tools').hidden; });
  $('reader-theme').addEventListener('click', () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
  $('reader-progress').addEventListener('click', async () => {
    if (!state.book || !state.reader) return;
    const position = state.reader.position();
    if (['text', 'epub'].includes(position.type)) {
      notice('Место чтения сохраняется автоматически. ' + $('reader-location').textContent + '.');
      await state.reader.flush();
      return;
    }
    openProgress(state.book);
  });
  $('goal-form').addEventListener('submit', async event => {
    event.preventDefault();
    try { await json('profile/', { method: 'POST', body: { goal: Number($('goal-input').value) } }); await loadProfile(); notice('Цель сохранена.'); }
    catch (error) { notice(error.message); }
  });
  $('progress-form').addEventListener('submit', async event => {
    event.preventDefault();
    const submit = event.submitter || $('progress-form').querySelector('button[type="submit"]');
    if (submit.disabled) return;
    submit.disabled = true;
    try {
      const book = await json('books/' + state.book.id + '/progress/', { method: 'POST', body: { page: Number($('progress-page').value), minutes: Number($('progress-minutes').value) } });
      state.books = state.books.map(row => row.id === book.id ? book : row);
      renderBooks();
      state.book = book; closeDialog('progress-dialog'); notice('Прогресс сохранён.');
      if (state.panel === 'profile') await loadProfile(); else if (state.panel !== 'reader') await loadBooks();
    } catch (error) { $('progress-error').textContent = error.message; $('progress-error').hidden = false; }
    finally { submit.disabled = false; }
  });
  $('book-search').addEventListener('input', renderBooks);
  document.querySelectorAll('[data-access]').forEach(node => node.addEventListener('click', () => { state.access = node.dataset.access; renderBooks(); }));
  $('note-search').addEventListener('input', renderNotes);
  $('note-filter').addEventListener('change', renderNotes);
  $('new-note').addEventListener('click', () => editNote());
  $('close-note').addEventListener('click', () => $('note-dialog').close());
  $('note-form').addEventListener('submit', saveNote);
  $('note-book').addEventListener('change', () => { state.locator = {}; $('note-location').textContent = locatorLabel({}); });
  $('reader-back').addEventListener('click', () => showPanel('library').catch(error => notice(error.message)));
  tg?.BackButton?.onClick(() => showPanel('library').catch(error => notice(error.message)));
  $('reader-note').addEventListener('click', () => {
    if (!state.book) return;
    editNote(null, state.selection || { book_id: state.book.id, text: '', locator: state.reader?.position() || {} });
  });
  $('save-selection').addEventListener('pointerdown', event => event.preventDefault());
  $('save-selection').addEventListener('click', () => { if (state.selection) editNote(null, state.selection); });
  $('reader-prev').addEventListener('click', () => state.reader?.prev().catch(error => notice(error.message)));
  $('reader-next').addEventListener('click', () => state.reader?.next().catch(error => notice(error.message)));
  $('reader-toc').addEventListener('change', () => state.reader?.go($('reader-toc').value).catch(error => notice(error.message)));
  for (const [id, delta] of [['font-down', -2], ['font-up', 2]]) $(id).addEventListener('click', () => {
    state.font = Math.max(13, Math.min(31, state.font + delta));
    document.documentElement.style.setProperty('--reader-font', state.font + 'px');
    state.reader?.font(state.font);
    try { localStorage.setItem('reading-font', state.font); } catch { /* optional */ }
  });
  $('theme-toggle').addEventListener('click', () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
  $('book-form').elements.file.addEventListener('change', event => { $('file-name').textContent = event.target.files[0]?.name || 'Выберите файл на устройстве'; });
  $('book-form').addEventListener('submit', async event => {
    event.preventDefault();
    const submit = event.submitter;
    submit.disabled = true;
    $('book-error').hidden = true;
    try {
      const data = new FormData(event.target);
      const file = event.target.elements.file.files[0];
      if (file && file.size > 20 * 1024 * 1024) throw new Error('Для читалки подходят файлы до 20 МиБ.');
      if (!file) data.delete('file');
      const book = await json('books/', { method: 'POST', body: data });
      event.target.reset();
      $('file-name').textContent = 'Выберите файл на устройстве';
      await showPanel('library');
      notice(`«${book.title}» добавлена в библиотеку.`);
    } catch (error) { $('book-error').textContent = error.message; $('book-error').hidden = false; }
    finally { submit.disabled = false; }
  });
  document.addEventListener('visibilitychange', () => { if (document.hidden) state.reader?.flush(); });
}
async function start() {
  $('today').textContent = new Date().toLocaleDateString('ru-RU', { weekday: 'long', day: 'numeric', month: 'long' });
  // Authentication uses signed native launch data immediately. The optional SDK
  // only adds native controls; its CDN cannot hold the library hostage.
  try {
    const font = Number(localStorage.getItem('reading-font'));
    if (font >= 13 && font <= 31) state.font = font;
    setTheme(localStorage.getItem('reading-theme') || tg?.colorScheme || 'light');
  } catch { setTheme(tg?.colorScheme || 'light'); }
  document.documentElement.style.setProperty('--reader-font', state.font + 'px');
  wire();
  window.BookAppLaunch?.phase('Загружаем вашу библиотеку…');
  if (tg) { tg.ready(); tg.expand(); }
  else loadScript('https://telegram.org/js/telegram-web-app.js', 8000).then(() => {
    tg = window.Telegram?.WebApp;
    tg?.ready(); tg?.expand();
    tg?.BackButton?.onClick(() => showPanel('library').catch(error => notice(error.message)));
  }).catch(() => { /* Native initData and local UI work without optional SDK. */ });
  try {
    await loadBooks();
    window.BookAppLaunch?.done();
    const id = Number(new URLSearchParams(location.search).get('book'));
    if (Number.isSafeInteger(id) && id > 0) await readBook(id);
    else if (new URLSearchParams(location.search).get('view') === 'notes') await showPanel('notes');
  } catch (error) {
    window.BookAppLaunch?.done();
    $('catalog-list').replaceChildren();
    empty($('catalog-list'), error.message, ['Повторить', () => location.reload()]);
    notice('Откройте библиотеку новой кнопкой после /start. В обычном браузере доступ возможен только в локальном режиме разработки.', true);
  }
}
start().catch(error => {
  window.BookAppLaunch?.done();
  notice('Не удалось запустить приложение: ' + error.message, true);
});
