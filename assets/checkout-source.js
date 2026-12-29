(function () {
  function isDirect(params) {
    const utmSource = (params.get('utm_source') || '').trim().toLowerCase();
    const utmMedium = (params.get('utm_medium') || '').trim().toLowerCase();
    return params.getAll('yclid').some(value => value.trim()) ||
      /^(?:yandex|ya)[_-]?direct$|^direct\.yandex\.ru$/.test(utmSource) ||
      (['yandex', 'ya'].includes(utmSource) && ['cpc', 'ppc', 'paid', 'search', 'display', 'cpm'].includes(utmMedium));
  }

  function wasDirect(storage, key) {
    try {
      const touch = JSON.parse(storage.getItem(key));
      return touch && isDirect(new URLSearchParams(touch));
    } catch {
      return false;
    }
  }

  const query = new URLSearchParams(location.search);
  const referrer = document.referrer ? new URL(document.referrer) : null;
  let fromDirect = isDirect(query) ||
    (referrer?.origin === location.origin && isDirect(referrer.searchParams));
  const storageKey = 'neo_checkout_direct';

  // Keep the Direct acquisition across visits. Seed it from existing attribution on rollout.
  try {
    const storage = window.localStorage;
    const saved = storage.getItem(storageKey) === '1';
    fromDirect = fromDirect || saved ||
      ['neo_utm_first', 'neo_utm_paid', 'neo_utm_last'].some(key => wasDirect(storage, key));
    if (fromDirect && !saved) storage.setItem(storageKey, '1');
  } catch {
    // If storage is unavailable, the current URL and referrer still work.
  }

  window.neoCheckoutFromDirect = fromDirect;
})();
