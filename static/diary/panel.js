/* Refresh only live regions; keep filters, expanded details and text selection. */
(() => {
  const root = document.querySelector('[data-live]');
  if (!root) return;
  const status = root.querySelector('.live-status');
  const pause = root.querySelector('[data-pause]');
  let paused = false;
  let pending = false;
  let lastSuccess = new Date().toLocaleTimeString('ru-RU');
  pause.addEventListener('click', () => {
    paused = !paused;
    pause.textContent = paused ? 'Продолжить' : 'Пауза';
    pause.setAttribute('aria-pressed', String(paused));
    status.textContent = paused ? `Обновление приостановлено · ${lastSuccess}` : 'Автообновление каждые 5 секунд';
    if (!paused) refresh();
  });
  async function refresh() {
    if (paused || pending || document.hidden || window.getSelection()?.toString()) return;
    pending = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    try {
      const url = new URL(root.dataset.endpoint, window.location.origin);
      url.search = window.location.search;
      url.searchParams.set('mode', root.dataset.mode);
      const response = await fetch(url, {credentials: 'same-origin', signal: controller.signal, headers: {Accept: 'application/json'}});
      if (!response.ok) throw new Error(String(response.status));
      const data = await response.json();
      if (paused) return;
      const events = document.getElementById('live-events');
      const open = new Set([...events.querySelectorAll('details[open]')].map(node => node.closest('[data-event-id]').dataset.eventId));
      const focused = document.activeElement;
      const focusedId = events.contains(focused) ? focused.closest('[data-event-id]')?.dataset.eventId : null;
      // Keep expanded events that have just moved outside the latest page.
      const expanded = [...events.querySelectorAll('[data-event-id]')].filter(node => open.has(node.dataset.eventId));
      events.innerHTML = data.events_html;
      for (const node of expanded) {
        if (!events.querySelector(`[data-event-id="${node.dataset.eventId}"]`)) events.append(node);
      }
      for (const node of events.querySelectorAll('details')) {
        if (open.has(node.closest('[data-event-id]').dataset.eventId)) node.open = true;
      }
      if (focusedId) events.querySelector(`[data-event-id="${focusedId}"] summary`)?.focus({preventScroll: true});
      if (data.summary_html) document.getElementById('live-summary').innerHTML = data.summary_html;
      lastSuccess = data.updated_at;
      status.textContent = `Обновлено ${lastSuccess} · каждые 5 секунд`;
      status.classList.remove('failed');
    } catch (error) {
      status.textContent = `Нет связи с панелью · последнее обновление ${lastSuccess}. Проверьте подключение и вход.`;
      status.classList.add('failed');
    } finally {
      clearTimeout(timeout);
      pending = false;
    }
  }
  setInterval(refresh, 5000);
})();
