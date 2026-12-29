(function () {
  function isDirect(params) {
    if (!params) return false;
    const utmSource = (params.get('utm_source') || '').trim().toLowerCase();
    const utmMedium = (params.get('utm_medium') || '').trim().toLowerCase();
    return params.getAll('yclid').some(value => value.trim()) ||
      /^(?:yandex|ya)[_-]?direct$|^direct\.yandex\.ru$/.test(utmSource) ||
      (['yandex', 'ya'].includes(utmSource) && ['cpc', 'ppc', 'paid', 'search', 'display', 'cpm'].includes(utmMedium));
  }

  function savedTouch(storage, key) {
    try {
      const touch = JSON.parse(storage.getItem(key));
      if (!touch || typeof touch !== 'object' || Array.isArray(touch)) return null;
      const params = new URLSearchParams(touch);
      const sourceTags = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term',
        'yclid', 'ysclid', 'gclid', 'fbclid'];
      return sourceTags.some(tag => params.get(tag)?.trim()) ? params : null;
    } catch {
      return null;
    }
  }

  const query = new URLSearchParams(location.search);
  const referrer = document.referrer ? new URL(document.referrer) : null;
  const directVisit = isDirect(query) ||
    (referrer?.origin === location.origin && isDirect(referrer.searchParams));
  const storageKey = 'neo_checkout_first_source';
  let firstSource = directVisit ? 'direct' : 'other';

  // Store both outcomes, so a later visit cannot change the first source in this browser.
  try {
    const storage = window.localStorage;
    const saved = storage.getItem(storageKey);
    if (saved === 'direct' || saved === 'other') {
      firstSource = saved;
    } else {
      const earlierTouch = savedTouch(storage, 'neo_utm_first');
      if (earlierTouch) {
        firstSource = isDirect(earlierTouch) ? 'direct' : 'other';
      } else if (storage.getItem('neo_checkout_direct') === '1' ||
                 ['neo_utm_paid', 'neo_utm_last'].some(key => isDirect(savedTouch(storage, key)))) {
        firstSource = 'direct';
      }
      storage.setItem(storageKey, firstSource);
    }
  } catch {
    // If storage is unavailable, the current URL and referrer still work.
  }

  window.neoCheckoutFromDirect = firstSource === 'direct';
})();
