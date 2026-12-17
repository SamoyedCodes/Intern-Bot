/* Sending a run's approved files to the page's upload controls, and proving the site received them. Loaded before runtime.js. */
globalThis.internUploads = (() => {
  const {helpers, wait: pause} = globalThis.internShared;
  const {visible} = helpers;
  // Workday clears the file input after upload; bind its digest to that exact receipt for this document.
  // A native adapter can name its upload slot (data-intern-upload="Resume"), so the proof survives a site that rebuilds its form.
  const verifiedUploads = new Map(),
    uploadKey = c => c.getAttribute('data-intern-upload') || c;
  // Native adapters (extension/adapters/*.js) mark their own upload widgets and receipts the same way.
  // Greenhouse's job board (job-boards.greenhouse.io) replaces its file input with the file's name once one is chosen.
  const UPLOADS =
    '[data-automation-id=resumeUpload],[aria-labelledby^="Resume"][aria-labelledby$="-section"],[data-intern-upload],[role=group][aria-labelledby^="upload-label-"]';
  const RECEIPTS = '[data-automation-id=file-upload-item],[data-intern-receipt],.file-upload__filename';
  const receiptName = r =>
    r.getAttribute('data-intern-receipt') ||
    (r.querySelector('[data-automation-id=file-upload-item-name]') || r).textContent.trim();
  // That board sends a file only once its upload settings (presigned_fields) have loaded; one chosen sooner fails with
  // "Cannot read properties of undefined (reading 'uploadFile')" and leaves the name shown with no input to send it again.
  // ponytail: reads the fetch from resource timing; a hook on the site's own state if Greenhouse renames the endpoint.
  const uploadReady = async container => {
    if (!container?.matches('[aria-labelledby^="upload-label-"]')) return;
    const loaded = () => performance.getEntriesByType('resource').some(r => r.name.includes('/presigned_fields'));
    for (let i = 0; i < 100 && !loaded(); i++) await pause(100);
    await pause(300);
  };
  const hex = buffer => [...new Uint8Array(buffer)].map(b => b.toString(16).padStart(2, '0')).join('');
  // The approved file the desktop sent with the run, or null for any other.
  function fileFor(config, base64, name) {
    const descriptor = Object.values(config.files || {}).find(f => f.fileName === name && f.resumeBase64 === base64);
    if (!descriptor) return null;
    return new File([Uint8Array.from(atob(base64), c => c.charCodeAt(0))], name, {type: descriptor.mime});
  }
  // Whether the site shows this selected file as received.
  function acceptedUpload(e, selected) {
    const container =
      e.closest('[data-automation-id=resumeUpload],#s3_upload_for_resume,[data-upload],[data-intern-upload]') ||
      e.closest('label') ||
      e.parentElement;
    const receipts = [
      ...container.querySelectorAll(
        '[data-automation-id=file-upload-successful],.file-upload-success,.filename,.ashby-application-form-input-file-item-name,[role=status],[data-intern-receipt]',
      ),
    ];
    return receipts.some(
      r =>
        visible(r) &&
        (r.getAttribute('data-automation-id') === 'file-upload-successful' ||
          // A native adapter's receipt (Avature shows the chosen file's name; the file goes up with the step's Continue).
          (r.matches('.filename,.ashby-application-form-input-file-item-name,[data-intern-receipt]') &&
            r.textContent.includes(selected.name)) ||
          (r.textContent.includes(selected.name) && /uploaded|attached|complete|success/i.test(r.textContent))),
    );
  }
  // One run's upload(file, control, open), given what it uses of the runtime.
  function upload({config, changed, live, policies, proposals, report, uploading}) {
    const sent = new WeakMap(); // File input → when this runtime last sent it a file, and how often.
    // open: resolves the input that takes the file, for a scanned control that only opens it (SuccessFactors' attach popup).
    // It is called only when a file is actually sent, and that input then replaces the receipt's document in place.
    async function upload(file, e, open = null) {
      if (!e || !live() || uploading.has(e)) return false;
      const p = policies.get(e);
      if (!p) {
        proposals.set(e, {key: 'files', value: file});
        return false;
      }
      if (p.omit || p.value == null) return false; // Left blank on purpose, or unanswered: verification asks for it.
      const descriptor = config.files?.[p.value];
      if (!descriptor) {
        report('profile', 'Choose a supported resume or cover letter file.', p.key);
        return false;
      }
      const chosen = fileFor(config, descriptor.resumeBase64, descriptor.fileName);
      if (!chosen) return false;
      const accepts = input => {
        const accepted =
          input.accept
            ?.split(',')
            .map(x => x.trim().toLowerCase())
            .filter(Boolean) || [];
        if (
          accepted.length &&
          !accepted.some(
            a =>
              a === descriptor.mime ||
              a === '.' + descriptor.fileName.split('.').pop().toLowerCase() ||
              (a.endsWith('/*') && descriptor.mime.startsWith(a.slice(0, -1))),
          )
        ) {
          report('profile', 'The form does not accept this document type. Choose a matching file.', p.key);
          return false;
        }
        return true;
      };
      if (!open && !accepts(e)) return false;
      if (!open && e.files?.length) {
        const digest = await crypto.subtle.digest('SHA-256', await e.files[0].arrayBuffer());
        if (!live()) return false;
        if (e.files.length !== 1 || hex(digest) !== descriptor.digest) {
          report('conflict', 'An existing upload differs from the selected file.', p.key);
          return false;
        }
        // A site can reject a file it wasn't ready for (Greenhouse loads its upload settings after the page): send ours once more.
        // A file an earlier fill of this page left unaccepted has no record here (seen live on Greenhouse, filled directly), so it is sent again too.
        const last = sent.get(e);
        if (acceptedUpload(e, e.files[0]) || (last && (last.tries > 1 || performance.now() - last.at < 5000))) return true;
      }
      const container = e.closest(UPLOADS);
      const receipt = container?.querySelector(RECEIPTS),
        proof = container && verifiedUploads.get(uploadKey(container));
      // The site may still be processing this exact file (Monee parses it; Workday shows it loading, with no delete button yet); sending it again would duplicate it.
      if (!proof?.receipt && proof?.digest === descriptor.digest && performance.now() - proof.at < 30000) return false;
      if (receipt) {
        if (proof?.receipt === receipt && proof.digest === descriptor.digest) return true;
        const remove = receipt.querySelector('button[data-automation-id=delete-file]');
        // A receipt with this file's own name is our upload from an earlier session, with no proof left of its bytes (ASML's
        // Workday keeps it in the reopened draft): it is sent again. Any other saved file needs your approval to replace.
        const ours = receiptName(receipt) === descriptor.fileName;
        if (!(p.replace || ours) || (!remove && !open)) {
          report(
            'conflict',
            'The existing uploaded document must be checked manually, or approve the selected file as its replacement.',
            p.key,
          );
          return false;
        }
        if (remove) {
          uploading.add(e);
          try {
            remove.click();
            for (let i = 0; i < 20 && receipt.isConnected && live(); i++) await pause(100);
            if (!live() || receipt.isConnected || !e.isConnected || container.querySelector('[data-automation-id=file-upload-item]'))
              return false;
          } finally {
            uploading.delete(e);
          }
        }
      }
      let input = e;
      if (open) {
        uploading.add(e);
        try {
          input = await open();
        } finally {
          uploading.delete(e);
        }
        if (!input || !live() || !accepts(input)) return false;
      }
      if (container) {
        uploading.add(e);
        try {
          await uploadReady(container);
        } finally {
          uploading.delete(e);
        }
        if (!live() || !input.isConnected) return false;
        verifiedUploads.set(uploadKey(container), {
          digest: descriptor.digest,
          name: descriptor.fileName,
          receipt: null,
          at: performance.now(),
        });
      }
      sent.set(e, {at: performance.now(), tries: (sent.get(e)?.tries || 0) + 1});
      const transfer = new DataTransfer();
      transfer.items.add(chosen);
      input.files = transfer.files;
      input.dispatchEvent(new Event('input', {bubbles: true}));
      input.dispatchEvent(new Event('change', {bubbles: true}));
      changed();
      return true;
    }
    return upload;
  }
  return {UPLOADS, RECEIPTS, receiptName, uploadKey, verifiedUploads, hex, acceptedUpload, fileFor, upload};
})();
