/* Account discovery is independent of application adapters and never returns credential values. */
(() => {
  const {native, normalize, helpers} = globalThis.internShared;
  const {visible, shown} = helpers;
  const text = e =>
    (
      [...(e?.labels || [])].map(l => l.textContent).join(' ') +
      ' ' +
      (e?.getAttribute('aria-label') || '') +
      ' ' +
      (e?.placeholder || '') +
      ' ' +
      (e?.name || '') +
      ' ' +
      (e?.id || '')
    ).trim();
  const caption = e => (e.innerText || e.value || e.getAttribute('aria-label') || '').trim();
  // Controls inside open shadow roots count too: Darwinbox's dbx-textinput keeps its <input> in its own shadow root, inside a light-DOM form.
  const deep = (root, selector) => [
    ...root.querySelectorAll(selector),
    ...[...root.querySelectorAll('*')].filter(e => e.shadowRoot).flatMap(e => deep(e.shadowRoot, selector)),
  ];
  const outer = (e, selector) => e && (e.closest(selector) || outer(e.getRootNode().host, selector));
  function controls() {
    const passwords = deep(document, 'input[type=password]').filter(visible);
    const roots = [...new Set(passwords.map(e => outer(e, 'form') || document))];
    let root = roots.length === 1 ? roots[0] : document;
    const inputs = deep(root, 'input').filter(visible);
    const emails = inputs.filter(
      e =>
        e.type === 'email' ||
        ['email', 'username'].includes(e.autocomplete) ||
        e.matches('[data-automation-id=email]') ||
        (e.type === 'text' && /e.?mail|username|user.?id/i.test(text(e))),
    );
    const named = box =>
      [...box.querySelectorAll('button,input[type=submit],[role=button]')]
        .filter(visible)
        .filter(
          e =>
            e.matches('[data-automation-id=signInSubmitButton],[data-automation-id=createAccountSubmitButton]') ||
            /^(sign in|log in|login|create (an? )?(account|profile)|register|sign up|signup)$/i.test(caption(e)),
        );
    // Avature's Register step (Siemens) ends its profile form in the new account's password boxes and a "Continue >".
    let buttons = root.matches?.('form.tpt_wizard') ? [...root.querySelectorAll('button[type=submit]')].filter(visible) : named(root);
    // ByteDance keeps Sign in and its agreement box beside the form, not in it, next to a link-styled "Create account" that only
    // switches forms: the nearest box around the form that holds a real button is read (and scanned) as the form.
    if (!buttons.length && root !== document)
      for (let box = root.parentElement; box && box !== document.body; box = box.parentElement) {
        const beside = named(box).filter(e => !e.matches('[class*="btn-link"]'));
        if (beside.length) {
          root = box;
          buttons = beside;
          break;
        }
      }
    const workday = buttons.filter(e =>
      e.matches('[data-automation-id=signInSubmitButton],[data-automation-id=createAccountSubmitButton]'),
    );
    if (workday.length) buttons = workday;
    else if (buttons.length > 1) {
      const submits = buttons.filter(e => e.type === 'submit' && e.form === root);
      if (submits.length === 1) buttons = submits;
    }
    return {root, emails, passwords, buttons, ambiguous: roots.length > 1};
  }
  // autocomplete=one-time-code also switches off browser autofill on ordinary fields (Eightfold's Phone and City), so such a box is a
  // code only when it is code-sized or says so.
  const code = e =>
    e.matches('[name*=otp i]') ||
    (e.maxLength > 0 && e.maxLength <= 8) ||
    /\botp\b|one[- ]time|verification code|security code|passcode|authenticat/i.test(text(e));
  function codeControls() {
    const boxes = [
      ...document.querySelectorAll('input[autocomplete=one-time-code],input[name*=otp i],input[id*=otp i],input[name=token]'),
    ].filter(e => visible(e) && !['hidden', 'checkbox', 'radio', 'submit', 'button'].includes(e.type) && code(e));
    if (boxes.length !== 1) return {};
    const root = boxes[0].form || document;
    const buttons = [...root.querySelectorAll('button,input[type=submit]')].filter(
      e => visible(e) && (e.type === 'submit' || /^(verify|submit|continue|confirm|next|log ?in|sign in)$/i.test(caption(e))),
    );
    return {box: boxes[0], button: buttons.length === 1 ? buttons[0] : null};
  }
  function inspect() {
    if (/^Loading https?:\/\//i.test(document.title)) return {page: 'loading', signed_in: false, form_error: false};
    // Avature starts a new account with your résumé: once its upload is open (open('create')), the sign-in beside it is not the step.
    if ([...document.querySelectorAll('#manualRegisterMethodsForm fieldset')].some(visible))
      return {page: '', signed_in: false, form_error: false};
    const {root, emails, passwords, buttons, ambiguous} = controls();
    const body = document.body?.innerText || '';
    const alerts = [
      ...document.querySelectorAll(
        '[role=alert],.field-error-msg,.form-error,[data-automation-id=inputError],[data-automation-id=inputAlert]',
      ),
    ].filter(shown);
    const error =
      alerts.some(e => e.textContent.trim() && !/password must|password requirements|^\s*loading\b/i.test(e.textContent)) ||
      /account already exists|email (?:address )?(?:is )?already (?:registered|in use)|incorrect (?:email|password)|invalid (?:login|credentials)/i.test(
        body,
      );
    const signed_in = [...document.querySelectorAll('a,button,[role=button]')].some(
      e => visible(e) && /^(sign out|log out|logout)$/i.test(caption(e)),
    );
    const captchaSolved = [
      ...document.querySelectorAll('[name=g-recaptcha-response],[name=h-captcha-response],[name=cf-turnstile-response]'),
    ].some(e => !!e.value.trim());
    const captcha =
      !captchaSolved &&
      ([...document.querySelectorAll('iframe[src*="recaptcha"],iframe[src*="hcaptcha"],iframe[src*="challenges.cloudflare.com"]')].some(
        e => visible(e) && !/[?&]size=invisible/.test(e.src),
      ) ||
        // Turnstile draws its box in a closed shadow root (Darwinbox's sign-in); its empty response field is what shows the form isn't ready.
        !!document.querySelector('[name=cf-turnstile-response]'));
    const fillable = deep(
      document,
      'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]),select,textarea,[role=combobox],[role=radio],[role=checkbox],button[aria-pressed]',
    ).filter(visible).length;
    // A CAPTCHA beside the Submit of an application form with no password (InternSG) is not a sign-in step; the desktop asks for it before sending.
    if (captcha && (passwords.length > 0 || fillable < 3)) return {page: 'challenge', signed_in: false, form_error: error};
    // An authenticator code step (Careers@Gov's Google Authenticator box after its password): the desktop types the code 1Password holds.
    // Careers@Gov's code box is itself type=password (name=otp, six digits), the only one on its page.
    const codeBox = codeControls().box;
    if (codeBox) return {page: passwords.some(e => e !== codeBox) ? 'challenge' : 'otp', signed_in: false, form_error: error};
    if (!passwords.length) {
      if ([...document.querySelectorAll('button,a')].filter(e => visible(e) && /^sign in with email$/i.test(caption(e))).length === 1)
        return {page: 'email_choice', signed_in: false, form_error: error};
      // A sign-in dialog without a password box is a sign-in you complete yourself: email first (Eightfold's on Qualcomm), or only
      // "Sign in using Microsoft/Google/…" buttons (Microsoft's).
      if (
        [...document.querySelectorAll('[role=dialog],[aria-modal=true]')].some(
          d =>
            visible(d) &&
            [...d.querySelectorAll('h1,h2,h3')].some(h => /^(sign in|log in)$/i.test(h.innerText.trim())) &&
            ([...d.querySelectorAll('input')].some(e => visible(e) && /e-?mail/i.test(text(e) + ' ' + e.type)) ||
              [...d.querySelectorAll('button,a')].some(e => visible(e) && /^(sign in|log in|continue) (using|with) /i.test(caption(e)))),
        )
      )
        return {page: 'ambiguous', signed_in: false, form_error: error};
      // An application form can say "Background checks may include verification" (seen on Ashby); a check-your-email page has next to nothing to fill.
      // ponytail: "at most a search box and a language picker" stands in for "not a form"; a verification page with a form on it would need its own signal.
      if (
        fillable < 3 &&
        /(?:check|sent|send|verify|confirm|activate)[\s\S]{0,100}(?:verification|activation|verify your|confirm your|email address)|(?:verification|activation) (?:email|code)|verify your (?:email|account)/i.test(
          body,
        )
      )
        return {page: 'verification', signed_in: false, form_error: error};
      if (/account (?:has been |was |is )?(?:successfully )?created|registration (?:is )?(?:successful|complete)/i.test(body))
        return {page: 'created', signed_in, form_error: error};
      return {page: '', signed_in, form_error: error};
    }
    if (ambiguous || !emails.length || buttons.length !== 1) return {page: 'ambiguous', signed_in: false, form_error: error};
    const create =
      passwords.length > 1 ||
      /create|register|sign ?up/i.test(caption(buttons[0])) ||
      buttons[0].matches('[data-automation-id=createAccountSubmitButton]');
    if (!create && (passwords.length !== 1 || emails.length !== 1)) return {page: 'ambiguous', signed_in: false, form_error: error};
    if (create && emails.length > 1 && emails.slice(1).some(e => !/confirm|retype|repeat|again|verify/i.test(text(e))))
      return {page: 'ambiguous', signed_in: false, form_error: error};
    const container = root === document ? document.body : root;
    const rules = (container.innerText + ' ' + container.textContent).replace(/\s+/g, ' ');
    const minimum = Math.max(
      ...passwords.map(e => (e.minLength > 0 ? e.minLength : 0)),
      Number(rules.match(/(?:at least|minimum(?: of)?|between)\s*(\d+)\s*(?:and|characters)/i)?.[1] || 0),
    );
    const maxima = [
      ...passwords.map(e => (e.maxLength > 0 ? e.maxLength : 64)),
      Number(
        rules.match(/(?:no (?:longer|more) than|not (?:be )?longer than|maximum(?: length)?(?: of)?|at most)\s*(\d+)\s*characters/i)?.[1] ||
          64,
      ),
    ];
    return {
      page: create ? 'create' : 'sign_in',
      signed_in,
      form_error: error,
      action: buttons[0].form?.action || '',
      // Darwinbox takes a sign-up only with a code it emails once you press "Verify" beside the email; an OTP box shows after that.
      email_code:
        create &&
        ([...root.querySelectorAll('button,a,span,[role=button]')].some(
          e => visible(e) && !e.children.length && /^verify$/i.test(e.textContent.trim()),
        ) ||
          deep(root, 'input').some(e => visible(e) && e.type !== 'password' && !emails.includes(e) && code(e))),
      policy: {
        minimum,
        maximum: Math.min(...maxima),
        symbols: !/no (?:special characters|symbols)|only (?:letters|alphanumeric)/i.test(rules),
        upper: /upper[ -]?case/i.test(rules),
        lower: /lower[ -]?case/i.test(rules),
        digit: /at least (?:one|1) (?:number|digit)/i.test(rules) && !/(?:number|digit) or/i.test(rules),
        symbol: /at least (?:one|1) (?:special|symbol|punctuation)/i.test(rules),
      },
    };
  }
  function open(kind) {
    // Workday's own link beside the form; its header also shows a "Sign In" button (seen on UOB), which made the caption match ambiguous.
    // Darwinbox's is a clickable <div> under the form. Avature's is "From Device": it opens the résumé upload a new account starts with
    // (its file picker needs a real click, so none opens).
    const own = [
      ...document.querySelectorAll(
        kind === 'create'
          ? '[data-automation-id=createAccountLink],[data-testid=auth-login-signup-link-btn],a[data-registermethod=file]'
          : '[data-automation-id=signInLink],[data-testid=auth-signup-login-link-btn]',
      ),
    ].filter(visible);
    if (own.length === 1) {
      own[0].click();
      return true;
    }
    // A sign-in chooser (Google, LinkedIn or email; seen on Scoot's Workday) beside the header's own "Sign In" button: email is the way in.
    const email =
      kind === 'create'
        ? []
        : [...document.querySelectorAll('button,a')].filter(e => visible(e) && /^sign in with email$/i.test(caption(e)));
    if (email.length === 1) {
      email[0].click();
      return true;
    }
    const names =
      kind === 'create'
        ? /^(create (an? )?(account|profile)|register|sign up|signup)$/i
        : /^(sign in(?: with email)?|log in|(?:user )?login|please sign in)$/i; // Yello's create-account page: "User Login"
    const links = [...document.querySelectorAll('a,button,[role=button]')].filter(
      e =>
        visible(e) &&
        names.test(caption(e)) &&
        !e.matches('[data-automation-id=signInSubmitButton],[data-automation-id=createAccountSubmitButton]'),
    );
    if (links.length !== 1) return false;
    links[0].click();
    return true;
  }
  // One run's account commands (runtime.js), given what they use of its runtime.
  function steps({handles, hooks, assign, live, matches, policies, readable, stop, config}) {
    return {
      // Which Workday authentication form is shown, and which scanned controls receive the saved login.
      authPage() {
        if (!hooks.signIn) return {page: '', credentials: []};
        const {emails, passwords, buttons} = controls();
        return {
          ...inspect(),
          credentials: [...handles].filter(([, e]) => emails.includes(e) || passwords.includes(e)).map(([selector]) => selector),
          required_terms: [...handles]
            // An unticked box Angular marks invalid is required too (Darwinbox's "I agree to the terms and conditions" has no required attribute).
            .filter(
              ([, e]) =>
                e.type === 'checkbox' &&
                (e.required || e.matches('[data-automation-id=createAccountCheckbox]') || (!e.checked && e.matches('.ng-invalid'))),
            )
            .map(([selector]) => selector),
          marketing: [...handles]
            .filter(
              ([, e]) =>
                e.type === 'checkbox' &&
                !e.required &&
                e.parentElement.tagName !== 'FORM' &&
                e.parentElement.textContent.length < 600 &&
                /marketing|newsletter|receive emails about job|job alerts|promotional/i.test(e.parentElement.textContent),
            )
            .map(([selector]) => selector),
        };
      },
      async authenticate(credential, submit = true) {
        if (!hooks.signIn || !live()) throw Error('Authentication not authorized');
        const {emails, passwords, buttons} = controls();
        if (!['create', 'sign_in'].includes(inspect().page) || !credential.username || !credential.password)
          throw Error('Ambiguous authentication');
        const auth = inspect();
        if (
          auth.page === 'create' &&
          (credential.password.length < auth.policy.minimum || credential.password.length > auth.policy.maximum)
        )
          throw Error('Password length does not meet the form rules');
        if (
          auth.page === 'create' &&
          ((auth.policy.upper && !/[A-Z]/.test(credential.password)) ||
            (auth.policy.lower && !/[a-z]/.test(credential.password)) ||
            (auth.policy.digit && !/\d/.test(credential.password)) ||
            (auth.policy.symbol && !/[^a-z\d]/i.test(credential.password)))
        )
          throw Error('Password characters do not meet the form rules');
        // Avature fills its Register email from the résumé it read; the new account's login replaces it.
        const prefilled = hooks.accountInSection && auth.page === 'create';
        if (
          emails.some(e => e.value && e.value !== credential.username && !prefilled) ||
          passwords.some(e => e.value && e.value !== credential.password)
        )
          throw Error('Existing authentication value conflicts with saved credentials');
        for (const [selector, element] of handles) {
          // The rest of an account form inside a step was filled and verified with that step.
          if (emails.includes(element) || passwords.includes(element) || hooks.accountInSection) continue;
          const p = policies.get(element);
          if (!p || (p.value == null && !p.omit)) throw Error('Unapproved authentication question');
          if (p.omit) {
            if (readable(element) !== '' && readable(element) !== false) throw Error('Existing omitted answer');
            continue;
          }
          assign(element, 'value', p.value);
          element.dispatchEvent(new Event('input', {bubbles: true}));
          element.dispatchEvent(new Event('change', {bubbles: true}));
          if (!matches(element, p) || (element.validity && !element.validity.valid)) throw Error('Unverified authentication answer');
        }
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
        // keyup too: Careers@Gov's hrp.gov.sg enables LOGIN only from its boxes' keyup handlers.
        for (const [element, value] of [...emails.map(e => [e, credential.username]), ...passwords.map(e => [e, credential.password])]) {
          setter.call(element, value);
          element.dispatchEvent(new Event('input', {bubbles: true}));
          element.dispatchEvent(new Event('change', {bubbles: true}));
          element.dispatchEvent(new KeyboardEvent('keyup', {bubbles: true}));
          if (element.validity && !element.validity.valid) throw Error('Credential does not meet this form’s rules');
        }
        if (!submit) return;
        // SAP SuccessFactors keeps its required terms in a dialog, not a checkbox (seen on Halliburton): accept it as a required terms box is ticked.
        const terms = document.getElementById('dataPrivacyId'),
          accepted = document.getElementById('fbclc_dpcsId');
        if (auth.page === 'create' && terms && visible(terms) && accepted && !accepted.value) {
          terms.click();
          for (let attempt = 0, clicked = false; attempt < 100 && !accepted.value; attempt++) {
            await new Promise(resolve => native.setTimeout(resolve, 100));
            if (!live()) throw Error('Authentication stopped');
            const accept = [...document.querySelectorAll('button,[role=button]')].filter(
              e => visible(e) && /^accept$/i.test((e.innerText || '').trim()),
            );
            if (!clicked && accept.length === 1) {
              accept[0].click();
              clicked = true;
            }
          }
          if (!accepted.value) throw Error('Terms were not accepted');
        }
        const buttonId = buttons[0].getAttribute('data-automation-id');
        // Workday silently drops a sign-in submitted within 500ms of the form appearing (its spam-bot timer), and the bot may have just opened it.
        const earliest = performance.now() + 1000;
        // Workday may enable or replace the submit control after processing input events.
        for (let attempt = 0; attempt < 60; attempt++) {
          await new Promise(resolve => native.setTimeout(resolve, 50));
          if (!live()) throw Error('Authentication stopped');
          const current = controls();
          if (current.emails.length !== emails.length || current.passwords.length !== passwords.length || current.buttons.length !== 1)
            continue;
          if (current.emails.some(e => e.value !== credential.username) || current.passwords.some(e => e.value !== credential.password))
            throw Error('Authentication values changed');
          let button = current.buttons[0];
          if (button.getAttribute('data-automation-id') !== buttonId) throw Error('Authentication form changed');
          if (button.getAttribute('aria-hidden') === 'true') {
            // Workday's click_filter overlay; Scoot labels it "Submit", Keppel's and Tencent's "Sign In".
            const overlays = [...button.parentElement.querySelectorAll('[role=button]')].filter(
              e =>
                visible(e) &&
                (e.dataset.automationId === 'click_filter' ||
                  /^(sign in|create account)$/.test(normalize(e.getAttribute('aria-label') || e.textContent))),
            );
            if (overlays.length !== 1) throw Error('Ambiguous authentication button');
            button = overlays[0];
          }
          if (
            performance.now() < earliest ||
            !button.isConnected ||
            !visible(button) ||
            button.disabled ||
            button.getAttribute('aria-disabled') === 'true'
          )
            continue;
          stop();
          button.click();
          return;
        }
        throw Error('Authentication button did not become ready');
      },
      // The authenticator code 1Password holds, typed into the one code box of an 'otp' page and sent with its one button.
      async enterCode(code) {
        if (config.adapter !== 'account' || !live() || inspect().page !== 'otp' || !/^\d{6,8}$/.test(code))
          throw Error('Code entry not authorized');
        const {box, button} = codeControls();
        if (!button) throw Error('Ambiguous code form');
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(box, code);
        box.dispatchEvent(new Event('input', {bubbles: true}));
        box.dispatchEvent(new Event('change', {bubbles: true}));
        box.dispatchEvent(new KeyboardEvent('keyup', {bubbles: true}));
        for (let t = 0; t < 40 && button.disabled; t++) await new Promise(resolve => native.setTimeout(resolve, 50)); // Enabled by the box's keyup handler.
        if (!live() || box.value !== code) throw Error('Code entry stopped');
        // hrp.gov.sg's LOGIN often stays disabled with a full code in its box (you had to retype it several times): the button only
        // gates the site's own submit, which runs as if it had enabled itself.
        button.disabled = false;
        stop();
        button.click();
      },
    };
  }
  globalThis.internAccount = {controls, codeControls, inspect, open, steps};
})();
