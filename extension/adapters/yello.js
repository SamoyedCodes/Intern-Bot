/* Yello (EY's eyglobal.yello.co): a server-rendered Rails form, one page per step ("Step 1 of 1"). Signed out, the application
   address opens new_candidate, where the account flow (accounts.js) follows "User Login" to Yello's sign-in server. Signed in, it
   opens a form that Yello fills from your Yello profile. fill:'direct' lets the runtime write approved values into its plain controls;
   this file names them, marks the uploads, and picks options in its select2 lists, whose choices the server sends as you type. It
   never chooses a value itself. Each step's Continue saves it. After the last, a page with no fields asks "Are you sure you want to
   submit your application?" (EY's apply/1), and its Submit sends it: the run stops for your review at the last step, and the site
   policy (sites/yello.py) presses that Submit once as part of the send you approved. */
(() => {
  (globalThis.internAdapters ||= []).push(R => {
    const {visible, text} = R;
    const root = () => document.querySelector('form[data-id="external-requisition-application-form"]');
    const selectOf = box => box.closest('.control-group')?.querySelector('select.select2-hidden-accessible');
    const {picks, choose, list} = R.select2(selectOf);
    // A label holds a screen-reader " required"; the label's class says so instead.
    const labelOf = label => {
      const copy = label?.cloneNode(true);
      copy?.querySelectorAll('.sr-only').forEach(e => e.remove());
      return text(copy) + (label?.classList.contains('required') ? ' *' : '');
    };
    const started = new WeakSet();

    return {
      id: 'yello',
      name: 'Yello',
      fill: 'direct',
      pattern: /^https:\/\/[a-z0-9-]+\.yello\.co\/external\/requisitions\/[^/?#]+\/(?!new_candidate|create_candidate)/,
      root,
      annotate() {
        const form = root();
        if (!form) return;
        for (const group of form.querySelectorAll('.control-group')) {
          const label = labelOf(group.querySelector(':scope > label')),
            select = group.querySelector('select.select2-hidden-accessible'),
            box = group.querySelector('.select2-selection'); // A list of several picks has no combobox role.
          if (select && box) {
            select.setAttribute('data-intern-skip', '');
            box.querySelector('.select2-search__field')?.setAttribute('data-intern-skip', '');
            box.setAttribute('data-intern-kind', 'combobox');
            box.setAttribute('data-intern-label', label);
            box.setAttribute('data-intern-value', picks(select).join(', '));
            continue;
          }
          // Named from the label beside each control: the marketing box ("Hear more about career opportunities") has a title that
          // calls it required.
          for (const input of group.querySelectorAll('input:not([type=hidden]):not([type=file])')) {
            input.setAttribute('data-intern-label', label);
            // ponytail: the national number goes beside the country Yello shows (+65); a picker step if a profile's code differs.
            if (input.matches('.iti__tel-input')) input.setAttribute('data-intern-split-phone', '');
            if (input.matches('.dateUS')) input.setAttribute('data-intern-date', 'us'); // jQuery UI's mm/dd/yy.
          }
        }
        // Uploads (jasny fileupload): the receipt is the chosen file's name, sent with Continue. The widget starts on its first click,
        // so it is clicked once beside the input; until then a chosen file shows no name. Yello marks the optional attachment a
        // transcript (data-document-type), as the posting asks for.
        for (const file of form.querySelectorAll('input[type=file].candidateDocument')) {
          const slot = file.closest('.fileupload'),
            preview = slot?.querySelector('.fileupload-preview');
          if (!slot || !preview) continue;
          const name = labelOf(form.querySelector(`label[for="${file.id}"]`)).replace(/ \*$/, ''),
            kind = file.dataset.documentType === 'transcript' && !/transcript/i.test(name) ? ' (transcript)' : '';
          file.setAttribute('data-intern-label', name + kind + (file.classList.contains('required') ? ' *' : ''));
          slot.setAttribute('data-intern-upload', file.id);
          if (!started.has(slot) && visible(slot)) {
            started.add(slot);
            preview.dispatchEvent(new MouseEvent('click', {bubbles: true}));
          }
          // A saved draft shows each stored document by name only (data-was-uploaded), which proves nothing about its bytes: no
          // receipt, so the approved file is chosen again for the slot (replacing the stored one) and verified.
          if (text(preview) && (file.files.length || file.dataset.wasUploaded !== 'true'))
            preview.setAttribute('data-intern-receipt', text(preview));
          else preview.removeAttribute('data-intern-receipt');
        }
        // The last step's Continue starts the send (the site policy presses the "Are you sure?" after it): the run stops for your review.
        const [step, of] = text(document.querySelector('.steps')).match(/\d+/g) || [];
        if (step && step === of) form.querySelector('input[type=submit][name=commit]')?.setAttribute('data-intern-action', 'submit');
      },
      custom: e => !!e?.matches?.('.select2-selection') && !!selectOf(e),
      choose,
      options: list,
      async script({setMessage}) {
        // Proposes the step's Continue (never "Save as Draft" or Cancel, which are links): the runtime records it, and only the
        // desktop clicks it after verifying every field.
        const buttons = [...(root()?.querySelectorAll('input[type=submit], button[type=submit]') || [])].filter(visible);
        if (buttons.length === 1) R.call(buttons[0], 'click', []);
        else setMessage('complete-manually');
      },
    };
  });
})();
