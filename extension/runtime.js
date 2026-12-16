/* Adapter writes are proposals; only exact desktop-resolved facts may reach the DOM. */
(() => {
  const {normalize, same, optionsFor, native, helpers, siteFilled} = globalThis.internShared;
  let active;
  // Hand-written adapters register factories beside the extracted vendor adapters.
  const nativeAdapters = R => (globalThis.internAdapters || []).map(make => make(R));
  // What a platform's pages do beyond the runtime's defaults, named for what it does. A native adapter (adapters/*.js) carries its
  // own hooks as `site`; these are for the extracted adapters and the account form.
  //   signIn: its pages carry its own sign-in and Create Account forms, which take the saved login (authPage, authenticate).
  //   enterSelects: Enter in a prompt already showing the approved value commits that choice.
  //   alignRows: a saved draft lists its rows in the platform's own order (alignRows).
  //   fillProfile: plain controls take approved profile values directly, outside a sign-in form.
  //   links: its data-automation-id links the engine may press; openLinks: those that lead from a posting to its form, in order.
  const SITE_HOOKS = {
    workday: {
      signIn: true,
      enterSelects: true,
      alignRows: true,
      fillProfile: true,
      links: ['signInLink', 'createAccountLink', 'adventureButton', 'applyManually', 'continueButton'],
      openLinks: ['applyManually', 'continueButton', 'adventureButton'],
    },
    account: {signIn: true},
    // accountInSection: its Create Account boxes end an application step the engine has already filled and verified (Avature's Register).
    avature: {signIn: true, accountInSection: true, alignRows: true},
  };
  // Site recipes the desktop passes in (extension/adapters/recipe.js), used only where no other adapter matches.
  const recipeAdapters = (R, recipes) => (recipes || []).map(recipe => globalThis.internRecipeAdapter(R, recipe));
  function runtime(config, token, documentId) {
    const timers = new Set(),
      intervals = new Set(),
      frames = new Set(),
      observers = new Set();
    const abort = new AbortController(),
      policies = new WeakMap(),
      proposals = new Map(),
      denied = new WeakSet();
    const handles = new Map(),
      rowActions = new Set(),
      uploading = new WeakSet();
    // Field key per scanned control, and the control each key was authorized on: a new control under an authorized key whose
    // control left the page means the site rebuilt its form (SuccessFactors after an upload), so the section is filled again.
    const keys = new WeakMap(),
      authorized = new Map();
    // Dropdowns choose() could not set, and the parts of a list answer a prompt search found no single option for.
    const tried = new WeakSet(),
      missed = new WeakMap();
    const events = [],
      problems = new Map(),
      actions = new Map();
    const url = location.href;
    // expired: the adapter ran out of time on this page; the desktop then fills what it has approved without it (config.direct).
    let running = true,
      expired = false,
      status = 'prepared',
      lastChange = performance.now(),
      started = false,
      sequence = 0,
      picker;
    const live = () => {
      if (running && location.href !== url) stop();
      return running;
    };
    const report = (kind, message, field = '') => problems.set(`${kind}:${field}:${message}`, {kind, message, field});
    const changed = () => (lastChange = performance.now());
    const stop = () => {
      running = false;
      abort.abort();
      timers.forEach(native.clearTimeout);
      intervals.forEach(native.clearInterval);
      frames.forEach(native.cancelAnimationFrame);
      observers.forEach(o => o.disconnect());
      timers.clear();
      intervals.clear();
      frames.clear();
      observers.clear();
      proposals.clear();
    };
    window.addEventListener('hashchange', stop, {signal: abort.signal});
    window.addEventListener('popstate', stop, {signal: abort.signal});
    const safe =
      fn =>
      (...args) => {
        if (live()) {
          try {
            Promise.resolve(fn(...args)).catch(fail);
          } catch {
            fail();
          }
        }
      };
    const fail = () => {
      if (live()) report('browser', 'The site adapter could not complete this layout. Inspect the application and resume.');
    };
    const environment = {
      MutationObserver: class {
        constructor(fn) {
          this.observer = new native.MutationObserver(safe(fn));
          observers.add(this.observer);
        }
        observe(...args) {
          if (live()) this.observer.observe(...args);
        }
        disconnect() {
          this.observer.disconnect();
          observers.delete(this.observer);
        }
        takeRecords() {
          return this.observer.takeRecords();
        }
      },
      setTimeout(fn, delay = 0, ...args) {
        if (!live()) return 0;
        const id = native.setTimeout(() => {
          timers.delete(id);
          safe(fn)(...args);
        }, delay);
        timers.add(id);
        return id;
      },
      clearTimeout(id) {
        timers.delete(id);
        native.clearTimeout(id);
      },
      setInterval(fn, delay = 0, ...args) {
        if (!live()) return 0;
        const id = native.setInterval(safe(fn), delay, ...args);
        intervals.add(id);
        return id;
      },
      clearInterval(id) {
        intervals.delete(id);
        native.clearInterval(id);
      },
      requestAnimationFrame(fn) {
        if (!live()) return 0;
        const id = native.requestAnimationFrame(t => {
          frames.delete(id);
          safe(fn)(t);
        });
        frames.add(id);
        return id;
      },
      cancelAnimationFrame(id) {
        frames.delete(id);
        native.cancelAnimationFrame(id);
      },
    };
    const dom = e =>
      e instanceof Node ||
      e instanceof CSSStyleDeclaration ||
      e instanceof DOMTokenList ||
      (typeof DOMStringMap !== 'undefined' && e instanceof DOMStringMap) ||
      e === window ||
      e === location;
    const visible = helpers.visible;
    const isError = e => {
      const upload = e.closest('[data-automation-id=file-upload-item]');
      const uploaded = upload?.querySelector('[data-automation-id=file-upload-item-name]')?.textContent.trim();
      const notice =
        e.matches('[data-automation-id=ariaLiveMessage]') &&
        uploaded &&
        normalize(e.textContent) === normalize(`${uploaded} successfully uploaded`);
      return helpers.shown(e) && e.textContent.trim() && !notice;
    };
    // A Workday dropdown button shows its choice; its value is the option's internal ID once saved.
    const shownChoice = e => {
      const text = normalize(e.innerText || e.textContent);
      return text === 'select one' ? '' : text;
    };
    // Ashby's date picker (and an adapter's data-intern-date=us, Yello's) shows and parses MM/DD/YYYY (an ISO date it reads as UTC, a day early west of Greenwich); the desktop speaks ISO, as scan.js reads it back.
    const usDate = e => !!e.matches?.('.ashby-application-form-input-date, [data-intern-date=us]');
    const readable = e =>
      usDate(e)
        ? e.value.replace(/^(\d{2})\/(\d{2})\/(\d{4})$/, '$3-$1-$2')
        : e instanceof HTMLSelectElement
          ? e.value
            ? e.selectedOptions[0]?.textContent || ''
            : ''
          : ['checkbox', 'radio'].includes(e.type)
            ? e.checked
            : e.matches?.('button[aria-haspopup=listbox]')
              ? shownChoice(e)
              : (e.value ?? e.textContent);
    // Employers reformat phone numbers ("55512345" becomes "5551 2345").
    const phone = p => /^profile:phone(_number)?$/.test(p.ref || ''),
      digits = v => String(v ?? '').replace(/\D/g, '');
    // Employers reformat a saved number and may prefix its country code ("(+65) 55512345"). Mirrors holds() in engine.py.
    const sameNumber = (a, b) => {
      const x = digits(a),
        y = digits(b);
      return x === y || (y.length >= 6 && x.endsWith(y) && x.length - y.length <= 3);
    };
    const radioText = e => e.labels?.[0]?.textContent || e.getAttribute('aria-label') || e.value;
    const matches = (e, p) =>
      e.type === 'radio'
        ? e.checked === same(radioText(e), p.value)
        : e.type === 'checkbox'
          ? e.checked === p.value
          : phone(p) || e.type === 'tel' || e.getAttribute?.('data-intern-kind') === 'tel'
            ? sameNumber(readable(e), p.value)
            : e instanceof HTMLSelectElement || e.matches?.('button[aria-haspopup=listbox]')
              ? same(readable(e), p.value)
              : normalize(readable(e)) === normalize(p.value);
    function assign(e, key, value) {
      if (!dom(e)) {
        e[key] = value;
        return value;
      }
      if (!live()) return value;
      if (e === location || e === window || ['innerHTML', 'outerHTML', 'textContent', 'innerText'].includes(key)) {
        report('browser', 'Adapter requested an unverified document change. Continue manually.');
        return value;
      }
      if (!['value', 'checked', 'files', 'selectedIndex'].includes(key)) {
        report('browser', 'Adapter requested an unsupported control mutation.');
        return value;
      }
      if (e.disabled || e.readOnly || !e.isConnected) return value;
      const p = policies.get(e);
      if (!p) {
        proposals.set(e, {key, value});
        denied.add(e);
        return value;
      }
      if (p.omit || p.value === null || p.value === undefined) {
        denied.add(e);
        return value;
      }
      if (e.type === 'password') {
        report('verification', 'Complete employer sign-in in the browser.');
        return value;
      }
      if (e.type === 'file' || key === 'files') {
        void upload(value, e);
        return value;
      }
      const existing = readable(e);
      // The desktop already verified what this control shows ("06" for 6, a picked "Singapore, SGP"): keep it rather than rewrite it.
      if (p.held != null && normalize(existing) === normalize(p.held)) {
        denied.delete(e);
        return value;
      }
      // A Workday prompt's box holds search text, not the answer (its chosen items are), so typing a search never conflicts.
      if (existing !== '' && existing !== false && !matches(e, p) && !p.replace && !siteFilled(e) && !prompt(e)) {
        report('conflict', 'Existing browser value conflicts with the profile. Resolve it before resuming.', p.key);
        denied.add(e);
        return value;
      }
      let desired = p.value;
      if (e instanceof HTMLSelectElement) {
        const options = optionsFor([...e.options], desired, o => o.textContent);
        if (options.length !== 1) {
          report('answer', 'The exact approved option is not offered by this form.', p.key);
          return value;
        }
        desired = options[0].value;
        key = 'value';
      } else if (e.type === 'radio') {
        desired = same(radioText(e), p.value);
        key = 'checked';
      } else if (e.type === 'checkbox') {
        if (typeof desired !== 'boolean') {
          report('answer', 'Approve a Boolean answer for this checkbox.', p.key);
          return value;
        }
        key = 'checked';
      } else if (usDate(e)) desired = String(desired).replace(/^(\d{4})-(\d{2})-(\d{2})$/, '$2/$3/$1');
      const proto =
        e instanceof HTMLInputElement
          ? HTMLInputElement.prototype
          : e instanceof HTMLTextAreaElement
            ? HTMLTextAreaElement.prototype
            : null;
      const setter = proto && Object.getOwnPropertyDescriptor(proto, key)?.set;
      // React (Workday) only notices checkbox and radio changes made by a click; a radio cannot be clicked off.
      if (key === 'checked') {
        if (e.checked !== desired && (desired || e.type === 'checkbox')) e.click();
      } else if (setter) {
        // Workday saves textareas on blur, and blur() only fires on a focused control; dates are left by leave().
        if (e instanceof HTMLTextAreaElement) e.focus();
        // A typeahead opens its suggestions only on a change, so retyping its current value (a resumed Ashby location) would leave the adapter waiting for them.
        if (e.matches('input[role=combobox],input[aria-haspopup=listbox]') && e.value === String(desired)) {
          setter.call(e, '');
          e.dispatchEvent(new Event('input', {bubbles: true}));
        }
        setter.call(e, desired);
      } else e[key] = desired;
      denied.delete(e);
      lastChange = performance.now();
      e.removeAttribute('data-intern-site-filled');
      return value;
    }
    // A Workday date takes its parts into the form only when focus leaves it, from a copy of the form taken at its last render: two dates
    // left in one pass overwrite each other (seen on Scoot: the internship's start date shown, yet "required and must have a value"), and
    // one left with a part still empty keeps "Invalid Date: 04/30/". Dates are left one at a time, complete, a render apart.
    const dates = new Set();
    let leaving = false;
    async function leaveDates() {
      if (leaving) return;
      leaving = true;
      for (const date of dates) {
        dates.delete(date);
        const parts = [...date.querySelectorAll('input[role=spinbutton]')];
        if (!date.isConnected || !live() || !parts.every(p => p.value)) continue;
        parts.at(-1).focus();
        parts.at(-1).blur();
        lastChange = performance.now();
        await pause(250);
      }
      leaving = false;
    }
    function leave(e) {
      const date = e.closest('[data-automation-id=dateInputWrapper]');
      if (!date) return e.blur();
      dates.add(date);
      void leaveDates();
    }
    function classify(e) {
      const own = site?.classify?.(e);
      if (own === 'next' || own === 'submit') return own;
      // A recipe's or site adapter's button hint may raise a click to a submission; a recipe lowers one to Next only when you were
      // seen doing that.
      const hint = e.getAttribute('data-intern-action');
      if (hint === 'submit') return 'submit';
      const natural = siteClassify(e);
      return config.recipe && hint === 'next' && (natural !== 'submit' || config.recipe.origin === 'taught') ? 'next' : natural;
    }
    function siteClassify(e) {
      const text = normalize(e.innerText || e.value || e.getAttribute('aria-label'));
      const id = `${e.id} ${e.getAttribute('data-automation-id') || ''}`.toLowerCase();
      if (/submit|send application|apply now|finish application/.test(text) || text === 'apply' || /submit|btn-submit/.test(id))
        return 'submit';
      if (
        // Siemens' Avature says "Continue >".
        /^(next|continue|save and continue|save & continue|apply manually|start application)\s*[>›»→]?$/.test(text) ||
        /navigation-next|footernext|applymanually|btnnext|footer-next|continue-button|application-next-step|ja_sv_cw_next_footer_btn/.test(
          id,
        ) ||
        e.name === 'next'
      )
        return 'next';
      if (e.type === 'submit' && (e.form || e.getAttribute('type') === 'submit')) return 'submit';
      return '';
    }
    function action(e, method = 'click') {
      if (!live() || !e?.isConnected) return;
      if (
        e.matches?.(
          '[data-automation="career-history-save-button"],[data-automation="education-save-button"],[data-automation="skills-save-button"],[data-automation="save-button"]',
        )
      ) {
        const container = e.closest('[data-automation$="form-drawer"],li,form');
        const controls = container ? [...container.querySelectorAll('input:not([type=hidden]),select,textarea')] : [];
        if (!controls.length || controls.some(c => !policies.has(c))) {
          rowActions.add(e);
          return;
        }
        if (controls.some(c => !matches(c, policies.get(c)) || (c.validity && !c.validity.valid))) {
          report('validation', 'Verify every row field before saving it.');
          return;
        }
        rowActions.delete(e);
        e.click();
        return;
      }
      const kind = method === 'submit' || method === 'requestSubmit' ? 'submit' : classify(e);
      if (kind) {
        let id = [...actions].find(([, a]) => a.element === e)?.[0];
        if (!id) {
          id = crypto.randomUUID();
          actions.set(id, {element: e, kind, method});
        }
        status = 'action-pending';
        return;
      }
      if (/delete|remove|reset/i.test(`${e.id} ${e.getAttribute?.('data-automation-id')} ${e.innerText || ''}`)) {
        report('conflict', 'Existing rows or attachments must be removed manually.');
        return;
      }
      const control = e.matches?.('input,select,textarea,[role=checkbox],[role=radio]') ? e : e.closest?.('label')?.control;
      if (control && ['checkbox', 'radio'].includes(control.type)) {
        assign(control, 'checked', !control.checked);
        if (!denied.has(control)) {
          control.dispatchEvent(new Event('input', {bubbles: true}));
          control.dispatchEvent(new Event('change', {bubbles: true}));
        }
        return;
      }
      if (e.matches?.('[role=option],option,[data-automation-id=promptOption],[data-automation-id=menuItem]')) {
        // An option belongs to the dropdown that controls its list, not to whichever picker was clicked last (a replayed proposal can move that).
        const list = e.closest('[role=listbox]'),
          owner = list?.id && document.querySelector(`[aria-controls="${CSS.escape(list.id)}"]`);
        if (owner) picker = owner;
        const p = picker && policies.get(picker);
        if (picker && !p) {
          proposals.set(picker, {key: 'option', value: e});
          return;
        }
        // A react-select left blank on purpose or still unanswered: the adapter's guess is dropped and its menu closed; verification asks.
        if (p && (p.omit || p.value == null) && reactSelect(picker)) {
          close(picker);
          return;
        }
        // Workday tenants name the same device "Mobile" (Keppel) or "Cell" (Tencent), and the adapter tries both; mirrored by holds() in engine.py.
        const device = t => /^(mobile|cell|cellular|mobile phone|cell phone)$/.test(normalize(t));
        if (
          !p ||
          (!same(e.innerText || e.textContent, p.value) &&
            !(p.ref === 'profile:phone_device_type' && device(e.innerText || e.textContent) && device(String(p.value))))
        ) {
          // The adapter guesses options from the profile; an approved value selects its own exact option instead.
          const exact =
            p && !p.omit && p.value != null && p.value !== ''
              ? optionsFor([...(e.closest('[role=listbox]')?.querySelectorAll('[role=option]') || [])], p.value)
              : [];
          // A value the desktop already accepted as shown ("Cell" for a profile's "Mobile") stays; the adapter's guess is dropped.
          if (exact.length !== 1) {
            if (p?.held == null) report('answer', 'Choose the exact approved dropdown option manually.', p?.key || '');
            return;
          }
          e = exact[0];
        }
      }
      if (e.matches?.('[role=combobox],[aria-haspopup=listbox]')) picker = e;
      const text = normalize(e.innerText || e.getAttribute?.('aria-label'));
      // Lever's location typeahead lists its suggestions as plain divs.
      if (
        !e.matches?.(
          'input,select,textarea,[role=option],option,[data-automation-id=promptOption],[data-automation-id=menuItem],[role=combobox],[aria-haspopup=listbox],.dropdown-results > div',
        ) &&
        !/^(add|add another|add education|add experience|add work experience|add language|add website|add employment|add row|search|browse|upload resume)$/.test(
          text,
        )
      ) {
        report('browser', 'An unrecognized adapter action needs manual review.');
        return;
      }
      e.click();
      // The adapter picked the approved react-select option itself: note it for the read-back, now and once the display has updated.
      if (e.matches?.('[role=option]') && reactSelect(picker)) {
        const input = picker,
          text = (e.innerText || e.textContent).trim();
        noteChoice(input, text);
        native.setTimeout(() => input.isConnected && noteChoice(input, text), 250);
      }
    }
    // Sending files and working the site's choice widgets (uploads.js, pickers.js) for this run.
    const upload = internUploads.upload({config, changed, live, policies, proposals, report, uploading});
    const pickers = internPickers({live, changed, missed});
    const {close, prompt, selections, reactSelect, noteChoice} = pickers;
    const R = {
      ...helpers,
      environment,
      stop,
      live,
      report, // Native adapters can stop review on site evidence that is not an editable control (for example, a missing saved file).
      optionsFor, // A native adapter picks an option by the same rules as the runtime ("Singapore Polytechnic" picks "Singapore Polytechnic (SP)").
      // Vendor waits have no deadline. Workday's search popup stays open with its results, so without one the rest of the section (the resume upload) never runs.
      waitFor(predicate, root, options, timeout = 5000) {
        return new Promise(resolve => {
          if (!live()) return;
          if (predicate()) {
            resolve(true);
            return;
          }
          const observer = new environment.MutationObserver(() => {
            if (predicate()) {
              observer.disconnect();
              resolve(true);
            }
          });
          observer.observe(root, options);
          environment.setTimeout(() => {
            observer.disconnect();
            resolve(false);
          }, timeout);
        });
      },
      emit(type, data = {}) {
        if (live()) events.push({sequence: ++sequence, type, ...data});
        if (events.length > 100) events.shift();
      },
      update(e, key, op, rhs) {
        if (dom(e)) {
          report('browser', 'Unverified compound DOM mutation blocked.');
          return e[key];
        }
        if (op === '??=') return e[key] ?? (e[key] = rhs());
        if (op === '||=') return e[key] || (e[key] = rhs());
        if (op === '&&=') return e[key] && (e[key] = rhs());
        if (op === '+=') return (e[key] += rhs());
        throw Error('Unsupported compound assignment');
      },
      assign,
      mutate(e, key, op, prefix) {
        if (dom(e)) {
          report('browser', 'An unverified DOM mutation was blocked.');
          return;
        }
        if (op === 'delete') return delete e[key];
        if (op === '++') return prefix ? ++e[key] : e[key]++;
        if (op === '--') return prefix ? --e[key] : e[key]--;
        throw Error('Unsupported mutation');
      },
      call(e, key, args, optional = false) {
        if (optional && (e == null || e[key] == null)) return;
        if (typeof e === 'function' && key === 'bind' && dom(args[0])) return (...tail) => R.call(e, 'call', [...args, ...tail]);
        if (typeof e === 'function' && ['call', 'apply'].includes(key) && dom(args[0])) {
          const target = args[0],
            values = key === 'apply' ? args[1] : args.slice(1);
          if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement)
            return assign(target, 'value', values[0]);
          if (!live()) return;
          report('browser', 'An unrecognized native DOM operation was blocked.');
          return;
        }
        if (e === Object && ['assign', 'defineProperty', 'defineProperties'].includes(key) && dom(args[0])) {
          report('browser', 'Unverified DOM property mutation blocked.');
          return args[0];
        }
        if (!dom(e)) return e[key](...args);
        if (!live()) return;
        if (key === 'addEventListener') {
          e.addEventListener(args[0], safe(args[1]), {
            ...(typeof args[2] === 'object' ? args[2] : {capture: !!args[2]}),
            signal: abort.signal,
          });
          return;
        }
        if (['click', 'submit', 'requestSubmit'].includes(key)) return action(e, key);
        if (key === 'dispatchEvent') {
          // react-select opens on the press itself, which action()'s click() never sends; without its menu the adapter waits forever.
          // Opening writes nothing, so it is allowed even where the adapter's value was refused; choosing an option is still checked.
          if (/^(click|mousedown|mouseup)$/.test(args[0].type) && reactSelect(e)) {
            picker = e;
            return e.dispatchEvent(...args);
          }
          if (denied.has(e)) return false;
          if (args[0].type === 'submit') {
            action(e, 'submit');
            return false;
          }
          if (['Enter', ' '].includes(args[0].key)) {
            const event = args[0],
              p = policies.get(e);
            if (
              hooks.enterSelects &&
              event.key === 'Enter' &&
              event.cancelable &&
              prompt(e) &&
              p &&
              !p.omit &&
              p.value != null &&
              (normalize(e.value) === normalize(p.value) || selections(e).includes(normalize(p.value)))
            ) {
              event.preventDefault();
              return e.dispatchEvent(event);
            }
            report('browser', 'A keyboard activation needs manual review.', p?.key || '');
            return false;
          }
          if (/^(click|mousedown|mouseup)$/.test(args[0].type)) {
            action(e);
            return false;
          }
          return e.dispatchEvent(...args);
        }
        if (
          [
            'setAttribute',
            'removeAttribute',
            'append',
            'appendChild',
            'prepend',
            'remove',
            'replaceWith',
            'insertAdjacentHTML',
            'write',
            'writeln',
            'execCommand',
            'assign',
            'replace',
            'reload',
          ].includes(key)
        ) {
          report('browser', 'An unverified document or navigation change was blocked.');
          return;
        }
        if (
          ![
            'querySelector',
            'querySelectorAll',
            'getElementById',
            'getElementsByTagName',
            'getElementsByClassName',
            'evaluate',
            'contains',
            'matches',
            'closest',
            'getAttribute',
            'hasAttribute',
            'getBoundingClientRect',
            'getClientRects',
            'compareDocumentPosition',
            'cloneNode',
            'focus',
            'blur',
            'removeEventListener',
            'getComputedStyle',
            'getPropertyValue',
            'scrollTo',
            'scrollIntoView',
          ].includes(key)
        ) {
          report('browser', 'An unrecognized DOM operation was blocked.');
          return;
        }
        return e[key](...args);
      },
      file(base64, name) {
        return internUploads.fileFor(config, base64, name);
      },
      upload,
      resolveQuestions(questions) {
        return questions.flatMap((q, index) => {
          let label = normalize(q.question);
          const choices = q.options?.map(normalize).join(' ');
          if (choices && label.endsWith(choices)) label = normalize(label.slice(0, -choices.length));
          const candidates = [...handles.values()].map(e => policies.get(e)).filter(p => p && normalize(p.label) === label);
          const values = new Set(candidates.map(p => JSON.stringify([p.value, p.omit])));
          const p = candidates.length ? (values.size === 1 ? candidates[0] : null) : config.answers?.[label];
          return p && !p.omit && p.value != null
            ? [{index, answer: typeof p.value === 'boolean' ? (p.value ? 'Yes' : 'No') : String(p.value)}]
            : [];
        });
      },
    };
    // A native adapter's hooks: annotate (labels the scanner can't infer), custom/choose/options (its own widgets), open (link to the form),
    // root (its form, where the page has several).
    const site = [...nativeAdapters(R), ...recipeAdapters(R, config.recipe && [config.recipe])].find(a => a.id === config.adapter);
    const hooks = SITE_HOOKS[config.adapter] || {};
    // hold/busy: the adapter defers fills while the site rewrites the form itself (Monee parses the uploaded resume).
    const policyOf = e => policies.get(e);
    // Reading the form and its review page (form.js).
    const {scan, reviewSummary} = internForm({config, hooks, handles, keys, report, site, stop});
    const pause = ms => new Promise(resolve => native.setTimeout(resolve, ms));
    const observer = new native.MutationObserver(records => {
      if (records.some(r => r.type === 'childList' || r.attributeName !== 'data-intern-control')) lastChange = performance.now();
    });
    observer.observe(document, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ['aria-invalid', 'disabled', 'hidden', 'aria-busy'],
    });
    observers.add(observer);
    window.addEventListener('unhandledrejection', fail, {signal: abort.signal});
    const authControls = () => internAccount.controls();
    // A direct fill on an extracted adapter's site (engine.py DIRECT_FILL, or its fallback when that script stalls) has no script to
    // propose the form's Submit or Next, so the runtime finds it in the page's one form. Only the desktop clicks it, after verifying every field.
    function propose() {
      const forms = [...document.querySelectorAll('form')].filter(e => visible(e) && !e.parentElement.closest('form'));
      for (const e of (forms.length === 1 ? forms[0] : document).querySelectorAll('button,input[type=submit],[role=button]'))
        if (visible(e) && !e.disabled && classify(e)) action(e);
    }
    return {
      token,
      document: documentId,
      R,
      site,
      scan,
      authorize(policiesBySelector) {
        if (!live()) return;
        for (const [selector, p] of Object.entries(policiesBySelector)) {
          const e = handles.get(selector);
          if (e) {
            policies.set(e, p);
            authorized.set(keys.get(e), e);
          }
        }
        for (const [e, proposal] of proposals) {
          if (!e.isConnected) {
            proposals.delete(e);
            continue;
          }
          if (!policies.has(e) || site?.hold?.(e, policyOf)) continue;
          proposals.delete(e);
          if (proposal.key === 'upload') {
            void upload(null, e);
            continue;
          }
          if (proposal.key === 'option') {
            picker = e;
            action(proposal.value);
            continue;
          }
          assign(e, proposal.key, proposal.value);
          if (!denied.has(e) && e.type !== 'file') {
            e.dispatchEvent(new Event('input', {bubbles: true}));
            e.dispatchEvent(new Event('change', {bubbles: true}));
            leave(e);
          }
        }
        for (const [selector, p] of Object.entries(policiesBySelector)) {
          const e = handles.get(selector);
          // A pressed-state choice button (Ashby yes/no): press the one whose text is the approved answer.
          if (e?.matches('button[aria-pressed]')) {
            if (p.value != null && !p.omit && same(e.innerText, String(p.value)) && e.getAttribute('aria-pressed') !== 'true') e.click();
            continue;
          }
          // A native adapter's own widgets are set by its choose(); a direct-fill adapter leaves every plain control to approved values.
          // Workday dropdown buttons are chosen by choose(): writing their value changes nothing visible, and the blur closes an open listbox.
          if (
            e &&
            !site?.custom?.(e) &&
            !e.matches('button[aria-haspopup=listbox]') &&
            (p.ref?.startsWith('answer:') ||
              p.ref === 'profile:cover_letter' ||
              p.ref === 'profile:cover_letter_path' ||
              /^profile:(?:education\.\d+\.)?transcript_path$/.test(p.ref) ||
              (hooks.fillProfile &&
                !authControls().passwords.length &&
                p.ref?.startsWith('profile:') &&
                e.matches('input:not([type=file]),textarea,select') &&
                !prompt(e)) ||
              ((site?.fill === 'direct' || config.direct) &&
                p.ref?.startsWith('profile:') &&
                e.matches('input,textarea,select') &&
                !prompt(e)))
          ) {
            // A held upload waits like a held value (Monee rewrites its education rows from the résumé, dropping a transcript sent before).
            if (e.type === 'file') {
              if (site?.hold?.(e, policyOf)) proposals.set(e, {key: 'upload'});
              else void upload(null, e);
            } else if (site?.hold?.(e, policyOf)) proposals.set(e, {key: 'value', value: p.value});
            else if (!matches(e, p)) {
              assign(e, 'value', p.value);
              if (!denied.has(e)) {
                e.dispatchEvent(new Event('input', {bubbles: true}));
                e.dispatchEvent(new Event('change', {bubbles: true}));
                leave(e);
              }
            }
          }
        }
        for (const e of rowActions) if (e.isConnected) action(e);
      },
      start() {
        if (started) throw Error('Adapter already started');
        started = true;
        status = 'in-progress';
        // The adapter's deadline runs from its start; a direct fill (config.direct) never starts it, so it has none (seen live: it fired mid-verification).
        // An adapter that has handed over its Next/Submit click (action-pending) is done; its deadline passing while the desktop still
        // chooses dropdowns is no stall (seen on Tencent: it fired 11 s into choosing four language levels, stopping a filled section).
        timers.add(
          native.setTimeout(() => {
            if (live() && status !== 'action-pending') {
              report('browser', 'The adapter reached its bounded wait limit. Inspect the form and resume.');
              stop();
              expired = true;
            }
          }, 20000),
        );
        const adapter = site || createSpeedyAdapters(R).find(a => a.id === config.adapter);
        if (!adapter) throw Error('Unknown adapter');
        const ctx = {
          addEventListener: (target, ...args) => R.call(target, 'addEventListener', args),
          onInvalidated: fn => abort.signal.addEventListener('abort', fn, {once: true}),
        };
        Promise.resolve(
          adapter.script({
            getProfile: async () => config.profile,
            setMessage: message => {
              if (live()) status = message || status;
            },
            autofillSettings: {autoClickNextPage: true, autoSubmit: true, saveApplications: false, saveResponses: false},
            accountSettings: {accountEmail: '', accountPassword: ''},
            ctx,
          }),
        ).catch(fail);
      },
      snapshot() {
        if (config.direct && !site && live() && ![...actions.values()].some(a => a.element.isConnected)) propose();
        return {
          summary: reviewSummary(),
          errors:
            (/\bVPS\|[0-9a-f-]{36}\b/i.test(document.body.innerText) ||
            /something went wrong[\s\S]*please refresh the page and then try again/i.test(document.body.innerText)
              ? 1
              : 0) +
            [
              ...document.querySelectorAll(
                '[role=alert],.field-error-msg,.form-error,[data-automation-id=inputError],[data-automation-id=inputAlert]',
              ),
            ].filter(isError).length,
          status,
          live: live(),
          settled:
            performance.now() - lastChange > 350 &&
            timers.size <= 1 &&
            !site?.busy?.(policyOf) &&
            ![...proposals.values()].some(p => p.key === 'upload'),
          busy: !!site?.busy?.(policyOf),
          rebuilt: [...handles.values()].some(e => !policies.has(e) && authorized.get(keys.get(e))?.isConnected === false),
          proposals: proposals.size,
          expired,
          events,
          problems: [...problems.values()],
          actions: [...actions]
            .filter(([, a]) => a.element.isConnected && visible(a.element) && !a.element.disabled)
            .map(([id, a]) => ({id, kind: a.kind})),
          url,
        };
      },
      // The desktop retypes this control with real keystrokes when the site never registered its filled value; the mark lets it find the control.
      mark(selector) {
        const e = handles.get(selector);
        document.querySelectorAll('[data-intern-retype]').forEach(x => x.removeAttribute('data-intern-retype'));
        if (!e?.isConnected || !e.matches('input,textarea')) return false;
        e.setAttribute('data-intern-retype', '');
        return true;
      },
      ...pickers.commands({site, handles, config, policies, policyOf, report, tried}),
      openLink(id) {
        if (config.adapter === 'account' && ['signInLink', 'createAccountLink'].includes(id) && live())
          return internAccount.open(id === 'createAccountLink' ? 'create' : 'sign_in');
        const links = [...document.querySelectorAll(`[data-automation-id="${id}"]`)].filter(visible);
        if (!hooks.links?.includes(id) || !live() || links.length !== 1) return false;
        links[0].click();
        return true;
      },
      async openApplication() {
        // The posting renders after the document loads. Apply stays visible behind its Start Your Application dialog, so Apply Manually goes first.
        // A signed-in candidate with a saved draft gets Continue Application instead of Apply.
        // A native adapter names its own link from the posting to the form.
        if (!hooks.openLinks && !site?.open) {
          const links = [...document.querySelectorAll('a,button,[role=button]')].filter(
            e =>
              visible(e) &&
              /^(?:apply(?: now| for .+| to .+)?|start (?:your )?application)[\s»›→]*$/i.test(
                (e.innerText || e.getAttribute('aria-label') || '').trim(),
              ),
          );
          if (links.length === 1 || (links.length && links[0].href && new Set(links.map(e => e.href || '')).size === 1)) {
            links[0].click();
            return 'native';
          }
          return '';
        }
        for (let attempt = 0; attempt < 50 && live(); attempt++) {
          // 'ready': the form rendered after this section was scanned, so the engine scans it again.
          if (site?.open) {
            const links = [...document.querySelectorAll(site.open)].filter(visible);
            if (links.length === 1) {
              site.press ? site.press(links[0]) : links[0].click();
              return 'native';
            }
            if (document.querySelector('form')) return 'ready';
          } else for (const id of hooks.openLinks) if (this.openLink(id)) return id;
          await new Promise(resolve => native.setTimeout(resolve, 100));
        }
        return '';
      },
      ...internAccount.steps({handles, hooks, assign, live, matches, policies, readable, stop, config}),
      async action(id, expectedFields, expectedSummary) {
        const a = actions.get(id);
        if (!live() || !a || !a.element.isConnected || !visible(a.element) || a.element.disabled || !Array.isArray(expectedFields))
          throw Error('Expired action');
        const current = await scan();
        const keys = [
          'key',
          'label',
          'kind',
          'value',
          'option',
          'options',
          'required',
          'disabled',
          'invalid',
          'readonly',
          'group',
          'row',
          'file_digest',
        ];
        if (
          current.length !== expectedFields.length ||
          current.some((f, i) => keys.some(k => JSON.stringify(f[k]) !== JSON.stringify(expectedFields[i][k])))
        )
          throw Error('Form changed after verification');
        const snapshot = this.snapshot();
        if (!live() || snapshot.errors || snapshot.problems.length || JSON.stringify(snapshot.summary) !== JSON.stringify(expectedSummary))
          throw Error('Review changed after verification');
        if (a.method === 'click' && classify(a.element) !== a.kind) throw Error('Action changed after verification');
        const e = a.element,
          method = a.method;
        stop();
        if (method === 'click' && site?.press) site.press(e);
        else e[method](); // UI5 (Careers@Gov) presses on a pointer sequence.
      },
    };
  }
  // What a command does on the run bound to its document, and what it answers (core/automation/extension_bridge.py's REPLIES).
  function scanned(active) {
    // Workday keeps one URL and job-title heading across steps; only its active progress step tells them apart.
    // A one-page form whose headings come and go with its conditional questions (Eightfold's) names its own section.
    const section =
      active.site?.section?.() ||
      [...document.querySelectorAll('h1,h2,[aria-current=step],[data-automation-id=pageHeader],[data-automation-id=progressBarActiveStep]')]
        .filter(e => e.getClientRects().length)
        .map(e => e.textContent.trim())
        .join('|');
    // The site's own step list (Workday's progress bar, or any aria-current=step list) for the progress stepper.
    const step = document.querySelector('[data-automation-id=progressBarActiveStep],[aria-current=step]'),
      items = step ? [...(step.closest('ol,ul')?.children || [step])] : [];
    return {section, steps: items.map(e => e.textContent.replace(/^.*?step\s+\d+\s+of\s+\d+/i, '').trim()), step: items.indexOf(step)};
  }
  const nothing = act => async (active, p) => {
    await act(active, p);
    return {};
  };
  const COMMANDS = {
    prepare: async active => ({fields: await active.scan(), ...scanned(active)}),
    scan: async active => ({fields: await active.scan(), ...scanned(active)}),
    authorize: nothing((active, p) => active.authorize(p.policies)),
    start: nothing(active => active.start()),
    snapshot: active => active.snapshot(),
    stop: nothing(active => active.R.stop()),
    action: nothing((active, p) => active.action(p.id, p.fields, p.summary)),
    open_sign_in: active => ({opened: active.openLink('signInLink')}),
    open_create_account: active => ({opened: active.openLink('createAccountLink')}),
    open_application: async active => ({opened: await active.openApplication()}),
    auth_page: active => active.authPage(),
    options: async (active, p) => ({options: await active.options(p.selector, p.query, !!p.all)}),
    choose: active => active.choose(),
    mark: (active, p) => ({marked: active.mark(p.selector)}),
    authenticate: nothing((active, p) => active.authenticate(p.credential)),
    validate_authentication: nothing((active, p) => active.authenticate(p.credential, false)),
    enter_code: nothing((active, p) => active.enterCode(p.code)),
  };
  chrome.runtime.onMessage.addListener((message, sender, respond) => {
    if (sender.id !== chrome.runtime.id) return;
    (async () => {
      try {
        if (message.command === 'identify') {
          respond({matches: document.documentElement.dataset.internBotPage === message.nonce});
          return;
        }
        if (message.command === 'detect') {
          // Registry construction only; no adapter starts and no profile is requested.
          const inert = {
            ...helpers,
            environment: native,
            call: (o, k, a, opt) => (opt && o?.[k] == null ? undefined : o[k](...a)),
            assign: (o, k, v) => (o[k] = v),
            update: (o, k, op, rhs) => o[k] ?? (o[k] = rhs()),
          };
          const fits = a => (!a.pattern || a.pattern.test(location.href)) && (!a.selector || document.querySelector(a.selector));
          // A hand-written adapter replaces the extracted one with its id (SuccessFactors).
          const natives = nativeAdapters(inert);
          let adapters = [...createSpeedyAdapters(inert).filter(a => !natives.some(n => n.id === a.id)), ...natives].filter(fits);
          if (!adapters.length) adapters = recipeAdapters(inert, message.recipes).filter(fits);
          adapters = adapters.map(a => ({id: a.id, name: a.name}));
          respond({adapters, account: internAccount.inspect(), document: message.document});
          return;
        }
        if (message.command === 'prepare') {
          active?.R.stop();
          active = runtime(message.payload, message.token, message.document);
        }
        if (!active || active.token !== message.token || active.document !== message.document) throw Error('Stale document or run');
        const command = COMMANDS[message.command];
        if (!command) throw Error('Unknown command');
        respond({...(await command(active, message.payload || {})), token: message.token, document: message.document});
        // The reason is this extension's own fixed wording, or just the name of an unexpected error (its message could quote the page).
      } catch (e) {
        respond({
          error: `Local adapter command failed (${e?.constructor === Error ? e.message : e?.name}). Reopen or inspect the application.`,
          token: message.token,
          document: message.document,
        });
      }
    })();
    return true;
  });
})();
