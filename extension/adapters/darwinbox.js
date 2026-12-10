/* Darwinbox (<company>.darwinbox.com/ms/candidatev2): each employer has its own host and its own candidate login. A job's
   Apply Now leads to the sign-in page, then to its application at /main/applications/<id>. The account flow (accounts.js) signs
   in; fill:'direct' lets the runtime write approved values into the form, whose inputs sit inside dbx-* web components. */
(() => {
  (globalThis.internAdapters ||= []).push(R => ({
    id: 'darwinbox',
    name: 'Darwinbox',
    fill: 'direct',
    pattern: /^https:\/\/[a-z0-9-]+\.darwinbox\.(?:com|in)\/ms\/candidatev2\/main\/(?:careers\/jobDetails|applications)\//,
    open: '[data-testid=job-details-apply-now-btn]',
    async script({setMessage}) {
      setMessage('complete-manually');
    },
  }));
})();
