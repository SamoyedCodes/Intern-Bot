/* Avature (Macquarie's recruitment.macquarie.com, Siemens' jobs.siemens.com): a server-rendered portal, one page per step. A job's
   "Apply now" opens ApplicationMethods, where the sign-in form sits beside "From Device": a new account starts with your résumé,
   which Avature reads before its Create account step (signed in, "Apply now" opens the form itself, ApplicationConfirmation;
   Siemens' "Complete application" reopens one already started, ContinueApplication). The account flow (accounts.js) signs in, or
   opens that upload for a login it has yet to use; fill:'direct' lets the runtime write approved values into the plain controls of
   each step. This file names the controls, marks the school and job rows, and picks options in the select2 lists whose choices the
   server sends as you type (school, field of study, skills, language, sub-source). It never chooses a value itself. */
(() => {
  (globalThis.internAdapters ||= []).push(R => {
    const {visible, text} = R;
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

    // select2 (Avature's AutoCompleteField; a school's choices come only once its region is chosen).
    const selectOf = box => box.closest('.fieldSpec')?.querySelector('select.select2-hidden-accessible');
    const {picks, choose, list} = R.select2(selectOf);

    return {
      id: 'avature',
      name: 'Avature',
      fill: 'direct',
      pattern:
        /^https:\/\/(?:recruitment\.macquarie\.com|jobs\.siemens\.com)\/[a-z]{2}_[A-Z]{2}\/[^/]+\/(?:JobDetail|Application\w*|ContinueApplication|Register|Success)[/?]/,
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
