/* NUS TalentConnect (nus-talentconnect.app.kinobi.asia): Kinobi's job board for NUS students. An "Easy Apply" job opens one form under
   the posting: a résumé and an optional cover letter picked from those saved in your TalentConnect account, your motivation, the
   employer's screening questions and the platform's declarations. An "external job" never gets here: the desktop opens the employer's
   own link instead, and stops at TalentConnect's sign-in page, which only you can pass (NUS sign-in with MFA) (service.py).
   fill:'direct' writes approved values into the text boxes and ticks the boxes; this file names the controls and picks options in the
   site's dropdowns. It never uploads: a new résumé goes through TalentConnect's résumé parser, so you upload it there once yourself.
   Submit is only proposed; the desktop presses it after verifying every field. */
(() => {
(globalThis.internAdapters ||= []).push(R => {
  const text = e => (e?.innerText || e?.textContent || '').trim().replace(/\s+/g, ' ');
  const norm = v => String(v ?? '').trim().replace(/\s+/g, ' ').toLowerCase();
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  const until = async (ready, ms = 1500) => { for (let t = 0; t < ms && !ready(); t += 50) await pause(50); return !!ready(); };
  const form = () => document.querySelector('#application_form form');

  // Dropdown: a Vuetify v-select, a read-only input whose list renders only while open, from the slot that owns it (aria-owns).
  // Seen live: a click on the slot opens it, Escape on the input closes it. An empty list shows "No data available", which is no option.
  const select = e => !!e?.matches?.('#application_form .v-select input[readonly]');
  const slot = e => e.closest('.v-input__slot');
  const shown = e => text(e.closest('.v-select__selections'));  // The picked item's title; the download button beside it has no text.
  const items = e => [...(document.getElementById(slot(e).getAttribute('aria-owns'))?.querySelectorAll('[role=option]:not([aria-disabled=true])') || [])];
  const itemText = i => text(i.querySelector('.v-list-item__title') || i);
  const close = e => e.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', code: 'Escape', keyCode: 27, which: 27, bubbles: true}));
  async function list(e) {
    if (slot(e).getAttribute('aria-expanded') !== 'true') slot(e).click();
    await until(() => items(e).length);
    return items(e);
  }
  async function pick(e, p) {
    if (norm(shown(e)) === norm(p.value) || shown(e) && !p.replace) return false;  // Never replace a choice it did not make.
    const option = (await list(e)).find(i => norm(itemText(i)) === norm(p.value));
    if (!option) { close(e); return false; }
    option.click();
    return until(() => norm(shown(e)) === norm(p.value));
  }
  async function choices(e) {
    const seen = (await list(e)).map(itemText);
    close(e);
    return seen;
  }

  return {
    id: 'talentconnect', name: 'NUS TalentConnect', fill: 'direct',
    pattern: /^https:\/\/nus-talentconnect\.app\.kinobi\.asia\/jobs\/[^/?#]+/,
    open: '[data-tour="jobs.job-detail.easy-apply-button"]',
    annotate() {
      const f = form();
      if (!f) return;
      // data-intern-* attributes are read by core/automation/scan.js; the site renders nothing from them.
      // ponytail: "Select Resume" offers only "Upload Your Resume" at NUS, already chosen; a TalentConnect-built résumé option is left to you.
      f.querySelectorAll('.v-input--radio-group').forEach(g => g.setAttribute('data-intern-skip', ''));
      for (const e of f.querySelectorAll('.v-select input[readonly]')) {
        e.setAttribute('data-intern-kind', 'combobox');
        e.setAttribute('data-intern-value', shown(e));
      }
      // Each question's label sits in a row above its control, with a required star beside it rather than in it. The motivation box's
      // label names another control (for="resume"), so a label is matched to the control under it, not by its for.
      for (const label of f.querySelectorAll('.mb-1 > label')) {
        const box = label.parentElement.parentElement, title = text(label);
        const star = label.parentElement.querySelector(':scope > .error--text') ? ' *' : '';
        const controls = [...box.querySelectorAll('input:not([type=hidden]),textarea')].filter(e => !e.closest('[data-intern-skip]'));
        // A multiple-choice screening question is a box per option: each is asked as "Question — Option".
        if (controls.length > 1 && controls.every(e => e.type === 'checkbox')) controls.forEach(e => e.setAttribute('data-intern-label', `${title} — ${text(e.labels[0])}`));
        else if (controls.length === 1) controls[0].setAttribute('data-intern-label', title + star);
      }
      // Declarations ("Please confirm that you have re-checked the job description…"), each required.
      for (const term of f.querySelectorAll('.application-term-declaration')) term.querySelector('input[type=checkbox]')?.setAttribute('data-intern-label', text(term.querySelector('.application-term-text')) + ' *');
    },
    custom: select,
    choose: (e, p) => pick(e, p),
    options: e => select(e) ? choices(e) : [],
    async script({setMessage}) {
      // Proposes Submit Application: the runtime records it, and only the desktop clicks it after verifying every field.
      const submit = [...(form()?.querySelectorAll('button') || [])].find(b => /^submit application$/i.test(text(b)));
      if (submit) R.call(submit, 'click', []);
      else setMessage('complete-manually');
    },
  };
});
})();
