/* Choosing an approved option in the site's own widgets: Workday listboxes and prompts, react-select, plain lists. One run's set
   is made by runtime.js; commands() adds its options and choose commands once the run knows its site adapter. Loaded before runtime.js. */
globalThis.internPickers = ({live, changed, missed}) => {
  const {normalize, same, optionsFor, siteFilled, wait: pause} = globalThis.internShared;
  // Workday renders a dropdown's options only while it is open.
  async function listbox(e) {
    if (!e?.isConnected || !e.matches('button[aria-haspopup=listbox]')) return [];
    const items = () =>
      [...(document.getElementById(e.getAttribute('aria-controls'))?.querySelectorAll('[role=option]:not(#select-one)') || [])].filter(
        o => normalize(o.textContent) !== 'select one',
      );
    if (!items().length) e.click();
    for (let i = 0; i < 20 && !items().length; i++) await pause(100);
    return items();
  }
  const close = e => e.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
  // Workday prompts load their options from the server only after Enter. Results with a radio or checkbox are choices; categories have none.
  const prompt = e => e?.isConnected && e.matches('[data-uxi-widget-type=selectinput][data-uxi-multiselect-id]');
  const selections = e =>
    [
      ...(e
        .closest('[data-automation-id=multiselectInputContainer]')
        ?.querySelectorAll('[data-automation-id=selectedItem] [data-automation-id=promptOption]') || []),
    ].map(o => normalize(o.textContent));
  const choice = o => o.querySelector('input[type=radio],input[type=checkbox]');
  const optionText = o => (o.querySelector('[data-automation-id=promptOption]') || o).textContent.trim();
  const typeText = (e, text) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, text);
    e.dispatchEvent(new Event('input', {bubbles: true}));
  };
  // react-select (Greenhouse): a search input in a [data-value] container; the choice shows beside it and opens on a press.
  const reactSelect = e => e?.isConnected && e.matches('input[role=combobox]') && e.parentElement?.matches('[data-value]');
  const reactShown = e => (e.parentElement.parentElement.querySelector('[class*="-singleValue"]')?.textContent || '').trim();
  // The picked option can show abbreviated ("Singapore +65" shows "+65"); the scanner reads it back while that display stands.
  const noteChoice = (e, text) => {
    e.setAttribute('data-intern-chosen', text);
    e.setAttribute('data-intern-shown', reactShown(e));
  };
  const reactItems = e => [...(document.getElementById(e.getAttribute('aria-controls'))?.querySelectorAll('[role=option]') || [])];
  const press = e => {
    for (const type of ['mouseover', 'mousedown', 'mouseup', 'click'])
      e.dispatchEvent(new MouseEvent(type, {bubbles: true, cancelable: true, view: window}));
  };
  async function reactOptions(e, query) {
    press(e);
    for (let i = 0; i < 10 && !reactItems(e).length; i++) await pause(100);
    // A location search lists nothing until typed.
    if (!reactItems(e).length && query) {
      e.focus();
      typeText(e, query);
      for (let i = 0; i < 20 && !reactItems(e).length; i++) await pause(100);
    }
    return reactItems(e);
  }
  async function reactChoose(e, p) {
    const shown = reactShown(e);
    if ((same(e.getAttribute('data-intern-chosen'), p.value) && e.getAttribute('data-intern-shown') === shown) || same(shown, p.value))
      return false;
    if (shown && !p.replace) return false;
    const exact = optionsFor(await reactOptions(e, String(p.value)), p.value, o => o.textContent);
    if (exact.length !== 1) {
      typeText(e, '');
      e.blur();
      return false;
    }
    exact[0].click();
    changed();
    for (let i = 0; i < 10 && reactShown(e) === shown; i++) await pause(100);
    e.blur();
    if (reactShown(e) === shown) return false;
    noteChoice(e, exact[0].textContent.trim());
    return true;
  }
  const promptResults = e => {
    const id = CSS.escape(e.getAttribute('data-uxi-multiselect-id'));
    return [...document.querySelectorAll(`[data-uxi-popup-anchor="${id}"] [role=option],[data-associated-widget="${id}"] [role=option]`)];
  };
  async function search(e, query) {
    const results = () => promptResults(e);
    e.focus();
    typeText(e, query);
    const stale = new Set(results());
    for (const name of ['keydown', 'keypress', 'keyup'])
      e.dispatchEvent(new KeyboardEvent(name, {key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true, cancelable: true}));
    let fresh = [];
    for (let i = 0; i < 30 && !(fresh = results().filter(o => !stale.has(o))).length; i++) await pause(100);
    return unrelated(fresh, query) ? [] : fresh.filter(choice);
  }
  // A search that matches nothing can list the top of a long prompt instead (ASML's Field of Study showed "Accounting",
  // "Aeronautics"…): a page of results none of which shares a word with the query is that list, not a match.
  const unrelated = (found, query) => {
    const words = normalize(query)
      .split(/[^\p{L}\p{N}]+/u)
      .filter(w => w.length > 2);
    return found.length > 5 && !found.some(o => words.some(w => normalize(optionText(o)).includes(w)));
  };
  // With nothing to search for, an opened prompt lists its top level; each category (an entry without a radio) lists its own choices once opened.
  // ponytail: one level deep, within ~4.5 s for the bridge's 8 s limit; nested categories need a recursive walk.
  // Workday renders a long list only where it is scrolled to (Scoot's 85 fields of study showed 14): it is scrolled through, collecting.
  async function scrolled(e, keep, until) {
    const found = new Set(),
      box = promptResults(e)[0]?.closest('[data-automation-id=activeListContainer]');
    for (let stale = 0; stale < 4 && performance.now() < until && live();) {
      const before = found.size;
      promptResults(e)
        .filter(keep)
        .forEach(o => found.add(optionText(o)));
      stale = found.size === before ? stale + 1 : 0;
      if (!box || box.scrollHeight <= box.clientHeight) break;
      box.scrollTop += box.clientHeight * 0.8;
      await pause(60);
    }
    return [...found];
  }
  async function browse(e) {
    const open = async () => {
      close(e);
      await pause(150);
      e.click();
      for (let i = 0; i < 20 && !promptResults(e).length; i++) await pause(100);
      return promptResults(e);
    };
    const deadline = performance.now() + 4500,
      top = await open(),
      found = await scrolled(e, choice, deadline);
    for (const name of top.filter(o => !choice(o)).map(optionText)) {
      if (!live() || performance.now() > deadline) break;
      const category = (await open()).find(o => !choice(o) && optionText(o) === name);
      if (!category) continue;
      // Tencent's category row opens only from its inner node; a click on the row itself does nothing.
      const stale = new Set(promptResults(e));
      (category.querySelector('[data-automation-id=promptLeafNode]') || category).click();
      let inner = [];
      for (let i = 0; i < 20 && !(inner = promptResults(e).filter(o => !stale.has(o) && choice(o))).length; i++) await pause(100);
      if (inner.length) found.push(...(await scrolled(e, o => !stale.has(o) && choice(o), deadline)));
    }
    close(e);
    return [...new Set(found)];
  }
  // Restore the search text and close the results without choosing.
  const dismiss = (e, text) => {
    typeText(e, text);
    close(e);
  };
  async function pickOne(e, value) {
    const chosen = () => selections(e).some(s => same(s, value));
    const text = e.value,
      exact = optionsFor(await search(e, value), value, optionText);
    if (chosen()) return true; // Workday may select a lone result itself.
    if (exact.length !== 1) {
      dismiss(e, text);
      return false;
    }
    choice(exact[0]).click();
    changed();
    for (let i = 0; i < 10 && !chosen(); i++) await pause(100);
    return chosen();
  }
  // A prompt that already shows a selection is left to verification. A list answer ("Python, SQL") that is not itself an option
  // is picked a part at a time until the deadline; choose() calls again for the rest.
  async function pick(e, value, deadline = Infinity) {
    if (selections(e).some(s => same(s, value))) return false;
    const misses = missed.get(e) || new Set();
    missed.set(e, misses);
    if (!selections(e).length && !misses.has(value)) {
      if (await pickOne(e, value)) return true;
      misses.add(value);
    }
    const parts = value.split(/\s*[,;\n]\s*/).filter(Boolean);
    if (parts.length < 2) return false;
    let picked = false;
    for (const part of parts) {
      if (!live() || performance.now() > deadline) break;
      if (selections(e).some(s => same(s, part)) || misses.has(part)) continue;
      if (await pickOne(e, part)) picked = true;
      else misses.add(part);
    }
    return picked;
  }
  function commands({site, handles, config, policies, policyOf, report, tried}) {
    return {
      async options(selector, query, all = false) {
        const e = handles.get(selector);
        if (site?.custom?.(e)) return site.options(e, query);
        if (prompt(e)) {
          const text = e.value;
          if (!(query || text)) return browse(e);
          // Every choice, whatever the box holds (a search for an answer that found nothing, left there by choose).
          if (all) {
            typeText(e, '');
            const found = await browse(e);
            dismiss(e, text);
            return found;
          }
          // A long answer worded unlike every choice finds nothing ("Data Science and Analytics; Second Major"); its first words find
          // the choices it means. Two searches at most: one that finds nothing waits ~3 s, inside the bridge's 8 s limit.
          const words = String(query || text)
            .split(/[^\p{L}\p{N}]+/u)
            .filter(Boolean);
          for (const q of new Set([String(query || text), words.slice(0, 2).join(' ')].filter(Boolean))) {
            const found = await search(e, q);
            if (found.length) {
              dismiss(e, text);
              return found.map(optionText);
            }
          }
          dismiss(e, text);
          return [];
        }
        // A typeahead (Ashby's location) lists suggestions only for typed text: the approved answer, else what is already typed.
        if (e?.isConnected && e.matches('input[role=combobox],input[aria-haspopup=listbox]')) {
          const text = e.value;
          const items = () => [...(document.getElementById(e.getAttribute('aria-controls'))?.querySelectorAll('[role=option]') || [])];
          // A react-select dropdown (Greenhouse) lists every choice when pressed, so a wrong saved answer can't hide them.
          if (reactSelect(e)) {
            const found = (await reactOptions(e, query || text)).map(o => o.textContent.trim());
            typeText(e, '');
            e.blur();
            return found;
          }
          // A typeahead lists nothing until typed.
          if (!(query || text)) return [];
          e.focus();
          typeText(e, '');
          typeText(e, query || text);
          for (let i = 0; i < 20 && !items().length; i++) await pause(100);
          const found = items().map(o => o.textContent.trim());
          dismiss(e, text);
          return found;
        }
        const items = await listbox(e);
        if (items.length) close(e);
        return items.map(o => o.textContent.trim());
      },
      // The adapter fills Workday dropdowns only from profile guesses and cannot search prompts; select the approved options it left unset.
      // Stops starting new controls after 3.5 s to stay inside the bridge's 8 s command limit (a Workday prompt can take ~4 s) and says
      // there is more; a control that found no option is not tried again, so one unlisted answer never starves the dropdowns after it.
      async choose() {
        let chosen = 0,
          more = false;
        const deadline = performance.now() + 3500;
        for (const e of handles.values()) {
          if (!live()) break;
          if (performance.now() > deadline) {
            more = true;
            break;
          }
          const p = policies.get(e),
            shown = () => normalize(e.innerText || e.textContent);
          if (!p || p.omit || p.value == null || p.value === '' || !e.isConnected || tried.has(e)) continue;
          if (site?.custom?.(e)) {
            if (site.hold?.(e, policyOf)) continue;
            if (await site.choose(e, siteFilled(e) ? {...p, replace: true} : p)) {
              chosen++;
              e.removeAttribute('data-intern-site-filled');
            } else tried.add(e);
            continue;
          }
          if (prompt(e)) {
            if (await pick(e, String(p.value), deadline)) chosen++;
            else tried.add(e);
            continue;
          }
          if (reactSelect(e)) {
            if (await reactChoose(e, p)) chosen++;
            else tried.add(e);
            continue;
          }
          // A typeahead (Ashby's location) keeps text it was never given a pick for, and reads back the same either way. A direct fill
          // has no script to click its suggestion, so the one exact suggestion is picked here; suggestions with no exact one are asked
          // about, and a box that suggests nothing keeps its typed text. A pick still standing from an earlier fill is left alone.
          if (config.direct && !site && typeof p.value === 'string' && e.matches('input[role=combobox],input[aria-haspopup=listbox]')) {
            tried.add(e);
            if (e.value && e.getAttribute('data-intern-picked') === e.value) continue;
            const items = () => [...(document.getElementById(e.getAttribute('aria-controls'))?.querySelectorAll('[role=option]') || [])];
            e.focus();
            typeText(e, '');
            typeText(e, p.value);
            for (let i = 0; i < 20 && !items().length; i++) await pause(100);
            const exact = optionsFor(items(), p.value);
            // Ashby lists a place twice under one name (seen live: two "Singapore"); suggestions that read the same are one choice.
            if (new Set(exact.map(o => normalize(o.textContent))).size === 1) {
              exact[0].click();
              chosen++;
              changed();
              await pause(150);
              e.setAttribute('data-intern-picked', e.value);
            } else if (items().length) {
              close(e);
              report('answer', 'Choose the exact approved dropdown option manually.', p.key);
            }
            continue;
          }
          if (!e.matches('button[aria-haspopup=listbox]') || same(shown(), p.value)) continue;
          if (shown() && shown() !== 'select one' && !p.replace) continue;
          const exact = optionsFor(await listbox(e), p.value);
          if (exact.length !== 1) {
            close(e);
            tried.add(e);
            continue;
          }
          exact[0].click();
          chosen++;
          changed();
          for (let i = 0; i < 10 && !same(shown(), p.value); i++) await pause(100);
        }
        return {chosen, more};
      },
    };
  }
  return {close, prompt, selections, reactSelect, noteChoice, commands};
};
