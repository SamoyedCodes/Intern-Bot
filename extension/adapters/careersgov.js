/* Careers@Gov HR Portal (www.careers.hrp.gov.sg): the SAP UI5 apps Careers@Gov's Apply hands over to. ZGERCFA004 shows the job and
   its Apply Now; ZGERCFA003 is the application, one long page drawn from your Careers@Gov profile (contact, ID, experience,
   qualifications, attachments already in the account) with a few questions of its own. Sign-in is the hrp.gov.sg CAS page
   accounts.js reads (password, reCAPTCHA, then an authenticator code); the desktop keeps that session for later runs.
   fill:'direct' writes approved values into plain inputs; this file names the controls, picks dropdown options and presses
   buttons the way UI5 hears them. Submit is only proposed; the desktop presses it after verifying every field. */
(() => {
  (globalThis.internAdapters ||= []).push(R => {
    const {norm, text, pause, rendered} = R;
    // SAP UI5 buttons fire their press on a whole pointer sequence; a bare click() does nothing. Pressed while the portal is still making
    // its startup calls, Apply Now answers "An unexpected error has occurred", so the page's requests have to go quiet first.
    // Requests are only listed once they finish, and the job page's AppActionSet (what Apply Now does for you) can take 4 s: pressed before
    // it answers, Apply Now does nothing (seen live signed in: the page was quiet for 1.2 s at 6 s, the answer came at 7.1 s).
    const answered = () =>
      !/zgercfa004/i.test(location.pathname) || performance.getEntriesByType('resource').some(r => /\/AppActionSet\b/.test(r.name));
    const press = async e => {
      let count = -1,
        since = performance.now();
      for (const end = performance.now() + 15000; performance.now() < end; await pause(100)) {
        const n = performance.getEntriesByType('resource').length;
        if (n !== count) {
          count = n;
          since = performance.now();
        }
        if (performance.now() - since > 1200 && answered() && !document.querySelector('.sapUiLocalBusyIndicator,.sapMBusyIndicator')) break;
      }
      // UI5 draws the job page again once its route settles, so the button found earlier may be gone: the one with its id stands in.
      if (!e.isConnected) e = document.getElementById(e.id);
      if (!e) return;
      tap(e);
      // SUBMIT only opens the Submission Declaration (consent to check and share your data, and that it is true); its I AGREE sends the
      // application you approved. The portal then takes ~25 s before its "Job application submitted" (registry.json receipt).
      if (/^submit$/i.test(e.innerText.trim())) {
        for (let t = 0; t < 100; t++, await pause(100)) {
          const agree = [...document.querySelectorAll('.sapMDialog')]
            .filter(d => /submission declaration/i.test(d.innerText))
            .flatMap(d => [...d.querySelectorAll('button')])
            .find(b => /^i agree$/i.test(b.innerText.trim()));
          if (agree) return tap(agree);
        }
      }
    };
    function tap(e) {
      const r = e.getBoundingClientRect(),
        at = {
          bubbles: true,
          cancelable: true,
          composed: true,
          view: window,
          button: 0,
          clientX: r.x + r.width / 2,
          clientY: r.y + r.height / 2,
          pointerId: 1,
          pointerType: 'mouse',
          isPrimary: true,
        };
      e.dispatchEvent(new PointerEvent('pointerdown', {...at, buttons: 1}));
      e.dispatchEvent(new MouseEvent('mousedown', {...at, buttons: 1}));
      e.focus();
      e.dispatchEvent(new PointerEvent('pointerup', at));
      e.dispatchEvent(new MouseEvent('mouseup', at));
      e.dispatchEvent(new MouseEvent('click', at));
    }
    const setValue = (e, value) => Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, value);
    const key = (e, k) => {
      for (const type of ['keydown', 'keyup'])
        e.dispatchEvent(
          new KeyboardEvent(type, {
            key: k,
            code: k,
            keyCode: k === 'Enter' ? 13 : 27,
            which: k === 'Enter' ? 13 : 27,
            bubbles: true,
            cancelable: true,
          }),
        );
    };

    // Dropdown: a sap.m.ComboBox, whose inner input takes typed text, autocompletes it to an option and keeps it on Enter (seen live:
    // "n" became "No"). Its list opens from the arrow in the static popup area. Pressing an option there did not take.
    const combo = e => !!e?.matches?.('.sapMComboBox input[role=combobox], [id$="--cbFileType-inner"]');
    const items = () => [...document.querySelectorAll('#sap-ui-static [role=option]')].filter(rendered).map(text);
    let attachmentsExpanded = false;
    let wantedResume = '';
    const uploadDialog = () => [...document.querySelectorAll('.sapMDialog')].find(d => rendered(d) && /upload file/i.test(d.innerText));
    const uploadedResume = () => [...(uploadDialog()?.querySelectorAll('a') || [])].find(a => norm(text(a)) === norm(wantedResume));
    const closeUpload = () => uploadDialog()?.querySelector('[aria-label="Decline"]');
    const attachmentsReady = () => {
      const more = document.querySelector('[id$="--_frag_UD_ltAttachments-trigger"]');
      if (!rendered(more)) return true; // UI5 leaves its old count in a hidden trigger after all items are visible.
      const count = text(more).match(/\[\s*(\d+)\s*\/\s*(\d+)\s*\]/);
      return !count || Number(count[1]) >= Number(count[2]);
    };
    async function pick(e, p) {
      if (norm(e.value) === norm(p.value) || (e.value && !p.replace)) return false; // Never replace a choice it did not make.
      e.focus();
      setValue(e, String(p.value));
      e.dispatchEvent(new InputEvent('input', {bubbles: true, data: String(p.value), inputType: 'insertText'}));
      await pause(500);
      key(e, 'Enter');
      await pause(400);
      e.blur();
      if (norm(e.value) === norm(p.value)) return true;
      // Typed text it could not match is not an answer: cleared and committed the same way. Escape would put the typed text back
      // (UI5 reverts to the value last committed), seen live as "Singapore Citizen" left in ID type, outlined in red.
      e.focus();
      setValue(e, '');
      e.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'deleteContentBackward'}));
      key(e, 'Enter');
      e.blur();
      return false;
    }
    async function choices(e) {
      const arrow = document.getElementById(e.id.replace(/-inner$/, '-arrow'));
      if (!arrow) return [];
      await press(arrow);
      for (let t = 0; t < 15 && !items().length; t++) await pause(100);
      const seen = items();
      key(e, 'Escape');
      return seen;
    }

    return {
      id: 'careersgov',
      name: 'Careers@Gov',
      fill: 'direct',
      press,
      root: () => uploadDialog() || null,
      classify: e => (e === closeUpload() ? 'next' : ''),
      busy: () => {
        const dialog = uploadDialog();
        if (!dialog || !wantedResume) return false;
        const type = dialog.querySelector('[id$="--cbFileType-inner"]'),
          file = dialog.querySelector('input[type=file]');
        return (norm(type?.value) === 'resume' && !file) || (!!file?.files?.length && !uploadedResume());
      },
      pattern: /^https:\/\/www\.careers\.hrp\.gov\.sg\/sap\/bc\/ui5_ui5\/sap\/zgercfa00[34]\//i,
      // The job page shows Apply Now twice: under the title and in a toolbar pinned to the bottom.
      open: '[id$="--applyButtonJDO"]',
      section: () => (/zgercfa004/i.test(location.pathname) ? 'Job' : uploadDialog() ? 'Resume attachment' : 'Application form'),
      async annotate() {
        // The application draws its fields seconds after the page arrives, and your portal profile's values after them; its first scan
        // waits for both. Filled before the values came, the portal's own name was overwritten unseen ("Chua Benson" became the saved
        // "Benson Chua") where the next pass, a little slower, saw the two differ and asked.
        if (/zgercfa003/i.test(location.pathname)) {
          const named = () => !!document.querySelector('[id$="--ipName-inner"]')?.value;
          let count = -1,
            since = performance.now();
          for (const end = performance.now() + 6000; performance.now() < end; await pause(100)) {
            const n = document.querySelectorAll('.sapMInputBase input[aria-labelledby]').length;
            if (n !== count) {
              count = n;
              since = performance.now();
            }
            if (n && named() && performance.now() - since > 700) break;
          }
          // UI5 initially shows four saved attachments; the fifth may be the resume. Expose the complete list for inspection.
          const more = document.querySelector('[id$="--_frag_UD_ltAttachments-trigger"]'),
            attachmentCount = text(more).match(/\[\s*(\d+)\s*\/\s*(\d+)\s*\]/);
          if (
            !attachmentsExpanded &&
            more &&
            rendered(more) &&
            attachmentCount &&
            Number(attachmentCount[1]) < Number(attachmentCount[2])
          ) {
            attachmentsExpanded = true;
            tap(more);
            await R.until(attachmentsReady, 1500);
          }
        }
        // data-intern-* attributes are read by core/automation/scan.js and runtime.js; the site renders nothing from them.
        for (const e of document.querySelectorAll('.sapMInputBase input, .sapMInputBase textarea')) {
          // Section titles ("My Information", "Attachment(s)") are drawn as read-only inputs.
          if (e.readOnly && !e.getAttribute('aria-labelledby')) {
            e.setAttribute('data-intern-skip', '');
            continue;
          }
          const label = document.getElementById((e.getAttribute('aria-labelledby') || '').split(/\s+/)[0]);
          // A required label is starred by CSS on .sapMLabelRequired, not in its text.
          if (label)
            e.setAttribute('data-intern-label', text(label).replace(/\s*:$/, '') + (label.matches('.sapMLabelRequired') ? ' *' : ''));
        }
        // Contact number: a calling-code dropdown beside an unlabelled number box, both under one required label.
        const code = document.querySelector('[id$="--countryCodeCombo-inner"]'),
          phone = document.querySelector('[id$="--idCBPDPhone-inner"]');
        if (code) {
          code.setAttribute('data-intern-kind', 'tel');
          code.setAttribute('data-intern-label', 'Country phone code *');
        }
        if (phone) {
          phone.setAttribute('data-intern-kind', 'tel');
          phone.setAttribute('data-intern-label', 'Contact number *');
          if (code) phone.setAttribute('data-intern-split-phone', '');
        }
        const fileType = document.querySelector('[id$="--cbFileType-inner"]');
        if (fileType) {
          fileType.setAttribute('data-intern-kind', 'combobox');
          fileType.setAttribute('data-intern-label', 'Resume attachment file type *');
        }
        const dialog = uploadDialog(),
          upload = dialog?.querySelector('[id$="--ucUploadSupportDoc"]'),
          file = dialog?.querySelector('input[type=file]');
        if (upload) upload.setAttribute('data-intern-upload', 'careersgov-resume');
        if (file) file.setAttribute('data-intern-label', 'Resume *');
        dialog?.querySelector('[id$="-fu_input-inner"]')?.setAttribute('data-intern-skip', '');
        for (const receipt of upload?.querySelectorAll('a') || [])
          if (/\.(pdf|docx?)$/i.test(text(receipt))) receipt.setAttribute('data-intern-receipt', text(receipt));
        // Propose closing only after the upload shows its receipt; the engine verifies the file bytes before this action.
        if (wantedResume && uploadedResume() && closeUpload()) R.call(closeUpload(), 'click', []);
        // ponytail: the referral Yes/No keeps its "No" default unasked; a referred applicant picks Yes and names the officer by hand.
        document.querySelector('[id$="--rbReferal"]')?.setAttribute('data-intern-skip', '');
      },
      custom: combo,
      choose: (e, p) => pick(e, p),
      options: e => (combo(e) ? choices(e) : []),
      async script({setMessage, getProfile}) {
        wantedResume = (await getProfile()).resumeData?.fileName || '';
        if (!R.live()) return;
        const dialog = uploadDialog();
        if (dialog) {
          if (uploadedResume() && closeUpload()) R.call(closeUpload(), 'click', []);
          else setMessage('complete-manually');
          return;
        }
        if (!attachmentsReady()) {
          await R.until(attachmentsReady, 5000);
          if (!R.live()) return;
          if (!attachmentsReady()) {
            R.report('browser', 'The portal is still loading saved attachments. Resume to check them before uploading another document.');
            setMessage('complete-manually');
            return;
          }
        }
        const resume = wantedResume,
          attachments = document.querySelector('[id$="--UploadStep"]');
        if (resume && attachments && ![...attachments.querySelectorAll('a')].some(a => norm(text(a)) === norm(resume))) {
          const add = [...attachments.querySelectorAll('button')].find(b => rendered(b) && /^add new$/i.test(text(b)));
          if (add && !document.querySelector('.sapMDialog')) {
            tap(add);
            setMessage('complete-manually');
            return;
          }
          R.report(
            'profile',
            `The HR Portal's saved attachments do not include "${resume}". Add the selected resume under Attachment(s), then resume.`,
          );
          setMessage('complete-manually');
          return;
        }
        const submit = [...document.querySelectorAll('button')].filter(b => rendered(b) && /^submit$/i.test(text(b)));
        if (submit.length === 1) R.call(submit[0], 'click', []);
        else setMessage('complete-manually');
      },
    };
  });
})();
