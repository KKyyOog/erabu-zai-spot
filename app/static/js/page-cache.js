(() => {
  const lifetime = 10 * 60 * 1000;
  const prefix = 'erabu-page-cache-v1:';

  function boardKey(url) {
    const params = url.searchParams;
    const type = params.get('type');
    const page = params.get('page') || '1';
    return 'board:' + JSON.stringify([
      type === 'materials' ? 'offer' : type || 'all',
      params.get('area') || 'all', params.get('material_type') || 'all',
      (params.get('q') || '').trim().slice(0, 100),
      /^\d+$/.test(page) ? Math.max(1, Math.min(100000, Number(page))) : 1,
    ]);
  }

  function read(key) {
    try {
      const cache = JSON.parse(window.sessionStorage.getItem(prefix + key) || 'null');
      if (cache && Date.now() - cache.checkedAt < lifetime) return cache;
      window.sessionStorage.removeItem(prefix + key);
    } catch (_) { /* Storage may be unavailable in LINE's browser. */ }
    return null;
  }

  function write(key, value) {
    try {
      const storage = window.sessionStorage;
      const boardKeys = Object.keys(storage).filter(key => key.startsWith(prefix + 'board:'));
      if (key.startsWith('board:') && !boardKeys.includes(prefix + key) && boardKeys.length >= 4) {
        storage.removeItem(boardKeys[0]);
      }
      storage.setItem(prefix + key, JSON.stringify({...value, checkedAt: Date.now()}));
    } catch (_) { /* The server-rendered page still works without storage. */ }
  }

  function clearVisits() {
    try {
      const storage = window.sessionStorage;
      Object.keys(storage).filter(key => key.startsWith(prefix)).forEach(key => storage.removeItem(key));
    } catch (_) { /* Storage may be unavailable. */ }
  }

  window.PageCache = {boardKey, read, write, clearVisits};
})();
