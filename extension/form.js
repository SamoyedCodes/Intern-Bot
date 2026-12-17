/* Reading one run's form (scan) and the site's review page (reviewSummary), with a saved draft's rows in the profile's order.
   Loaded before runtime.js. */
globalThis.internForm = ({config, hooks, handles, keys, report, site, stop}) => {
  const {normalize, same, helpers} = globalThis.internShared;
  const {visible} = helpers;
  const {UPLOADS, RECEIPTS, receiptName, uploadKey, verifiedUploads, hex, acceptedUpload} = globalThis.internUploads;
  function alignRows(fields) {
    if (!hooks.alignRows) return fields;
    // A saved draft lists its websites in Workday's own order, each with "https://" added (seen on Tencent); the rows are the ones
    // profile_rows() in answers.py names, in its order.
    const web = config.profile.websiteData || {},
      site = u =>
        normalize(String(u || ''))
          .replace(/^https?:\/\//, '')
          .replace(/\/$/, '');
    for (const [group, data, labels, property] of [
      ['experience', 'jobData', ['company', 'employer'], 'company'],
      ['education', 'educationData', ['school or university', 'school'], 'school'],
      // Saved languages come back in Workday's order too; refilled by position, two rows swap and both report a duplicate that blocks the page.
      ['language_proficiency', 'languageData', ['language'], 'language'],
      ['websites', '', ['url'], 'url'],
    ]) {
      const rows =
          group === 'websites' ? [web.linkedin, web.github, web.personal].filter(Boolean).map(url => ({url})) : config.profile[data] || [],
        groups = new Map(),
        mapping = new Map(),
        used = new Set();
      const name = group === 'websites' ? site : normalize,
        loosely = ['language_proficiency', 'websites'].includes(group);
      for (const field of fields.filter(f => f.group === group)) {
        if (!groups.has(field.row)) groups.set(field.row, []);
        groups.get(field.row).push(field);
      }
      for (const [index, values] of groups) {
        const identity = values.find(f => labels.includes(normalize(f.label)));
        if (!identity || !identity.value) continue;
        // A language picked from Workday's list may be worded unlike the profile ("Chinese (Mandarin)" on Keppel), so it matches as an option does.
        let candidates = rows
          .map((row, i) => ({row, i}))
          .filter(
            ({row}) =>
              name(row[property]) === name(identity.value) ||
              (group === 'language_proficiency' && (same(identity.value, row[property]) || same(row[property], identity.value))),
          );
        const title = values.find(f => normalize(f.label) === 'job title');
        if (candidates.length > 1 && title?.value)
          candidates = candidates.filter(({row}) => normalize(row.jobTitle) === normalize(title.value));
        // An unmatched language or website keeps its position (below) rather than counting as an extra row.
        if (loosely && (candidates.length !== 1 || used.has(candidates[0].i))) continue;
        const match = candidates.length === 1 && !used.has(candidates[0].i) ? candidates[0].i : rows.length + index;
        mapping.set(index, match);
        used.add(match);
      }
      for (const [index, values] of groups) {
        if (!mapping.has(index)) {
          const remaining = rows.findIndex((_, i) => !used.has(i));
          mapping.set(index, remaining < 0 ? rows.length + index : remaining);
          used.add(mapping.get(index));
        }
        for (const field of values) {
          if (field.key) field.key = field.key.replace(`${group}:${field.row}:`, `${group}:${mapping.get(index)}:`);
          field.row = mapping.get(index);
        }
      }
    }
    return fields;
  }
  async function scan() {
    handles.clear();
    // A native adapter names its form where one application spans several (Shopee's five, one per section).
    const own = site?.root?.();
    const formRoots = own ? [own] : [...document.querySelectorAll('form')].filter(e => visible(e) && !e.parentElement.closest('form'));
    if (formRoots.length > 1) report('browser', 'More than one form is present. Choose a single application form before autofilling.');
    const root = config.adapter === 'account' ? internAccount.controls().root : formRoots.length === 1 ? formRoots[0] : document;
    if (formRoots.length > 1 && config.adapter !== 'account') {
      stop();
      return [];
    }
    await site?.annotate?.(root); // May open what the scan must see (SuccessFactors' collapsed sections).
    const roots = [root];
    // A control a native adapter marked in a dialog over the form (Eightfold's consent before it reads your résumé) is scanned too,
    // and so is one in a part of the page it names (ByteDance's privacy box in the footer).
    if (root !== document)
      for (const d of document.querySelectorAll('[role=dialog],[aria-modal=true],[data-intern-root]'))
        if (!d.contains(root) && !root.contains(d) && visible(d) && d.querySelector('[data-intern-kind]')) roots.push(d);
    for (let i = 0; i < roots.length; i++)
      for (const element of roots[i].querySelectorAll('*')) if (element.shadowRoot) roots.push(element.shadowRoot);
    const fields = roots.flatMap((root, index) =>
      scanInternFields(root).map(f => {
        const element = root.querySelector(f.selector),
          selector = `control:${handles.size}`;
        handles.set(selector, element);
        f.selector = selector;
        // A control inside a web component (SuccessFactors' date picker) belongs to the row its outermost host sits in;
        // there its key is the row's, since the component's own id changes with every render.
        let host = root.host;
        while (host?.getRootNode().host) host = host.getRootNode().host;
        const group = host?.closest('[data-intern-group]');
        if (group) {
          f.group = group.getAttribute('data-intern-group');
          f.row = Math.max(
            0,
            [...group.querySelectorAll('[data-intern-row]')].findIndex(r => r.contains(host)),
          );
          f.key = f.key.replace(/^:0:/, `${f.group}:${f.row}:`);
        } else if (index) f.key = (root.host ? `shadow:${root.host.id || index}` : 'dialog') + ':' + f.key;
        keys.set(element, f.key);
        f.file_digest = '';
        return f;
      }),
    );
    for (const field of fields.filter(f => f.kind === 'file')) {
      const e = handles.get(field.selector),
        selected = e.files?.[0];
      const uploadContainer = e.closest(UPLOADS);
      const proof = uploadContainer && verifiedUploads.get(uploadKey(uploadContainer)),
        receipts = uploadContainer?.querySelectorAll(RECEIPTS);
      const receipt = receipts?.length === 1 ? receipts[0] : null;
      // In a named slot, a rebuilt receipt with the proven file name is the same document (SuccessFactors rebuilds its form after an upload).
      if (
        proof?.receipt &&
        !proof.receipt.isConnected &&
        receipt &&
        uploadContainer.getAttribute('data-intern-upload') &&
        receiptName(receipt) === proof.name
      )
        proof.receipt = receipt;
      if (proof?.receipt && proof.receipt !== receipt) {
        field.invalid = true;
        continue;
      }
      if (proof && receipt && !field.invalid && receiptName(receipt) === proof.name) {
        if (!proof.receipt) proof.receipt = receipt;
        // A receipt-only upload (Monee clears its input) reads back as the file it proves, so the review shows and accepts it.
        if (proof.receipt === receipt) {
          field.file_digest = proof.digest;
          field.value ||= proof.name;
        }
      }
      if (selected) {
        const digest = hex(await crypto.subtle.digest('SHA-256', await selected.arrayBuffer()));
        field.file_digest = e.files.length === 1 ? digest : '';
        field.invalid = field.invalid || !acceptedUpload(e, selected);
      }
    }
    return alignRows(fields);
  }
  function reviewSummary() {
    const root = document.querySelector('[data-automation-id=applyFlowReviewPage]');
    if (!root)
      return [...document.querySelectorAll('[data-automation-id="reviewField"],dl>dt')].filter(visible).map(e => ({
        label: (e.querySelector('label,dt')?.textContent || (e.tagName === 'DT' ? e.textContent : '')).trim(),
        value: (
          e.querySelector('dd,[data-value]')?.textContent ||
          (e.tagName === 'DT' ? e.nextElementSibling?.textContent : '') ||
          ''
        ).trim(),
        group: e.getAttribute('data-group') || '',
        row: Number(e.getAttribute('data-row') || 0),
      }));
    const result = [],
      seen = new Set();
    const add = (label, value, node) => {
      if (!node || !visible(node) || seen.has(node)) return;
      seen.add(node);
      const container = node.closest(
        '[aria-labelledby="Work-Experience-section"],[aria-labelledby="Education-section"],[aria-labelledby="Languages-section"],[aria-labelledby="Websites-section"]',
      );
      const group =
        {
          'Work-Experience-section': 'experience',
          'Education-section': 'education',
          'Languages-section': 'language_proficiency',
          'Websites-section': 'websites',
        }[container?.getAttribute('aria-labelledby')] || '';
      const rows = container
        ? [
            ...container.querySelectorAll(
              '[role=group][aria-labelledby$="-panel"],[aria-labelledby^="Websites-"][aria-labelledby$="-panel"]',
            ),
          ]
        : [];
      if (group === 'education' && normalize(label) === 'to (actual or expected)') label = 'To';
      result.push({
        label,
        value: normalize(value) === 'no response' ? '' : value,
        group,
        row: Math.max(
          0,
          rows.findIndex(r => r.contains(node)),
        ),
        layout: 'workday',
      });
    };
    for (const label of root.querySelectorAll('label[for]')) {
      const value = label.parentElement.querySelector(`#${CSS.escape(label.htmlFor)}`);
      if (value) add(label.innerText, value.innerText.trim(), value);
    }
    for (const label of root.querySelectorAll('[id^="rich-label"]')) {
      const value = label.nextElementSibling;
      if (value)
        add(
          label.innerText,
          value.querySelector('ul') ? [...value.querySelectorAll('li')].map(e => e.innerText.trim()).join('; ') : value.innerText.trim(),
          value,
        );
    }
    // Tencent titles its name section "Name".
    for (const id of ['Legal-Name-section', 'Name-section', 'Address-section', 'Email-Address-section', 'Phone-section']) {
      const section = root.querySelector(`[aria-labelledby="${id}"]`),
        value = section?.querySelector('span[id]');
      if (value) add(section.querySelector('h4').innerText, value.innerText.trim(), value);
    }
    const skills = root.querySelector('[data-automation-id=skills]');
    if (skills) add('Skills', [...skills.querySelectorAll('li')].map(e => e.innerText.trim()).join('; '), skills);
    const resume = root.querySelector('[aria-labelledby^="Resume"][aria-labelledby$="-section"]');
    if (resume)
      add(
        // Named by its heading: ASML's Workday titles the section "Resume (Required) and Cover Letter", like its upload's label.
        resume.querySelector('h2,h3,h4')?.innerText.trim() || 'Resume/CV',
        [...resume.querySelectorAll('[data-automation-id=file-upload-item-name]')].map(e => e.innerText.trim()).join('; '),
        resume,
      );
    return alignRows(result);
  }
  return {scan, reviewSummary};
};
