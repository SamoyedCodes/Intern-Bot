---
name: "Intern-Bot"
description: "A native application desk that opens on what needs you next: one application answered or approved in a hero over its own form, shelves of the rest, and a List for bulk work."
colors:
  bg: "#fafafa"
  surface: "#ffffff"
  surface2: "#f4f4f5"
  border: "#d4d4d8"
  text: "#18181b"
  text2: "#52525b"
  text3: "#63636e"
  accent: "#18181b"
  accent-hover: "#3f3f46"
  on-accent: "#fafafa"
  focus: "#18181b"
  selection: "#e4e4e7"
  ready: "#18181b"
  info: "#2453c4"
  warning: "#965100"
  danger: "#b1243a"
  success: "#1d7449"
  neutral: "#63636e"
  needs: "#f59e0b"
  needs-fill: "#fff7ea"
  seg-on: "#ffffff"
  hover: "#f4f4f5"
  bg-dark: "#09090b"
  surface-dark: "#18181b"
  surface2-dark: "#27272a"
  border-dark: "#3f3f46"
  text-dark: "#fafafa"
  text2-dark: "#a1a1aa"
  text3-dark: "#8f8f99"
  accent-dark: "#fafafa"
  accent-hover-dark: "#d4d4d8"
  on-accent-dark: "#09090b"
  focus-dark: "#fafafa"
  selection-dark: "#3f3f46"
  ready-dark: "#fafafa"
  info-dark: "#60a5fa"
  warning-dark: "#fbbf24"
  danger-dark: "#f87171"
  success-dark: "#4ade80"
  neutral-dark: "#a1a1aa"
  needs-fill-dark: "#2a1d06"
  seg-on-dark: "#3f3f46"
  hover-dark: "#1f1f23"
typography:
  hero-title:
    fontFamily: "Nunito"
    fontSize: "34px"
    fontWeight: 900
  page-title:
    fontFamily: "Nunito"
    fontSize: "30px"
    fontWeight: 900
  page-role:
    fontFamily: "Nunito"
    fontSize: "24px"
    fontWeight: 900
  inspector-title:
    fontFamily: "Nunito"
    fontSize: "24px"
    fontWeight: 900
  shelf:
    fontFamily: "Nunito"
    fontSize: "18px"
    fontWeight: 900
  section:
    fontFamily: "Nunito"
    fontSize: "18px"
    fontWeight: 800
  checklist:
    fontFamily: "Nunito"
    fontSize: "15px"
    fontWeight: 900
  card-title:
    fontFamily: "Nunito"
    fontSize: "14px"
    fontWeight: 800
  body:
    fontFamily: "Nunito"
    fontSize: "13px"
    fontWeight: 600
  caption:
    fontFamily: "Nunito"
    fontSize: "12px"
    fontWeight: 600
rounded:
  control: "6px"
  rail-button: "8px"
  pane: "8px"
  card: "10px"
  poster: "10px"
  panel: "12px"
  chip: "13px"
spacing:
  tight: "4px"
  small: "8px"
  content: "12px"
  inset: "16px"
  page: "24px"
  hero: "40px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.control}"
    padding: "5px 13px"
  button-primary-hover:
    backgroundColor: "{colors.accent-hover}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.control}"
    padding: "5px 13px"
  button-secondary:
    backgroundColor: "{colors.surface2}"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
    padding: "5px 13px"
  button-ghost:
    textColor: "{colors.text2}"
    rounded: "{rounded.control}"
    padding: "5px 13px"
  button-danger:
    textColor: "{colors.danger}"
    rounded: "{rounded.control}"
    padding: "5px 13px"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
    padding: "6px 10px"
  rail:
    backgroundColor: "{colors.bg}"
    textColor: "{colors.text2}"
  rail-selected:
    backgroundColor: "{colors.surface2}"
    textColor: "{colors.text}"
    rounded: "{rounded.rail-button}"
  filter-selected:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.chip}"
    padding: "3px 10px"
  segment-selected:
    backgroundColor: "{colors.seg-on}"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
    padding: "3px 10px"
  card:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.card}"
    padding: "16px 18px 18px"
  side-panel:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.panel}"
    padding: "16px 18px"
  needs-chip:
    backgroundColor: "{colors.needs-fill}"
    textColor: "{colors.warning}"
    rounded: "{rounded.chip}"
    padding: "2px 8px"
---

# Design System: Intern-Bot

## Overview

**Creative North Star: "Up next"**

A student opens Intern-Bot to finish an application. The first screen answers one question: what needs me next? The application waiting on the student fills a hero. Its question is the headline, the answer box sits under it, and the employer's own form is drawn behind it from the fields Intern-Bot read back. Everything else waits on shelves underneath: the rest of the student's turn, what Intern-Bot is working on, and what is now the employer's turn. One click opens any application as a page: its form step by step on the left, what it needs and its one action on the right.

The look is pure zinc on near-black or near-white paper, set in Nunito, with a narrow icon rail. Ink-coloured primary buttons carry the action. Amber is kept for the student's turn. Every decision and action is a native Qt control. The drawn form pages illustrate fields that already exist; they never invent one.

**Key Characteristics:**

- One hero, one question or approval at a time, one primary action under it.
- Status as shape and tone, never colour alone: a tilted ring for a question, a flat ring for an approval, a comet for the one application being filled.
- An observable field value, question or receipt behind every claim about progress.

![Up next in light appearance. The hero asks for three answers before Marlow & Finch can continue, over its Questions step; the Up next shelf holds Lumen Analytics, Halcyon Grid and Beacon Health.](docs/design/upnext.png)

The native captures in this guide use fictional records; `tools/capture_design.py` regenerates them from a throwaway store. Use the shipping source for behavior and the prototype for intent. [Product brief](PRODUCT.md) · [Up next prototype](docs/design-drafts/upnext/index.html) · [Earlier drafts](docs/design-drafts/hayase/index.html)

## Colors

Light appearance is zinc ink on `#fafafa` paper; dark appearance is the same roles on `#09090b`. Qt palette roles and the compiled QSS follow the macOS appearance at runtime. Read current colours from `TOKENS` when painting. The drawn form pages always paint as paper (`#f4f4f5` with white boxes) in both appearances, because they show an employer's page. Chips that sit on them (`cardTag`, the step and read-back chips) are always dark, so draw marks on them in the dark tone. To introduce a reusable colour, change both `LIGHT` and `DARK` and reference its role in QSS. [Theme and shared widgets](gui/theme.py) · [Stylesheet](gui/styles.qss) · [Dark appearance](docs/design/upnext-dark.png)

| Native role | Light | Dark | Use |
| --- | --- | --- | --- |
| `bg` / `surface` / `surface2` | `#fafafa` / `#ffffff` / `#f4f4f5` | `#09090b` / `#18181b` / `#27272a` | Window paper and the rail, panels and fields, then secondary buttons, insets and the checked rail item. |
| `text` / `text2` / `text3` | `#18181b` / `#52525b` / `#63636e` | `#fafafa` / `#a1a1aa` / `#8f8f99` | Main reading, supporting information, then captions, counts and placeholders. `text2` also draws verified field bars. |
| `border` / `selection` / `hover` | `#d4d4d8` / `#e4e4e7` / `#f4f4f5` | `#3f3f46` / `#3f3f46` / `#1f1f23` | Control and panel edges, the selected table row, a hovered poster. |
| `accent` / `accent_hover` / `on_accent` | `#18181b` / `#3f3f46` / `#fafafa` | `#fafafa` / `#d4d4d8` / `#09090b` | The primary button and a checked filter chip: ink on paper, inverted in dark. |
| `focus` | `#18181b` | `#fafafa` | Keyboard focus borders. A focused primary button takes an amber border instead, since its fill is already ink. |
| `needs` / `needs_fill` | `#f59e0b` / `#fff7ea` | `#f59e0b` / `#2a1d06` | The student's turn: the question mark, the rail count, answer boxes waiting for input, flagged field bars and "Needs you" chips. |
| `seg_on` | `#ffffff` | `#3f3f46` | The checked segment of Up next / List and of "Remember for". |
| `info` / `warning` | `#2453c4` / `#965100` | `#60a5fa` / `#fbbf24` | The running comet and links, then text on amber fills and uncertain sends. |
| `danger` / `success` / `neutral` | `#b1243a` / `#1d7449` / `#63636e` | `#f87171` / `#4ade80` / `#a1a1aa` | Failure or removal, applied or confirmed, queued or closed. Pair the tone with the exact label. |

**The Amber Rule.** Amber means the student's turn and nothing else. It never fills a primary button, never decorates and is never body text on paper; text that belongs to an amber chip uses `warning`. Employer band colours on drawn pages are a fixed muted set of nine, chosen from a hash of the employer's name, so an employer keeps its colour everywhere.

## Typography

Nunito ships with the app (variable font, SIL Open Font License, `gui/fonts/`). `apply_theme` registers it at startup and the stylesheet sets it on every widget at 13 px / 600. Create titles and copy with `label(text, role)`; the text can wrap. Painted text (form pages, step buttons) takes `painter_font(size, weight)`.

| Role | Size / weight | Use |
| --- | --- | --- |
| `heroTitle` | 34 / 900 | The hero headline: the quoted question, "3 questions before Marlow & Finch can continue", "Check 5 things, then approve". |
| `pageTitle` | 30 / 900 | One destination title: "All applications", "Profile", "Settings". |
| `pageRole` / `inspectorTitle` | 24 / 900 | The role on an application page; the employer in the List inspector. |
| `shelf` / `section` | 18 / 900, 18 / 800 | Shelf names beside their `count` (13 / 800, `text3`); form sections and dialog nameplates. |
| `todoHead` / `question` | 15 / 900, 15 / 800 | "3 things need you", "Check these first"; a question card's wording. |
| `cardTitle` / `cardSub` | 14 / 800, 12 / 700 | Employer and role under a poster or mini card. |
| Body / controls | 13 / 600 | Values, statuses, fields and buttons. Buttons use 800, primary 900. |
| `caption` | 12 / 600, `text3` | Evidence, help, counts and notes under an item. |

Write in sentence case. Keep long questions, answers and employer names as data. One-line places (posters, mini cards, page rows, step labels) end in an ellipsis and carry the full text in the tooltip; the hero, question cards and the review tree wrap. [Shared labels](gui/theme.py) · [Up next widgets](gui/views/upnext_view.py) · [Drawn pages and steps](gui/views/drawn_form.py)

## Layout

The default window is 1280 × 780 logical pixels and the minimum 1040 × 660. A 64 px rail on the left holds the brand mark, five destinations and, at its foot, the engine's mark. Below 1180 px of width Applications switches to its compact measurements, noted below.

**Up next.** A floating top bar (12 px from the top, 38 px high) holds the Up next / List segments on the left, then the paste field (340 px, "Paste a job link, or search"), the engine pill, Run queue and the more menu on the right. The hero is 432 px high (372 px when the window is shorter than 740 px). Its copy column starts at 40, 76 and is 520 px wide (28, 68 and 440 px compact); the drawn page starts 400 px from the left (300 px compact) and runs under the top bar to the right edge, fading into the paper on the left and at the bottom. Dots and "1 of 4 waiting on you" sit at its bottom right. Shelves follow with 40 px side margins (28 compact) and 28 px between them; posters are 200 × 112 (176 × 99 compact) and wrap. The first two shelves share a row when both fit side by side.

**Application page.** The top bar hides; a breadcrumb ("‹ Up next › Marlow & Finch") and the engine pill take its place. The left column holds the role, its meta line, the drawn page in a 10 px rounded frame, the step scrubber and an "Up next" row of four mini cards (three compact). The side panel on the right is 340 px wide (312 compact): status row, a scrolling body, and a footer with the one primary action, its caption and the more menu.

**List.** "All applications", the counts line ("1 ready to approve · 4 need attention · 7 open items · 2 sent this week") and search, then a splitter of the queue (filter chips, bulk bar, table) and the inspector, starting at 810 / 410. Page margins are 24 px, 64 px at the top to clear the top bar.

**Count what is yours to do.** The queue's columns are Company, Role, Status, To do, Fields and Updated. To do counts the items the inspector lists ("3 to resolve", "2 questions", "1 approval", "1 retry") in an amber pill and stays empty when nothing waits on the student; its tooltip carries the next step. Fields is a 40 px bar and "36/39", resolved over assessed fields (verified plus optional ones deliberately left blank). Both sort by their number.

**Size the table to its viewport.** Role takes the spare width. Below 760 px of table viewport, hide Fields and Updated. Below 560 px, hide Role: the inspector names it. Below 420 px, hide To do: Status still says what is needed. Re-evaluate as the splitter moves and when the window resizes. [Compact Up next](docs/design/upnext-compact.png) · [Compact application page](docs/design/application-compact.png) · [List](docs/design/list.png) · [Layout and column behavior](gui/views/tasks_view.py)

## Elevation & Depth

**The Flat Paper Rule.** Nothing casts a shadow. Layers separate by tone and a single-pixel border: the side panel, the List inspector and the setup checklist share one `surface` with a `border` edge. The hero gets its depth from the drawn page fading into the paper behind the copy (in dark appearance the page is also dimmed by about 30 %). The top bar and message bar float over the page without a backdrop.

## Shapes

Buttons and fields use a 6 px radius, rail buttons and the paste field 8 px, cards, posters, tables and drawn page frames 10 px, panels 12 px, filter chips 13 px. Fields keep a visible edge.

Status marks are 20-unit glyphs drawn by `mark_icon(kind, tone, size)`. Each kind is a shape that reads without colour:

| Kind | Shape | Tone |
| --- | --- | --- |
| `question` | A disc in a tilted ring | `needs` |
| `ready` | A disc in a flat ring | `ready` |
| `running` | A comet: a disc trailing an arc | `info` |
| `failed` | A filled disc with a white cross | `danger` |
| `sent` | A hollow ring | `needs` |
| `applied` | A disc with a small moon | `success` |
| `dot` / `queued` / `closed` | A plain disc, a small disc, a smaller disc | Its status tone |

The rail's brand is the `question` mark in ink. Icons elsewhere are 24-unit stroked SVG paths at 1.8 px (`line_icon`): rail destinations, the link in the paste field, chevrons, play. [Marks and icons](gui/theme.py)

## Components

### Native controls and navigation

Use `button`, `more_button`, `label`, `card`, `form_layout`, `MessageBar`, `mark_icon`, `line_icon` and `restyle` from the shared theme. Dynamic properties select QSS variants.

| Pattern | Decision |
| --- | --- |
| Primary and secondary | Give the current action a verb and object. Primary is ink (`accent`) with paper text, 900 weight. Secondary is a `surface2` fill. Ghost and link actions recede; link is underlined. Danger uses the danger text tone and a confirmation for destructive record changes. Disabled buttons drop to `surface2` with `text3`. One primary per hero, side panel or inspector. |
| Views, filters and steps | Up next / List are exclusive segments on a `surface2` track; the checked one takes `seg_on`. A checked filter chip is ink. A checked step in the scrubber takes `surface2` and a `border` edge. |
| Fields | Native line edits, combos, checkboxes and file pickers for the matching data, 6 × 10 px padding and a `focus` border when focused. Inside an answer form, fields waiting for input take a `needs` border. State why a consequential action is unavailable where the user makes that decision. |
| Rail | Applications, Profile, Answers, Settings, Scout in that order, 40 × 40 buttons with accessible names and "Profile (⌘2)" tooltips. The checked one takes `surface2`. Applications shows an amber count of what needs the student in the button's top right corner; Scout shows a small amber dot for an issue. The engine's mark at the foot carries its state in its tooltip and accessible name ("Engine: Filling Northwind Labs · step 3 of 5"). |
| Feedback | A floating MessageBar at the top right (520 px at most), under the top bar. Info and success clear after six seconds; warnings and errors persist until superseded or clicked. Give a recovery step. Use plain text for external wording and escape values in rich text. |

### Applications: Up next, the application page and List

| View | Use it to | Interaction |
| --- | --- | --- |
| **Up next** | Do the next thing that needs you, then the one after. | The hero shows the first application waiting on the student and stays on it until it is handled or another is chosen. ← / → or the dots move between waiting applications. Clicking a poster opens its page. |
| **Application page** | Read one application's form step by step and resolve what it needs. | Steps in the scrubber show that step's page; Esc leaves a focused field first, then returns to Up next. Mini cards open the next applications. |
| **List** | Search, compare statuses, retry or delete in bulk, import and export CSV, or work from the keyboard. | The same inspector and actions as before the redesign. The view preference is saved locally; ⌘F always opens List and focuses search. |

The paste field prepares an application from a link and starts it, or queues it while another application runs. Anything that doesn't look like a link searches instead and switches to List. Run queue handles queued or failed applications one at a time; its count says how many.

**Waiting order.** Up next lists applications whose status group is "Needs you", except the one running and those already queued to resume. Questions come first, then approvals, then everything else (failures, verification, replaced links), each in queue order.

**Hero states.**

| State | Headline | Under it | Primary |
| --- | --- | --- | --- |
| No applications | Set up Intern-Bot | The setup steps (profile, résumé, a job link), each with its mark and a button. | — |
| Nothing waiting | Nothing needs you right now | What Intern-Bot is filling, or how to add work. | **Run queue (N)** when something is queued and idle, else **Paste a job link**. |
| One question | The question, in quotes | Status row, then that question's answer field and "Remember for", embedded from `QuestionForm`. | **Save and resume** |
| Several questions | "3 questions before Marlow & Finch can continue" | Each question with a Resolve link that opens the page at it. | **Answer all 3** |
| Ready | "Check 5 things, then approve" | What deserves a second look (AI answers, declarations, optional blanks). | **Review application** |
| Anything else | "Beacon Health stopped", and so on | The status row and the recorded reason. | The applicable action (Retry, Check receipt, Replace link…, Teach this site…). |

The drawn page behind the hero is the step the application stopped on. With nothing waiting, it shows the application being filled.

**Shelves.** "Up next" holds the rest of the student's turn, "Intern-Bot is on it" the running application, resumes and the queue, and "The employer's turn" up to eight applied applications, with "See all" opening List on Applied. A poster is the drawn page as a thumbnail, a dark tag with the mark and its to-do ("3 questions", "1 approval", "Filling", "Queued"), employer, role and the field strip with "18/21".

**Side panel states.** The status row says the status and "18 of 21 fields resolved".

| Application | Body | Footer |
| --- | --- | --- |
| Has questions | "3 things need you", then every open question as a flat card (wording, required or optional, answer field, "Remember for" as a pop-up menu). | **Save 3 answers and resume**; while another application runs, the caption says it resumes after that one. |
| Answers saved while another runs | "Answers saved", and after which application it resumes. | More menu only. |
| Ready | "Check these first" with each item's note, then "On this page": every row of the shown step with its value and mark. | **Review application**, Recheck, and the caption "Approve & send rechecks every value, then sends it to the employer." |
| Running | Its stage and recent events. | Pause. |
| Anything else | Open items and messages. | The applicable action, disabled while another application runs except "I submitted it". |

**Resuming after answers.** Saving answers while another application runs never refuses: the application joins the queue as a resume, leaves the Up next shelf for "Intern-Bot is on it" with a "Resumes next" tag, and starts as soon as the running one finishes. Pause clears pending resumes. [Up next and the application page](gui/views/upnext_view.py) · [Queue](gui/views/queue_runner.py) · [Controller and engine wiring](gui/views/tasks_view.py)

**List inspector.** A selected row opens the inspector with employer, role, status and platform, a numbered checklist of what needs the student ("N things need you", "Resolve in any order" when there are several, each question with a Resolve), one immediate action, and step or field evidence. Up to three items show; "and N more" points at the action, which answers them all. Other eligible actions sit under the more menu. Right-clicking a row offers the same actions, plus **Mark as applied by you…** for an application the student sent without Intern-Bot: it becomes "Submitted by you", and no recipe learns the open tab as a confirmation page.

### Status, marks and meaning

Every view reads a run's state from one `phase(run)`, then the label, tone and filter group from `status_meta` and the mark from `mark_of`. Editing the user's tracking stage changes the tracker, independently of these engine facts. [Record schema](core/automation/models.py) · [Status](gui/status.py) · [Actions](gui/views/run_actions.py)

| Model evidence | Mark | Native meaning |
| --- | --- | --- |
| Queued, newly added, or no more specific checkpoint | `queued`, neutral | Awaits preparation or a native handoff. |
| The active worker's application | `running`, info | "Filling X · step 3 of 5" in the engine pill. Only the application whose ID equals the active worker ID takes the comet. |
| `needs_input` with a real question | `question`, needs | Show the employer's actual question. A non-question intervention takes a plain amber `dot` and its own wording. |
| `failed` | `failed`, danger | Show the recorded blocker and its applicable recovery. |
| `ready_for_review` | `ready` | "Ready to approve." Read the values through Review application. |
| `submission_attempted`, awaiting confirmation | `sent`, needs | "Sent · receipt unconfirmed." Offer Check receipt and manual confirmation. The attempt blocks a second send and never counts as applied on its own. |
| `submitted_via` `bot` | `applied`, success | "Applied." A recognized employer confirmation supplies this evidence. |
| `submitted_via` `earlier` | `applied`, success | "Already applied." The employer's page said this account had already applied ("You already applied for this position."); nothing was sent. |
| `submitted_via` `you`, or a tracker stage past Saved | `dot`, success | "Submitted by you" or the tracker stage. No moon: the student attested it. |
| Archived, rejected or cancelled | `closed`, neutral | "Closed." |

### Drawing a form from its fields

`pages(run, ai)` turns read-back fields into the employer's steps: `[title, rows, fields]` per step, each row `(label, value, state)`.

- Step titles are the site's own step names (`run.steps`) when there are at least as many steps as recorded sections; otherwise the sections themselves, with generated names shown as "Application section N". A step with no fields reads "Intern-Bot hasn't read this step yet."
- Row states: `ok` (verified, ticked), `ai` (a value from an unconfirmed AI answer: "AI · unconfirmed" chip), `decl` (a declaration: "Declaration" chip), `blank` (optional, left blank on purpose: "Left blank"), `q` (waits on the student: amber box, "Waiting for your answer", "Needs you" chip).
- Each radio button is its own field; only the chosen option becomes a row. Password fields are never drawn.
- A question asked without a field of its own is added as a `q` row to the step the application stopped on.
- The step shown first is the first that waits on the student, else the run's own step, else the last one read (`current_page`).

`FormPage` draws a page in three modes: `hero` (fades into the paper; rows stop above the dots), `screen` (inside the application page's frame, with the step and read-back chips at the top right; the band's step dashes end before the chips and are left out when they would reach the employer's name) and `thumb` (bars instead of words, for posters and mini cards). The band at the top carries the employer's colour and name.

**Check these first** (`check_first`) lists unconfirmed AI answers, then declarations, then optional fields left blank, in that order, in the hero, the side panel and the review dialog.

### Reading the field strip

Each strip represents one application or step. Its assessments, in stored order, are divided into at most 18 contiguous bins of nearly equal size (`field_bins`). Each bar's height encodes the verified fraction of its bin, from a low base for zero to full height for one, in `text2`. Any blocked or needs-input assessment turns the bar amber with a dot above it, even if the rest of the bin passed. A bin of optional fields deliberately left blank stays low in `border`. An unassessed record draws a dashed line and "–".

For example, 36 assessments produce 18 two-field bins. A bin with one verified and one blocked field is half height, amber and flagged. Two omitted fields stay low and unflagged, and still count as **resolved** in the counts: show verified and omitted separately where the student decides. The scrubber's steps take widths in proportion to their field counts, with room for the step's name and its count. [Bin mapping](gui/views/drawn_form.py) · [Tests](tests/test_upnext.py)

![The Halcyon Grid application page in light appearance: its Review step drawn from read-back fields, the scrubber with each step's bars, and the side panel listing what to check before Review application.](docs/design/approve.png)

### A walkthrough with one application

1. Paste the fictional Lumen Analytics posting into the paste field and press Return. The active profile supplies a snapshot for this job. It starts at once on "Intern-Bot is on it" with the comet and a "Filling" tag (or waits there as Queued while another application runs). The engine pill reads "Filling Lumen Analytics · step 2 of 4".
2. The form asks "When can you start your internship?" The application moves to the hero: the question is the headline, its answer box sits under it with "Remember for", and the Questions step is drawn behind with the amber box. The rail's count rises by one. Typing an answer and choosing **Save and resume** (or ⌘R) stores it and resumes the application. If another application is running, it resumes after that one.
3. Once preparation reaches review, the hero reads "Check 3 things, then approve". **Review application** opens the review dialog with the values the employer's form returned, the attached documents, AI answers, declarations and blank optional fields first. **Edit in browser** and **Recheck** update the review after an edit.
4. **Approve & send** authorizes this reviewed application and rechecks its values before sending. If another application is running, the review can still be read and sending waits. After a send attempt, the mark turns hollow until a receipt is checked. Only a recognized employer receipt gives it the moon on "The employer's turn". If the student submitted it themselves and saw confirmation, they record it with **I submitted it** or **Record employer confirmation**. [Review dialog capture](docs/design/review.png) · [Approval and receipt guards](core/automation/engine.py)

![The Marlow & Finch application page in light appearance: three questions drawn on its Questions step and answered in the side panel.](docs/design/application.png)

### Other destinations and dialogs

| Destination | What to put first | Native pattern and reference |
| --- | --- | --- |
| **Profile** | Named profile, essential facts still missing, unsaved changes and Save profile. | Left section list and a growing form. Switching profiles saves valid edits. Existing applications keep their own snapshot. A snapshot edit names its one-application scope. [Profile capture](docs/design/profile.png) · [Profile view](gui/views/profile_view.py) |
| **Answers** | The question, answer, profile, country and reuse scope. | Search questions, answers and alternate wordings. "AI · unconfirmed" stays visible until confirmation. Removing a wording and deleting the answer are distinct actions. "Organise with AI…" names what is sent before sending and previews each change with its own tick; answers that disagree are shown as "Needs you" and never applied. [Answers capture](docs/design/answers.png) · [AnswersView](gui/views/answers_view.py) |
| **Settings** | What the option changes, which provider receives a request and what is stored locally. | Automation, AI assistance and Safety and privacy tabs. Mask keys. For connection tests show "Testing…" and a concrete result. [Settings capture](docs/design/settings.png) · [SettingsView](gui/main_window.py) |
| **Scout** | Selected profile, search or scan state, grouped openings and source evidence. | Source, dates, quote and "Not stated" values in the evidence pane. "Prepare application" transfers the selected active, unexpired posting and its profile snapshot to Applications. [Scout capture](docs/design/scout.png) · [ScoutView](gui/views/scout_view.py) |

Destination headings are text only (`station_heading`). Keep the consequence on a dialog's final button. Every place that asks questions uses one `QuestionForm`: the hero (one question, wording as the headline), the side panel (narrow: flat cards, "Remember for" as a pop-up menu) and the questions dialog (every open question as cards with "Remember for" segments). Each card uses the employer's control type and full wording. Stable facts start at Every application, a job's specifics at This application. Declarations lock to this application and its exact wording. One save stores every answer and resumes the application once no required question is open; empty optional answers are stored as deliberately blank.

Review before sending shows the profile, source, files and the Field / Value / Note tree, with AI answers, declarations and optional omissions under "Check these first". Edit in browser, Close and Approve & send have separate effects. [Question, review, snapshot and recipe dialogs](gui/views/application_dialogs.py) · [Draft and comparison dialog](gui/views/assistant_dialog.py)

### Extending a screen

Suppose a change asks for each poster to show when its application was last read back. Open Up next with the fictional records from `tools/capture_design.py`. `Poster` in `gui/views/upnext_view.py` builds the card: thumbnail, tag, employer, role, then the strip row. Add the time to the strip row as a `caption` label from `ago(run.updated_at)` (`gui/status.py`), only when the run has fields, and put the exact time in the tooltip. Keep the card at its fixed width: the strip takes the remaining space and the count stays whole. Check a poster with no fields, a long employer name, both appearances and the compact poster size, then regenerate the captures. The same approach works for the mini cards (`AppPage.mini`).

### Keyboard and accessibility

| Scope | macOS behavior |
| --- | --- |
| Main window | ⌘1 Applications, ⌘2 Profile, ⌘3 Answers, ⌘4 Settings, ⌘5 Scout. ⌘N opens Applications and focuses the paste field. ⌘F opens List and focuses search. ⌘R invokes the hero's or the side panel's enabled primary action, or the selected row's in List. |
| Up next | ← / → move the hero between waiting applications unless a text field has focus. Tab reaches posters; Return or Space opens one. |
| Application page | Esc leaves a focused field, then returns to Up next. Steps are buttons with "Step 4: Questions, 2 of 5 resolved". |
| Focused application table | Return / Enter invokes the row action. Delete or Backspace starts the applicable confirmation for checked or selected records. |
| Profile / Answers | ⌘S saves inside Profile. Delete and Backspace in the Answers tree act on the selected answer or wording. |

Give icon-only or ellipsis controls an accessible name and tooltip. Posters and mini cards name employer, role and status; a drawn page names its step and how many fields it shows. Marks pair their tone with a shape and the exact label. Focused controls use 2 px `focus` borders; posters and rail buttons take the same border. Scope custom editing shortcuts to the focused native editor or item view. [Window navigation](gui/main_window.py) · [Editing shortcuts](gui/shortcuts.py)

## Do's and Don'ts

### Do

- Do bind every poster, drawn page, field count, question and receipt to the same run ID as the action beside it.
- Do draw only fields Intern-Bot read back, and say so when a step hasn't been read.
- Do retain the exact question, the reviewed value and who confirmed a submission in native text.
- Do keep the hero on what it shows until the student acts or moves it.
- Do name the recipient, the data and the scope before a user sends context or approves an answer.

### Don't

- Don't use amber for anything but the student's turn, or as body text on paper.
- Don't represent an optional omission as a verified value, a send attempt as a receipt or a manual attestation as machine evidence: no moon without a recognized receipt.
- Don't put a second primary button in the hero, the side panel or the inspector.
- Don't refuse answers because another application is running; queue the resume.

### Acceptance checklist for a UI change

- [ ] At 1280 × 780 and 1040 × 660, in light and dark: the hero copy, its primary action and the dots fit; the side panel's answer cards fit without sideways scrolling; step labels and mini cards end in an ellipsis rather than clipping.
- [ ] With one question, several questions, a ready application and a failure waiting, the hero shows them in that order and ← / → move between them. Saving an answer while another application runs queues its resume.
- [ ] Open an application from a poster, change steps, press Esc twice. The breadcrumb, drawn page, scrubber and side panel agree on the application ID.
- [ ] Compare a step with mixed and wholly omitted bins and an unread step. Confirm the question mark needs a real question and that uncertain send, employer receipt and manual confirmation stay distinct.
- [ ] In List: filter, sort, check rows for bulk retry or delete, and operate by keyboard. Shortcuts stay scoped while an editor has focus.

Run the [Up next tests](tests/test_upnext.py), [GUI workflow tests](tests/test_gui.py), [theme contrast tests](tests/test_theme.py) and [keyboard tests](tests/test_shortcuts.py) for affected paths, then regenerate the captures with `.venv/bin/python tools/capture_design.py light` and `dark` and look at them.
