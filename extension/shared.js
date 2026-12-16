/* What every content script shares: option matching that mirrors same_choice in core/automation/models.py, the page's timers
   as they were when the extension loaded, and the helpers hand-written adapters take from R. Loaded first. */
globalThis.internShared = (() => {
  const normalize = value =>
    String(value ?? '')
      .trim()
      .replace(/[\s*:✱✳]+$/g, '')
      .replace(/\s+/g, ' ')
      .toLowerCase();
  // A listed option may differ from the approved answer only in punctuation ("Mr" picks "Mr.") or by a qualifier after a comma, bracket,
  // dash or colon ("Singapore" picks "Singapore, SGP"; "Bachelor's" picks "Bachelors (Hons)", apostrophes and full stops aside), or by a
  // trailing "Degree" ("Bachelor's Degree"), or by the answer's calling code ("Singapore +65" picks "Singapore"); an exact wording
  // always wins. Mirrors same_choice in core/automation/models.py.
  const loose = value => normalize(value).replace(/[^\p{L}\p{N}]+/gu, '');
  const bare = value => normalize(value).replace(/[.'’]/g, '');
  const qualified = (a, b) => {
    const x = bare(a),
      y = bare(b),
      p = normalize(a),
      q = normalize(b);
    return (
      (!!y && x.startsWith(y) && /^\s*[,(\-–—:]/.test(x.slice(y.length))) ||
      (!!y && x === y + ' degree') ||
      (!!p && q.startsWith(p) && /^\s*\(?\+\d{1,4}\)?$/.test(q.slice(p.length)))
    );
  };
  const same = (a, b) => normalize(a) === normalize(b) || (!!loose(b) && loose(a) === loose(b)) || qualified(a, b);
  const optionsFor = (items, value, text = o => o.innerText || o.textContent) => {
    for (const test of [
      o => normalize(text(o)) === normalize(value),
      o => !!loose(value) && loose(text(o)) === loose(value),
      o => qualified(text(o), value),
    ]) {
      const found = items.filter(test);
      if (found.length) return found;
    }
    return [];
  };
  const native = {MutationObserver};
  for (const name of ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'requestAnimationFrame', 'cancelAnimationFrame'])
    native[name] = window[name].bind(window);
  // What every hand-written adapter (adapters/*.js) takes from R rather than keeping its own copy.
  const wait = ms => new Promise(resolve => native.setTimeout(resolve, ms));
  const helpers = {
    norm: v =>
      String(v ?? '')
        .trim()
        .replace(/\s+/g, ' ')
        .toLowerCase(),
    text: e => (e?.innerText || e?.textContent || '').trim().replace(/\s+/g, ' '),
    pause: wait,
    until: async (ready, ms = 1500) => {
      for (let t = 0; t < ms && !ready(); t += 50) await wait(50);
      return !!ready();
    },
    // visible: laid out and not hidden. rendered: laid out at all, even under visibility:hidden.
    visible: e => e instanceof Element && !!e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden',
    rendered: e => !!e?.getClientRects().length,
    // shown: visible and bigger than the 1×1 box screen-reader-only text sits in (Avature keeps "This field is required" in one per field).
    shown: e => {
      const box = e instanceof Element && e.getBoundingClientRect();
      return !!box && (box.width > 1 || box.height > 1) && getComputedStyle(e).visibility !== 'hidden';
    },
    // The value a framework-controlled input reads back, then the input event its listeners wait for.
    typeText: (e, value) => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, value);
      e.dispatchEvent(new Event('input', {bubbles: true}));
    },
  };
  // A native adapter marks values the site filled in itself (Monee's resume parser); approved values may replace those.
  const siteFilled = e => !!e.hasAttribute?.('data-intern-site-filled');
  return {normalize, same, optionsFor, native, wait, helpers, siteFilled};
})();
