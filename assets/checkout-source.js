(function () {
  function source(params) {
    const utmSource = (params.get('utm_source') || '').trim().toLowerCase();
    const utmMedium = (params.get('utm_medium') || '').trim().toLowerCase();
    if (params.getAll('yclid').some(value => value.trim()) ||
        /^(?:yandex|ya)[_-]?direct$|^direct\.yandex\.ru$/.test(utmSource) ||
        (['yandex', 'ya'].includes(utmSource) && ['cpc', 'ppc', 'paid', 'search', 'display', 'cpm'].includes(utmMedium))) {
      return 'direct';
    }
    if (utmSource || utmMedium || ['ysclid', 'gclid', 'fbclid'].some(tag => params.get(tag))) return 'other';
    return null;
  }

  const query = new URLSearchParams(location.search);
  const referrer = document.referrer ? new URL(document.referrer) : null;
  const internal = referrer?.origin === location.origin;
  const visitSource = source(query) ?? (internal ? source(referrer.searchParams) : null);
  const continuing = internal || query.has('paid_spread') ||
    performance.getEntriesByType('navigation')[0]?.type === 'reload';
  const storageKey = 'neo_checkout_direct';
  let fromDirect = visitSource === 'direct';

  // Keep the source through the checkout in this tab and reset it on a new visit.
  try {
    if (visitSource === null && continuing) fromDirect = sessionStorage.getItem(storageKey) === '1';
    if (fromDirect) sessionStorage.setItem(storageKey, '1');
    else sessionStorage.removeItem(storageKey);
  } catch (error) {
    // If storage is unavailable, the current URL and referrer still work.
  }

  window.neoCheckoutFromDirect = fromDirect;
})();
