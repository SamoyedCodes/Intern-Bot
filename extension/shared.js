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
  // select2 lists (Avature, Yello): the <select> holds only the picks; the list opens from the box beside it, and its choices come
  // from the server for what is typed. Picked on mouseup, as select2 does. selectOf(box) is the <select> behind a .select2-selection box.
  helpers.select2 = selectOf => {
    const {text, norm, pause, until, typeText} = helpers;
    const picks = s => {
      const own = [...s.selectedOptions].filter(o => o.value).map(o => o.text.trim());
      if (own.every(Boolean)) return own;
      // Yello adds a pick from the server as an <option> with no text; the box beside the <select> shows its name.
      const shown = s.nextElementSibling?.querySelectorAll(
        '.select2-selection__choice, .select2-selection--single .select2-selection__rendered',
      );
      return [...(shown || [])]
        .map(e => {
          const copy = e.cloneNode(true);
          copy.querySelectorAll('.select2-selection__choice__remove, .select2-selection__clear').forEach(x => x.remove());
          return text(copy);
        })
        .filter(Boolean);
    };
    const press = (e, type) => e.dispatchEvent(new MouseEvent(type, {bubbles: true, cancelable: true}));
    const isOpen = () => !!document.querySelector('.select2-container--open');
    const results = () => [
      ...document.querySelectorAll(
        '.select2-container--open .select2-results__option[aria-selected]:not(.loading-results):not([aria-disabled=true])',
      ),
    ];
    async function closeList() {
      if (isOpen()) press(document.body, 'mousedown');
      await until(() => !isOpen(), 500);
    }
    async function search(box, query) {
      await closeList();
      let field = box.querySelector('.select2-search__field'); // A list of several picks searches in its box.
      if (!field) {
        press(box, 'mousedown');
        if (!(await until(isOpen, 1000))) return [];
        field = document.querySelector('.select2-container--open .select2-dropdown .select2-search__field');
      }
      if (!field) return [];
      field.focus();
      typeText(field, query);
      // Done once the list has stopped changing for 300 ms with choices or a message in it: a long list keeps a "Loading more
      // results…" row for its next page, so that row alone doesn't mean it is still searching.
      const listing = () => document.querySelector('.select2-container--open .select2-results__options')?.innerHTML ?? '';
      let last = null,
        since = performance.now();
      for (const end = performance.now() + 3000; performance.now() < end;) {
        await pause(100);
        if (listing() !== last) {
          last = listing();
          since = performance.now();
        } else if (
          performance.now() - since >= 300 &&
          (results().length || document.querySelector('.select2-container--open .select2-results__message'))
        )
          break;
      }
      return results();
    }
    const parts = (s, value) =>
      s.multiple
        ? String(value)
            .split(/\s*[,;\n]\s*/)
            .filter(Boolean)
        : [String(value)];
    async function choose(box, p) {
      const s = selectOf(box);
      if (picks(s).length && !s.multiple && !p.replace) return false; // Never replace a choice it did not make.
      let changed = false;
      for (const value of parts(s, p.value)) {
        if (picks(s).some(h => norm(h) === norm(value))) continue;
        const found = optionsFor(await search(box, value), value, o => text(o))[0];
        if (!found) continue; // Listed later with its question (Avature has no plain "SQL").
        const name = text(found);
        press(found, 'mouseup');
        changed = (await until(() => picks(s).some(h => norm(h) === norm(name)), 1500)) || changed;
      }
      await closeList();
      return changed;
    }
    // Choices for the first part of the answer the list doesn't hold: its own, then its first two words' (Avature lists "Data Science
    // and Business Analytics", not "Data Science & Analytics"), then the list's first page. Two searches fit the bridge's 8 s.
    async function list(box, query) {
      const s = selectOf(box),
        part = parts(s, query || '').find(v => !picks(s).some(h => norm(h) === norm(v))) || '',
        words = part.split(/[^\p{L}\p{N}]+/u).filter(Boolean);
      for (const q of new Set([part, words.slice(0, 2).join(' ') || '', ''])) {
        const found = (await search(box, q)).map(text);
        if (found.length) {
          await closeList();
          return found;
        }
      }
      await closeList();
      return [];
    }
    return {picks, choose, list};
  };
  // A native adapter marks values the site filled in itself (Monee's resume parser); approved values may replace those.
  const siteFilled = e => !!e.hasAttribute?.('data-intern-site-filled');
  return {normalize, same, optionsFor, native, wait, helpers, siteFilled};
})();
