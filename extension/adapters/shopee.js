/* Shopee (careers.shopee.sg): the form a posting's "Apply now" opens at /apply?id=…, on the same Sea Group ATS as Monee
   (ats.workatsea.com) but in Shopee's own Vue components. One application spans five <form>s (personal details, one per school,
   one per job, skills, other), so root() names their container. fill:'direct' lets the runtime write approved values into the plain
   inputs; this file names the controls (their labels' for= matches nothing), picks options in the site's selects and month and date
   pickers, marks rows, uploads and the Terms box, and holds other fills while the site fills the form from the résumé, as Monee
   does. It never chooses a value itself. Submit is only proposed; the desktop clicks it after verifying every field. */
(() => {
  // Per page, across the runtime's restarts: the site rewrites the form from the uploaded résumé, so fills wait for that.
  const parse = {before: null, resumeInput: null, approved: false, doneAt: 0, marked: false};
  // The profile's school and job counts; rows the parser didn't make are added after it has finished, once per count.
  const rows = {wanted: null, clickedAt: {}, parsed: {}};
  let policyOf = null; // The runtime's, from hold() and busy(): the availability range is picked from both its approved dates at once.
  (globalThis.internAdapters ||= []).push(R => {
    const {norm, text, pause, until, typeText, visible} = R;
    const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const root = () => document.querySelector('.apply-form');
    // The profile's wording for Shopee's labels; any other label is asked once and kept as an approved answer.
    const WORDING = {
      'Course of Study': 'Field of study',
      'Cumulative Grade Point Average (CGPA)': 'GPA',
      'Previous / Current Company': 'Company',
      'Previous / Current Designation': 'Job title',
      'Current Location': 'Country',
      'Website URL': 'Website',
    };
    // A label reads "First Name*"; the résumé's goes on to describe the parse after its star.
    const labelOf = item => text(item?.querySelector(':scope > .shopee-form-item__label'));
    const nameOf = item => labelOf(item).replace(/\*.*$/s, '').trim();
    const star = item => (labelOf(item).includes('*') ? ' *' : '');
    // Calling codes read "Singapore +65" here and "Singapore (+65)" in the profile.
    const shown = t => String(t).replace(/ (\+\d+)$/, ' ($1)');
    const search = value => String(value).replace(/ \(\+\d+\)$/, '');
    const press = e => {
      for (const type of ['mousedown', 'mouseup', 'click']) e.dispatchEvent(new MouseEvent(type, {bubbles: true, cancelable: true}));
    };
    // A click outside closes any open list or picker (Escape does not).
    const dismiss = () => press(document.body);

    // Select: a .shopee-select (or .shopee-virtual-select) box whose list opens in a popper inside it, with a filter input where the
    // list is long. A pick shows in the box as text, or as one tag per pick where several are allowed (Skills, the channel question).
    const popper = s => s.querySelector('.shopee-popper');
    const isOpen = s => !!popper(s) && visible(popper(s));
    const filter = s => popper(s)?.querySelector('.shopee-select__filter input');
    const choices = s => [...(popper(s)?.querySelectorAll('.shopee-option') || [])].filter(visible);
    const tags = s => [...s.querySelectorAll('.shopee-selector--tag')];
    // The calling-code box shows only "+65"; the option picked here is remembered while that display stands.
    function picked(s) {
      if (tags(s).length) return tags(s).map(t => text(t.querySelector('.text'))).join(', ');
      const box = text(s.querySelector('.shopee-selector__inner:not(.placeholder)'));
      return box && s.getAttribute('data-intern-shown') === box ? s.getAttribute('data-intern-chosen') : box;
    }
    const open = async s => {
      if (!isOpen(s)) s.querySelector('.shopee-selector').click();
      return until(() => isOpen(s), 1000);
    };
    const close = async s => {
      if (filter(s)?.value) typeText(filter(s), '');
      if (isOpen(s)) s.querySelector('.shopee-selector').click();
      await until(() => !isOpen(s), 500);
    };
    async function find(s, value) {
      const exact = () => R.optionsFor(choices(s), value, o => shown(text(o)))[0];
      if (filter(s)) {
        typeText(filter(s), search(value)); // The filter matches any part of a name: the whole answer finds it in a list of thousands.
        await pause(150);
        if (await until(exact, 800)) return exact();
        typeText(filter(s), ''); // Some lists search other text than the label they show.
        await pause(150);
      }
      return exact();
    }
    async function pickOptions(s, p) {
      const have = picked(s);
      const split = v =>
        String(v)
          .split(/[,;\n]/)
          .map(x => x.trim())
          .filter(Boolean);
      // Never replace a choice it did not make; verification reports the conflict instead.
      if (have && (norm(have) === norm(p.value) || !p.replace)) return false;
      if (!(await open(s))) return false;
      const many = tags(s).length > 0 || choices(s).some(o => o.classList.contains('multiple'));
      const wanted = many ? split(p.value) : [String(p.value)];
      let changed = false,
        missed = false;
      // Replacing tags the parser added: remove those the approved answer doesn't list.
      for (const tag of many ? tags(s) : [])
        if (!wanted.some(w => norm(w) === norm(text(tag.querySelector('.text'))))) {
          tag.querySelector('.delete-icon')?.click();
          changed = true;
          await pause(100);
        }
      const now = () => (many ? split(picked(s)) : [picked(s)]).map(norm);
      for (const value of wanted.filter(v => !now().includes(norm(v)))) {
        if (!(await open(s))) break;
        const choice = await find(s, value);
        if (!choice) {
          missed = true;
          break;
        }
        const label = shown(text(choice));
        choice.click();
        if (!many && (await until(() => text(s.querySelector('.shopee-selector__inner:not(.placeholder)')), 1000))) {
          s.setAttribute('data-intern-chosen', label);
          s.setAttribute('data-intern-shown', text(s.querySelector('.shopee-selector__inner')));
        }
        changed = (await until(() => now().includes(norm(many ? text(choice) : label)), 1000)) || changed;
      }
      if (many || missed) await close(s); // A list of several picks stays open after one.
      return changed;
    }
    async function listChoices(s, query) {
      if (!(await open(s))) return [];
      // The profile's wording, then its first word, then everything: a question always offers the form's real choices.
      for (const q of query && filter(s) ? [search(query), String(query).split(/\s+/)[0], ''] : []) {
        typeText(filter(s), q);
        await pause(150);
        // "Others" is listed whatever is searched.
        if (await until(() => choices(s).some(o => norm(text(o)) !== 'others'), 400)) break;
      }
      // ponytail: a long list draws one screenful (~30 names) until it is searched; the question's own wording searches it.
      const seen = [...new Set(choices(s).map(o => shown(text(o))))];
      await close(s);
      return seen;
    }

    // Month picker (Course and Work Period): shows "08/2025", read as YYYY-MM like <input type=month>. Its popper moves to the body
    // when open: a year header with arrows [previous year, previous month, next month, next year] over a table of month names.
    const box = picker => text(picker.querySelector('.shopee-selector__inner:not(.placeholder)'));
    const pickerMonth = picker => (m => (m ? `${m[2]}-${m[1]}` : ''))(box(picker).match(/^(\d{2})\/(\d{4})$/));
    const calendar = () => [...document.querySelectorAll('.shopee-date-picker__picker')].find(visible);
    const header = panel =>
      [...panel.querySelectorAll(':scope > .shopee-picker-header > .shopee-picker-header__label')].filter(visible).map(text);
    const arrows = panel => [...panel.querySelectorAll(':scope > .shopee-picker-header > .shopee-picker-header__icon')];
    async function pickMonth(picker, p) {
      const want = String(p.value).match(/^(\d{4})-(\d{2})$/),
        have = pickerMonth(picker);
      if (!want || have === p.value || (have && !p.replace)) return false;
      dismiss();
      await until(() => !calendar(), 500);
      picker.querySelector('.shopee-selector').click();
      if (!(await until(() => calendar()?.querySelector('.shopee-month-table')))) return false;
      const panel = calendar().querySelector('.shopee-date-picker-panel__date'),
        year = () => Number(header(panel).find(t => /^\d{4}$/.test(t)));
      for (let i = 0; i < 100 && year() !== Number(want[1]); i++) {
        const before = year();
        arrows(panel)[before > Number(want[1]) ? 0 : 3].click();
        if (!(await until(() => year() !== before, 500))) break;
      }
      const month = [...panel.querySelectorAll('.shopee-month-table__col')].find(c => text(c) === MONTHS[Number(want[2]) - 1]);
      const ok = year() === Number(want[1]) && month && !month.classList.contains('disabled');
      if (ok) month.click();
      const done = ok && (await until(() => pickerMonth(picker) === p.value));
      dismiss(); // A start month opens the end month's picker.
      return done;
    }

    // Availability Period: one box over a two-month calendar, showing "05/01/2027 – 30/06/2027". Its start and end are two questions,
    // marked on the box's icon and its text; a pick for either sets both, from their approved dates, start day then end day.
    const range = picker =>
      (m => (m ? [`${m[3]}-${m[2]}-${m[1]}`, `${m[6]}-${m[5]}-${m[4]}`] : ['', '']))(
        box(picker).match(/^(\d{2})\/(\d{2})\/(\d{4})\s*[–-]\s*(\d{2})\/(\d{2})\/(\d{4})$/),
      );
    const halves = picker => [picker.querySelector('.shopee-selector__prefix'), picker.querySelector('.shopee-selector__inner')];
    async function pickDay(iso) {
      const [y, m, d] = iso.split('-').map(Number);
      const panels = () => [...(calendar()?.querySelectorAll('.shopee-date-picker-panel__date') || [])];
      const at = panel => (([name, year]) => [Number(year), MONTHS.indexOf(String(name).slice(0, 3)) + 1])(header(panel));
      const showing = () => panels().find(panel => at(panel).join() === [y, m].join());
      for (let i = 0; i < 300 && panels().length && !showing(); i++) {
        const last = panels().at(-1),
          [py, pm] = at(last),
          before = at(last).join();
        arrows(last)[py !== y ? (py > y ? 0 : 3) : pm > m ? 1 : 2].click();
        if (!(await until(() => at(panels().at(-1)).join() !== before, 500))) return false;
      }
      const cell = [...(showing()?.querySelectorAll('.shopee-date-table__cell.normal') || [])].find(
        c => Number(text(c)) === d && !c.classList.contains('disabled'),
      );
      if (!cell) return false;
      cell.click();
      return true;
    }
    async function pickRange(e) {
      const picker = e.closest('.shopee-date-picker'),
        want = halves(picker).map(h => policyOf?.(h)),
        dates = want.map(p => String(p?.value ?? '').match(/^\d{4}-\d{2}-\d{2}$/)?.[0]),
        have = range(picker);
      if (want.some(p => !p || p.omit) || !dates.every(Boolean) || dates[1] < dates[0] || have.join() === dates.join()) return false;
      if (have[0] && !want.every(p => p.replace)) return false;
      dismiss();
      await until(() => !calendar(), 500);
      picker.querySelector('.shopee-selector').click();
      if (!(await until(() => calendar()?.querySelector('.shopee-date-table')))) return false;
      const done = (await pickDay(dates[0])) && (await pickDay(dates[1])) && (await until(() => range(picker).join() === dates.join()));
      if (calendar()) dismiss();
      return done;
    }

    // Terms box: a .reat div that a click toggles to "reat active"; it is read as a checkbox.
    const terms = () => root()?.querySelector('.clause .reat');
    async function tick(e, p) {
      const want = p.value === true || p.value === 'true';
      if (e.classList.contains('active') === want) return false;
      e.click();
      return until(() => e.classList.contains('active') === want, 1000);
    }

    // Résumé parsing: once the approved résumé is uploaded, the site fills the form from it. Other fills wait until it has finished
    // (plus a moment for its writes); then what changed since before the upload is marked as the site's, which approved values may
    // replace. Anything already in the form before the upload stays the user's.
    const resumeWrapper = () => root()?.querySelector('.upload-parse-wrapper[sourcetype="1"]');
    const controls = () => [...(root()?.querySelectorAll('[data-intern-kind], input.shopee-input__input') || [])];
    const current = e =>
      e.matches('.shopee-select')
        ? picked(e)
        : e.matches('.shopee-date-picker')
          ? pickerMonth(e)
          : e.matches('.shopee-selector__prefix, .shopee-selector__inner')
            ? range(e.closest('.shopee-date-picker')).join()
            : e.matches('.reat')
              ? String(e.classList.contains('active'))
              : e.value;
    function released(policies) {
      policyOf = policies;
      const p = parse.resumeInput && policies(parse.resumeInput);
      if (p && p.value != null && !p.omit) parse.approved = true;
      if (!parse.approved) return true;
      if (!resumeWrapper()?.querySelector('.upload-success-wrapper') || resumeWrapper().querySelector('.uploading-content')) return false;
      parse.doneAt ||= performance.now();
      if (performance.now() - parse.doneAt < 1500) return false;
      if (!parse.marked) {
        parse.marked = true;
        for (const e of controls()) if (current(e) !== (parse.before?.get(e) ?? '')) e.setAttribute('data-intern-site-filled', '');
      }
      return true;
    }

    return {
      id: 'shopee',
      name: 'Shopee',
      fill: 'direct',
      pattern: /^https:\/\/careers\.shopee\.sg\/(job-detail\/|apply\?)/,
      open: '.job-header-apply button.btn',
      root,
      // One page whose headings differ with how it was reached (the posting's title lingers after "Apply now"): one section.
      // The posting has no heading, so it stays unnamed and the desktop waits for it to render, as for any blank page.
      section: () => (root() ? 'Application form' : ''),
      annotate() {
        // data-intern-* attributes are read by core/automation/scan.js; the site renders nothing from them.
        const mark = (e, name, value) => {
          if (e && value != null) e.setAttribute('data-intern-' + name, value);
        };
        const form = root();
        if (!form) return;
        for (const group of parse.marked && rows.wanted ? ['education', 'experience'] : []) {
          const forms = form.querySelectorAll(group === 'education' ? 'form.education-form' : 'form.work-form'),
            add = form.querySelector(group === 'education' ? '.add-education-button' : '.add-work-button');
          if (forms.length < rows.wanted[group] && add && rows.clickedAt[group] !== forms.length) {
            rows.parsed[group] ??= forms.length;
            rows.clickedAt[group] = forms.length;
            add.click();
          }
          // An added row is ours, but the site may prefill it from the résumé, so whatever it holds counts as the site's.
          [...forms]
            .slice(rows.parsed[group] ?? forms.length)
            .forEach(f =>
              f
                .querySelectorAll('.shopee-select, .shopee-date-picker, input.shopee-input__input')
                .forEach(e => e.setAttribute('data-intern-site-filled', '')),
            );
        }
        // Each job sits in its own wrapper, so a group is the box around all of its rows.
        for (const [selector, group] of [
          ['form.education-form', 'education'],
          ['form.work-form', 'experience'],
        ]) {
          const all = [...form.querySelectorAll(selector)];
          let around = all[0]?.parentElement;
          while (around && !all.every(f => around.contains(f))) around = around.parentElement;
          mark(around, 'group', group);
          all.forEach(f => f.setAttribute('data-intern-row', ''));
        }
        const items = [...form.querySelectorAll('.shopee-form-item')];
        items.forEach((item, index) => {
          const name = nameOf(item),
            label = (WORDING[name] || name) + star(item);
          for (const s of item.querySelectorAll('.shopee-select')) {
            mark(s, 'kind', 'combobox');
            mark(s, 'label', name === 'Contact Number' ? 'Country phone code *' : label);
            mark(s, 'value', picked(s));
          }
          const pickers = [...item.querySelectorAll('.shopee-date-picker')];
          if (/^Availability Period/.test(name))
            pickers.slice(0, 1).forEach(picker =>
              halves(picker).forEach((h, i) => {
                mark(h, 'kind', 'text');
                mark(h, 'label', ['Availability start date', 'Availability end date'][i]);
                mark(h, 'value', range(picker)[i]);
              }),
            );
          else
            pickers.forEach((picker, i) => {
              mark(picker, 'kind', 'month');
              mark(picker, 'label', ['Start date', 'End date'][i] + star(item));
              mark(picker, 'value', pickerMonth(picker));
            });
          for (const e of item.querySelectorAll('input.shopee-input__input'))
            if (!e.closest('.shopee-select, .shopee-popper'))
              // An unlabelled box under School or Course of Study takes a name the list lacks, once "Others" is picked.
              mark(
                e,
                'label',
                name === 'Contact Number' ? 'Phone number *' : name ? label : `${nameOf(items[index - 1]) || 'Other'} (please specify)`,
              );
          for (const e of item.querySelectorAll('input[type=file]'))
            mark(e, 'label', e.closest('.upload-parse-wrapper[sourcetype="1"]') ? 'Resume *' : name || 'Supporting documents');
        });
        const box = terms();
        if (box) {
          mark(box, 'kind', 'checkbox');
          mark(box, 'label', text(box.closest('.clause').querySelector('.text')));
          box.setAttribute('aria-checked', String(box.classList.contains('active')));
        }
        parse.before ??= new Map(controls().map(e => [e, current(e)]));
        parse.resumeInput = resumeWrapper()?.querySelector('input[type=file]') || parse.resumeInput;
        // An upload counts once the site shows its file; the runtime binds the file digest to that receipt.
        const schools = [...form.querySelectorAll('form.education-form')];
        for (const wrapper of form.querySelectorAll('.upload-parse-wrapper')) {
          const school = schools.indexOf(wrapper.closest('form.education-form'));
          const slot = wrapper.matches('[sourcetype="1"]') ? 'Resume' : school < 0 ? 'Supporting documents' : `Transcript ${school}`;
          mark(wrapper, 'upload', slot);
          const done = wrapper.querySelector('.upload-success-wrapper .uploaded-content');
          if (done) done.setAttribute('data-intern-receipt', text(done.querySelector('.file-desc')));
        }
      },
      // Only the résumé goes up first: the site rewrites the form from it.
      hold: (e, policies) => e !== resumeWrapper()?.querySelector('input[type=file]') && !released(policies),
      busy: policies => !!root()?.querySelector('.uploading-content') || !released(policies),
      custom: e =>
        !!e?.matches?.('.shopee-select, .shopee-date-picker, .reat') ||
        !!(e?.matches?.('.shopee-selector__prefix, .shopee-selector__inner') && e.hasAttribute('data-intern-kind')),
      choose: (e, p) =>
        e.matches('.shopee-select')
          ? pickOptions(e, p)
          : e.matches('.shopee-date-picker')
            ? pickMonth(e, p)
            : e.matches('.reat')
              ? tick(e, p)
              : pickRange(e),
      options: (e, query) => (e.matches('.shopee-select') ? listChoices(e, query) : []),
      async script({setMessage, getProfile}) {
        const profile = await getProfile();
        rows.wanted = {education: (profile.educationData || []).length, experience: (profile.jobData || []).length};
        // Proposes Submit: the runtime records it, and only the desktop clicks it after verifying every field.
        const submit = document.querySelector('button.apply__submit__submit');
        if (submit) R.call(submit, 'click', []);
        else setMessage('complete-manually');
      },
    };
  });
})();
