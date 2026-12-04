/* Local startup bridge: initial rendering/authentication never waits on a CDN. */
(function (w) {
  'use strict';
  var parameters = new URLSearchParams(w.location.hash.slice(1));
  var finished = false;
  var node = document.getElementById('startup');
  function event(name, data) {
    try {
      if (w.TelegramWebviewProxy && typeof w.TelegramWebviewProxy.postEvent === 'function') {
        w.TelegramWebviewProxy.postEvent(name, JSON.stringify(data || {}));
      } else if (w.external && typeof w.external.notify === 'function') {
        w.external.notify(JSON.stringify({ eventType: name, eventData: data || {} }));
      } else if (w.parent && w.parent !== w) {
        w.parent.postMessage(JSON.stringify({ eventType: name, eventData: data || {} }), 'https://web.telegram.org');
      }
      else { return false; }
      return true;
    } catch (_) { return false; }
  }
  var timer = setTimeout(function () {
    if (!finished && node) {
      node.hidden = false;
      node.textContent = 'Не удалось загрузить интерфейс. Закройте это окно и откройте новую кнопку после /start. Если сообщение повторяется — проверьте соединение.';
    }
  }, 12000);
  w.BookAppLaunch = {
    initData: parameters.get('tgWebAppData') || '',
    version: parameters.get('tgWebAppVersion') || '',
    sendEvent: event,
    phase: function (text) { if (!finished && node) node.textContent = text; },
    done: function () { finished = true; clearTimeout(timer); if (node) node.hidden = true; }
  };
  event('web_app_ready');
  event('web_app_expand');
})(window);
