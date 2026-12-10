# Product

<!-- impeccable:product-schema 1 -->

## Platform

Native macOS desktop. PySide6 widgets and QSS, with the Nunito font bundled; form pages are painted with QPainter from read-back fields.

## Users

One student running their own internship search on their Mac today; the product may later be shared with other students. They come back daily in short sessions: paste a job URL, answer whatever the bot could not, check what it filled, submit, and keep track of where every application stands.

## Product Purpose

Intern-Bot is a local application desk. It keeps named profiles and approved answers, fills application forms in a visible Chromium window using site-specific adapters (28 extracted, plus hand-written ones for InternSG, FormSG, Eightfold and others), verifies every field it writes, and tracks each application from saved to offer. Scout finds and verifies open internships for a profile. Success: more applications sent with less retyping, and the user always knows what is waiting on them.

## Positioning

Everything runs locally and the user stays in control of submission. Field values are read back and verified; AI answers are marked unconfirmed and block automatic submission; a submission only counts on a recognised employer receipt, the employer's own "you already applied" page or the user's own confirmation.

## Operating Context

- Main areas: Applications (Up next, an application page, List with the run queue), Scout (daily scans, verified postings), Profile, Answers, Settings.
- Application states include Queued, In progress, Needs your answer, Ready for review, Submitted by you, Already applied, Interviewing, Offer, Closed; teach flows for unsupported sites.
- Keyboard-driven: ⌘N new application, ⌘R run, ⌘S save profile, ⌘5 Scout.
- Follows macOS light and dark appearance.

## Capabilities and Constraints

- Native Qt controls handle every application action. Drawn form pages show only fields Intern-Bot read back.
- Employer logins via 1Password CLI, scoped to the employer tenant; API keys and the vault token stay in the macOS keychain.
- Optional automatic account creation saves the login first, accepts required signup terms, and leaves marketing unchecked. Email verification, CAPTCHA, MFA and ambiguous account forms require the user.
- Optional AI providers (local, Claude, OpenAI, Gemini, DeepSeek, OpenAI-compatible). For matching and for organising the answer library an AI sees question wording and profile field names and replies with which saved answer or field to use; values are looked up on the Mac. Personal and legal questions are pointer-only, consents are never sent.
- Automatic submission off by default, authorized per application.

## Brand Commitments

Name: Intern-Bot. Voice: plain, factual, second person, no hype ("Answer 1 question to continue").

## Evidence on Hand

- Native screenshots with fictional records are in `docs/design/`. The approved interactive prototype lives in `docs/design-drafts/upnext/`.
- No real users, testimonials or metrics; do not invent them.

## Product Principles

1. What needs the user comes first: every screen answers "what is waiting on me?"
2. The user submits; automation never claims success it cannot verify.
3. Local and private by default; say plainly what leaves the Mac.
4. Fast repeat use beats first-run spectacle.

## Accessibility & Inclusion

Follow macOS light/dark, keyboard access for every primary action, status never carried by colour alone.
