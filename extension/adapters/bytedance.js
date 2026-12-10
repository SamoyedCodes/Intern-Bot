/* ByteDance (jobs.bytedance.com): the application form joinbytedance.com's "Apply to this job" opens, at /<lang>/resume/<id>/apply
   once you are signed in (accounts.js reads its sign-in). One page of "formily" items, each a label beside its control.
   fill:'direct' lets the runtime write approved values into the plain inputs; this file names the controls (their own labels are
   not tied to them), picks options in the site's dropdowns and marks the education row, résumé slot and privacy box.
   It never chooses a value itself. Submit is only proposed; the desktop clicks it after verifying every field. */
(() => {
  let rendered = false; // Per page, across the runtime's restarts.
  const wording = new Map(); // "2025-08" as the picker shows it → the approved wording it was typed from ("August 2025").
  (globalThis.internAdapters ||= []).push(R => {
    const {norm, text, pause, until, rendered, typeText} = R;
    const digits = v => String(v ?? '').replace(/\D/g, '');
    const press = e => {
      for (const type of ['mousedown', 'mouseup', 'click'])
        e.dispatchEvent(new MouseEvent(type, {bubbles: true, cancelable: true, view: window}));
    };

    // Dropdown: a .ud__select__selector box around a search input[role=combobox]; its list opens in a .ud__select__dropdown appended to
    // the body, one at a time. A pick shows in the box, not in the input: as text, or as one tag per pick where several are allowed.
    const dropdown = e => !!e?.matches?.('.ud__select__selector input[role=combobox]');
    const box = e => e.closest('.ud__select__selector');
    const shown = e =>
      [...box(e).querySelectorAll('.ud__select__selector__selectItem, .ud__select__selector__tag .ud__tag__content')]
        .map(text)
        .filter(Boolean)
        .join(', ');
    const items = () =>
      [...document.querySelectorAll('.ud__select__dropdown:not(.ud__select__dropdown-hidden) .ud__select__list__item')].filter(rendered);
    const open = async e => {
      if (!items().length) press(box(e));
      return until(() => items().length, 1200);
    };
    const close = async e => {
      e.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', keyCode: 27, bubbles: true}));
      if (!(await until(() => !items().length, 400))) press(document.body);
      e.blur();
    };
    // The calling-code list reads "+65 （Singapore）" and shows a pick as "+65"; the approved answer is "Singapore (+65)" or "+65".
    const code = e => e.getAttribute('data-intern-kind') === 'tel';
    const callingCode = v => (String(v).match(/\+\d+/) || [''])[0];
    const fits = (e, option, value) =>
      code(e) ? callingCode(option) === callingCode(value) || digits(option) === digits(value) : norm(option) === norm(value);
    async function pick(e, p) {
      const have = shown(e);
      if (fits(e, have, p.value) || (have && !p.replace && !code(e))) return false; // Never replace a choice it did not make; the calling code always holds a default.
      if (!(await open(e))) return false;
      const option = () => items().find(o => fits(e, text(o), p.value));
      // A long list is drawn a screenful at a time; typing the answer into a searchable one brings its option into view.
      if (!option() && !e.readOnly) {
        typeText(e, code(e) ? digits(callingCode(p.value) || p.value) : String(p.value));
        await pause(300);
        await until(option, 1500);
      }
      if (!option()) {
        if (!e.readOnly) typeText(e, '');
        await close(e);
        return false;
      }
      press(option());
      const done = await until(() => fits(e, shown(e), p.value), 1000);
      if (items().length) await close(e); // A multiple-choice list stays open after a pick.
      return done;
    }
    async function choices(e) {
      if (!(await open(e))) return [];
      const seen = items().map(text);
      await close(e);
      return seen;
    }

    // Start & end date: two inputs over a month picker that takes "YYYY-MM" typed and entered. A value only written into the box shows
    // there but is never registered (seen live: Submit answered "Start & end date is required").
    const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
    const month = v => {
      const s = String(v ?? '').trim(),
        iso = s.match(/^(\d{4})-(\d{1,2})(?:-\d{1,2})?$/),
        named = s.match(/^([A-Za-z]{3})[a-z]*\.? (\d{4})$/);
      if (iso) return `${iso[1]}-${iso[2].padStart(2, '0')}`;
      const index = named ? MONTHS.indexOf(named[1].toLowerCase()) : -1;
      return index < 0 ? '' : `${named[2]}-${String(index + 1).padStart(2, '0')}`;
    };
    const dated = e => !!e?.matches?.('.throne-biz-date-range-picker-wrapper input');
    async function setMonth(e, p) {
      const want = month(p.value);
      if (!want || e.value === want || (e.value && !p.replace)) return false;
      e.focus();
      press(e);
      await pause(300);
      typeText(e, want);
      await pause(200);
      for (const type of ['keydown', 'keypress', 'keyup'])
        e.dispatchEvent(new KeyboardEvent(type, {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true}));
      await until(() => !document.querySelector('.throne-biz-date-range-picker-panel'), 800);
      e.blur();
      if (e.value !== want) return false;
      wording.set(want, String(p.value));
      return true;
    }

    // A long question is drawn cut short with its full wording in a tooltip, without a <label>; the item's own name holds all of it.
    const label = item =>
      (text(item.querySelector(':scope > .ud-formily-item-label label')) ||
        item.getAttribute('data-form-field-i18n-name').trim().replace(/\s+/g, ' ')) +
      (item.querySelector(':scope > .ud-formily-item-label .ud-formily-item-asterisk') ? ' *' : '');
    // The form's own names for what the profile calls something else.
    const NAMES = {school: 'School', mobile: 'Phone number'};

    return {
      id: 'bytedance',
      name: 'ByteDance',
      fill: 'direct',
      pattern: /^https:\/\/jobs\.bytedance\.com\/(?:[a-z-]+\/)?resume\/\d+\/apply/,
      selector: '.ud-formily-item',
      section: () => 'Application form',
      async annotate() {
        // Sections keep arriving after the first items (the survey's dropdowns last), so a page's first scan waits until the count has held.
        if (!rendered) {
          let count = -1,
            since = 0;
          await until(() => {
            const n = document.querySelectorAll('.ud-formily-item').length;
            if (n !== count) {
              count = n;
              since = performance.now();
            }
            return performance.now() - since > 700;
          }, 6000);
          rendered = true;
        }
        // data-intern-* attributes are read by core/automation/scan.js and runtime.js; the site renders nothing from them.
        for (const item of document.querySelectorAll('.ud-formily-item[data-form-field-i18n-name]')) {
          const name = item.getAttribute('data-form-field-name'),
            asked = NAMES[name] ? NAMES[name] + (label(item).endsWith('*') ? ' *' : '') : label(item);
          const selects = [...item.querySelectorAll('.ud__select__selector input[role=combobox]')];
          for (const e of item.querySelectorAll('input:not([type=file]):not([type=checkbox]), textarea')) {
            if (dropdown(e)) {
              // Mobile's item holds a calling-code dropdown beside the number.
              const calling = name === 'mobile';
              e.setAttribute('data-intern-kind', calling ? 'tel' : 'combobox');
              e.setAttribute('data-intern-label', calling ? 'Country phone code' : asked);
              e.setAttribute('data-intern-value', shown(e));
            } else if (e.closest('.throne-biz-date-range-picker-wrapper')) {
              const [start] = item.querySelectorAll('.throne-biz-date-range-picker-wrapper input');
              e.setAttribute('data-intern-label', (e === start ? 'Start date' : 'End date') + (asked.endsWith('*') ? ' *' : ''));
              // Read back in the wording it was approved in, else as "August 2025".
              const [y, m] = e.value.split('-');
              e.setAttribute(
                'data-intern-value',
                wording.get(e.value) ?? (month(e.value) ? `${new Date(y, m - 1).toLocaleString('en', {month: 'long'})} ${y}` : e.value),
              );
            } else {
              e.setAttribute('data-intern-label', asked);
              if (name === 'mobile') {
                e.setAttribute('data-intern-kind', 'tel');
                if (selects.length) e.setAttribute('data-intern-split-phone', '');
              }
            }
          }
        }
        // Each education card is one row of the profile's education.
        const education = document.getElementById('formily-item-education_list');
        if (education) {
          education.setAttribute('data-intern-group', 'education');
          education.querySelectorAll('[class*="apply-form-array-card-content"]').forEach(r => r.setAttribute('data-intern-row', ''));
        }
        const resume = document.querySelector('[data-test=uploadResume]');
        if (resume) {
          resume.setAttribute('data-intern-upload', 'Resume');
          resume.querySelector('input[type=file]')?.setAttribute('data-intern-label', 'Resume *');
          // A received file shows as its name ("Last updated: …" beneath), also for the résumé your account already holds.
          const row = resume.querySelector('.uploadFile-loadedFilename');
          if (row) row.setAttribute('data-intern-receipt', row.getAttribute('title') || text(row));
        }
        // The privacy box sits in the page's footer, outside the form: it is asked as a required yes/no question.
        const privacy = document.querySelector('.resumeEdit-privacyArea');
        const tick = privacy?.querySelector('input[type=checkbox]');
        if (tick) {
          privacy.setAttribute('data-intern-root', '');
          tick.setAttribute('data-intern-kind', 'checkbox');
          tick.setAttribute('data-intern-label', text(privacy) + ' *');
        }
      },
      custom: e => dropdown(e) || dated(e),
      choose: (e, p) => (dated(e) ? setMonth(e, p) : pick(e, p)),
      options: e => (dropdown(e) ? choices(e) : []),
      async script({setMessage}) {
        const submit = [...document.querySelectorAll('button[data-test=applyResumeBtn]')].find(rendered);
        if (submit) R.call(submit, 'click', []);
        else setMessage('complete-manually');
      },
    };
  });
})();
