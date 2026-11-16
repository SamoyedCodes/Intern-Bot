/* ByteDance (jobs.bytedance.com): the application form joinbytedance.com's "Apply to this job" opens, at /<lang>/resume/<id>/apply
   once you are signed in. It is the platform TikTok's careers site runs on (seen live: the same atsx sign-in markup), so the
   extracted TikTok script fills it; that script's own pattern names only TikTok's hosts.
   ponytail: sign-in is yours. Its button and agreement box sit outside the form, so accounts.js reads the page as unfamiliar and
   the desktop hands it over; teach accounts.js this layout if you want the saved login typed for you. */
(() => {
(globalThis.internAdapters ||= []).push(R => ({
  ...createSpeedyAdapters(R).find(a => a.id === 'tiktok'),
  id: 'bytedance', name: 'ByteDance',
  pattern: /^https:\/\/jobs\.bytedance\.com\/(?:[a-z-]+\/)?resume\/\d+\/apply/,
}));
})();
