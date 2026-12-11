(() => {
  const results = document.getElementById('listing-results');
  const url = new URL(window.location.href);
  const fromCache = results.dataset.cacheShell === 'true';
  if (url.searchParams.has('cached_board')) {
    url.searchParams.delete('cached_board');
    window.history.replaceState(window.history.state, '', url);
  }

  const cache = window.PageCache;
  const key = cache?.boardKey(url);
  const cached = fromCache && cache?.read(key);
  let displayed = results.innerHTML.trim();
  let checkedAt = Date.now();
  let checking = false;
  if (cached) {
    results.innerHTML = displayed = cached.html;
    checkedAt = cached.checkedAt;
  } else if (!fromCache && results.dataset.cacheable === 'true') {
    cache?.write(key, {html: displayed});
  }

  results.addEventListener('click', event => {
    const button = event.target.closest('[data-open-dialog]');
    if (button) {
      const dialog = document.getElementById(button.dataset.openDialog);
      if (!dialog) return;
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else dialog.setAttribute('open', '');
      document.body.classList.add('has-open-dialog');
      return;
    }
    const dialog = event.target.closest('.listing-detail-modal');
    if (!dialog || (event.target !== dialog && !event.target.closest('[data-close-dialog]'))) return;
    if (typeof dialog.close === 'function') dialog.close();
    else dialog.removeAttribute('open');
    document.body.classList.remove('has-open-dialog');
  });
  results.addEventListener('close', () => document.body.classList.remove('has-open-dialog'), true);

  async function checkForUpdates(required = false) {
    if (checking || (!required && Date.now() - checkedAt < 30000)) return;
    checking = true;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 12000);
    try {
      const previous = cache?.read(key);
      const headers = {'X-Listing-Fragment': '1'};
      if (previous?.etag) headers['If-None-Match'] = previous.etag;
      const response = await fetch(url, {headers, cache: 'no-store', signal: controller.signal});
      if (response.status !== 304 && !response.ok) throw new Error('Listing request failed');
      const template = document.createElement('template');
      template.innerHTML = response.status === 304 ? previous.html : (await response.text()).trim();
      const html = template.innerHTML;
      const etag = response.status === 304 ? previous.etag : response.headers.get('ETag');
      checkedAt = Date.now();
      cache?.write(key, {html, etag});
      const interacting = results.contains(document.activeElement) || results.querySelector('dialog[open]') ||
        Array.from(results.querySelectorAll('textarea')).some(field => field.value);
      if (html === displayed || interacting) return;
      results.dispatchEvent(new Event('listing:before-replace'));
      results.innerHTML = displayed = html;
      window.initializePhotoControls?.(results);
      results.querySelectorAll('form').forEach(window.ensureCsrfToken);
      if (typeof setAllLineUserInputs === 'function') {
        setAllLineUserInputs(window.LINE_USER_ID || '');
        results.querySelectorAll('input[name="line_user_id"]').forEach(input => {
          if (!window.LINE_ID_TOKEN) return;
          const token = document.createElement('input');
          token.type = 'hidden'; token.name = 'id_token'; token.value = window.LINE_ID_TOKEN;
          input.form.appendChild(token);
        });
        setLineAuthControls(Boolean(window.LINE_SESSION_AUTHENTICATED), 'LINEで開いてください');
      }
    } catch (error) {
      if (required && !displayed) {
        const retry = document.createElement('a');
        retry.href = url;
        retry.textContent = '投稿を読み込めませんでした。再読み込みする';
        results.appendChild(retry);
      }
    } finally {
      window.clearTimeout(timeout);
      checking = false;
      if (required) {
        window.keepPageTransitionSkeleton = false;
        window.hidePageTransitionSkeleton();
      }
    }
  }

  if (fromCache && !cached) {
    window.keepPageTransitionSkeleton = true;
    window.showPageTransitionSkeleton();
  }
  document.addEventListener('DOMContentLoaded', () => {
    if (fromCache) checkForUpdates(!cached);
  }, {once: true});
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') checkForUpdates();
  });
  window.addEventListener('pageshow', event => {
    if (event.persisted) checkForUpdates();
  });
  window.setInterval(() => {
    if (document.visibilityState === 'visible') checkForUpdates();
  }, 10 * 60 * 1000);
})();
