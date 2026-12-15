/* Avature (Macquarie's recruitment.macquarie.com, Siemens' jobs.siemens.com): a server-rendered portal, one page per step. A job's
   "Apply now" opens ApplicationMethods, where the sign-in form sits beside "From Device": a new account starts with your résumé,
   which Avature reads before its Create account step (signed in, "Apply now" opens the form itself, ApplicationConfirmation;
   Siemens' "Complete application" reopens one already started, ContinueApplication). The account flow (accounts.js) signs in, or
   opens that upload for a login it has yet to use; fill:'direct' lets the runtime write approved values into the plain controls of
   each step. This file names the controls, marks the school and job rows, and picks options in the select2 lists whose choices the
   server sends as you type (school, field of study, skills, language, sub-source). It never chooses a value itself. */
(() => {
  (globalThis.internAdapters ||= []).push(R => {
    const {visible, text, norm, pause, until, typeText} = R;
    // The résumé upload a new account starts with, once "From Device" has opened it.
    const upload = () => {
      const form = document.getElementById('manualRegisterMethodsForm');
      return form && [...form.querySelectorAll('fieldset')].some(visible) ? form : null;
    };
    // Each later step is the page's one form with fields.
    const root = () =>
      upload() || [...document.querySelectorAll('main form')].find(f => visible(f) && f.querySelector('.fieldSpec')) || null;
    // The profile's wording for Avature's labels in the school and job rows (Macquarie's "Degree" is the field of study and its
    // "Degree type" the profile's degree; Siemens' rows say "Major" for the field of study, so their "Degree" is the degree).
    const WORDING = {
      'Place of education': 'School',
      Degree: 'Field of study',
      'Degree type': 'Education level',
      'Position title': 'Job title',
      'Is current position?': 'Is this your current employer?',
      'Is current study?': 'Currently attending',
    };
    const GROUPS = {'work experience': 'experience', education: 'education', 'education details': 'education'};
    // A label holds a screen-reader copy of the field's value ("Place of education * National University of Singapore").
    const labelOf = spec => {
      const label = spec.querySelector('label, legend')?.cloneNode(true);
      label?.querySelectorAll('.screenReaderVisibility').forEach(e => e.remove());
      return text(label);
    };

    // select2 (Avature's AutoCompleteField): the <select> holds only the picks; the list opens from the box beside it, and its
    // choices come from the server for what is typed (a school only once its region is chosen). Picked on mouseup, as select2 does.
    const selectOf = box => box.closest('.fieldSpec')?.querySelector('select.select2-hidden-accessible');
    const picks = s => [...s.selectedOptions].filter(o => o.value).map(o => o.text.trim());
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
        const found = R.optionsFor(await search(box, value), value, o => text(o))[0];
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

    return {
      id: 'avature',
      name: 'Avature',
      fill: 'direct',
      pattern: /^https:\/\/(?:recruitment\.macquarie\.com|jobs\.siemens\.com)\/[a-z]{2}_[A-Z]{2}\/[^/]+\/(?:JobDetail|Application\w*|ContinueApplication|Register|Success)[/?]/,
      open: 'a[href*="/ApplicationMethods?"], a[href*="/ApplicationConfirmation?"], a[href*="/ContinueApplication?"]',
      root,
      annotate() {
        const page = root();
        if (!page) return;
        // Uploads: the receipt is the file name Avature shows. A later step uploads the file as soon as it is chosen and lists it with
        // a Remove button; the résumé that starts an account shows its name and goes up with Continue.
        for (const file of page.querySelectorAll('input[type=file]')) {
          // Siemens keeps the input beside its .selectedFile name box, not in it.
          const slot = file.closest('.selectedFile, .tc_formField') || file.closest('.fieldContainer'),
            held = slot?.querySelector('.uploadedFile'),
            name = held || slot?.querySelector('#fileNameContainer, [id^="fileName-"]');
          if (file.id === 'resumeFile') file.setAttribute('data-intern-label', 'Resume *');
          // Signed in, Siemens offers the account's saved files beside the upload ("Upload a new file" or one of them): the upload
          // is the field, so the bot sends and proves the approved file.
          slot?.querySelector('select[id$="_oldFilesSelector"]')?.setAttribute('data-intern-skip', '');
          slot?.setAttribute('data-intern-upload', file.id);
          if (name && (held || file.files?.length)) {
            const copy = name.cloneNode(true);
            copy.querySelectorAll('button').forEach(b => b.remove());
            name.setAttribute('data-intern-receipt', copy.textContent.trim());
          } else name?.removeAttribute('data-intern-receipt');
        }
        if (upload()) return;
        // The last step's Next sends the application, whatever it says (Siemens' "Continue" under "Final confirmation for application
        // submission"): the run stops for your review there.
        if (document.querySelector('ul.list--steps > li:last-child.list__item--current'))
          page.querySelector('button.nextButton')?.setAttribute('data-intern-action', 'submit');
        // Register (Siemens) ends in the new account's email and password boxes: the account flow fills those with the 1Password login.
        if (page.querySelector('input[type=password]'))
          page.querySelectorAll('input[type=password], input[type=email]').forEach(e => e.setAttribute('data-intern-skip', ''));
        // ponytail: one school and one job row, the ones Avature shows (the profile's first); add rows when a form needs more.
        for (const content of page.querySelectorAll('.datasetcontent')) {
          const group = GROUPS[text(content.closest('fieldset.Section')?.querySelector('legend')).toLowerCase()];
          if (!group) continue;
          content.setAttribute('data-intern-group', group);
          for (const row of content.querySelectorAll('fieldset.datasetField__row:not(.datasetField__row--sample)'))
            row.setAttribute('data-intern-row', '');
        }
        for (const spec of page.querySelectorAll('.fieldSpec')) {
          if (!visible(spec)) continue;
          const label = labelOf(spec),
            name = label.replace(/\s*\*$/, ''),
            star = label.endsWith('*') ? ' *' : '',
            major = [...(spec.closest('[data-intern-row]')?.querySelectorAll('.fieldSpec') || [])].some(
              s => labelOf(s).replace(/\s*\*$/, '') === 'Major',
            ),
            word = name === 'Degree' && major ? '' : WORDING[name],
            own = spec.closest('[data-intern-group]') && word ? word + star : label;
          const select = spec.querySelector('select.select2-hidden-accessible'),
            box = spec.querySelector('.select2-selection[role=combobox]');
          if (select && box) {
            select.setAttribute('data-intern-skip', '');
            box.setAttribute('data-intern-kind', 'combobox');
            box.setAttribute('data-intern-label', own);
            box.setAttribute('data-intern-value', picks(select).join(', '));
          } else if (own !== label) spec.querySelectorAll('input, select').forEach(e => e.setAttribute('data-intern-label', own));
        }
      },
      custom: e => !!e?.matches?.('.select2-selection[role=combobox]') && !!selectOf(e),
      choose,
      options: list,
      async script({setMessage}) {
        // Proposes the step's Next (never its Previous or Siemens' "Save as draft"), or the last step's Submit: the runtime records it,
        // and only the desktop clicks it after verifying every field.
        const buttons = [
          ...(root()?.querySelectorAll(
            'button[type=submit]:not(.previousButton, .redirectUrlButton, .partialSaveButton),input[type=submit]',
          ) || []),
        ].filter(visible);
        if (buttons.length === 1) R.call(buttons[0], 'click', []);
        else setMessage('complete-manually');
      },
    };
  });
})();
