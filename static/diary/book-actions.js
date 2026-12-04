/* Explicit external navigation and native file saving, independent of the reader. */
function checkedUrl(value) {
  try {
    const url = new URL(value);
    if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) throw new Error();
    return url.href;
  } catch { throw new Error('Некорректная ссылка.'); }
}
export function openSource(value, context = {}) {
  const url = checkedUrl(value);
  if (typeof context.telegram?.openLink === 'function') {
    context.telegram.openLink(url, { try_instant_view: false });
    return;
  }
  if (context.launch?.sendEvent?.('web_app_open_link', { url, try_instant_view: false })) return;
  context.openWindow?.(url);
}
export function requestDownload(info, context = {}) {
  const params = { url: checkedUrl(info.url), file_name: info.file_name };
  if (params.url.startsWith('https://') && typeof context.telegram?.downloadFile === 'function' &&
      (!context.telegram.isVersionAtLeast || context.telegram.isVersionAtLeast('8.0'))) {
    context.telegram.downloadFile(params, context.onAccepted);
    return 'native';
  }
  if (params.url.startsWith('https://') && Number.parseInt(context.launch?.version || '0', 10) >= 8 &&
      context.launch?.sendEvent?.('web_app_request_file_download', params)) return 'native';
  openSource(params.url, context);
  return 'browser';
}
