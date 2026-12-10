# Live testing: mandatory agreements

Ben gave standing, explicit permission (2026-11-16): when a live test of an application cannot continue without accepting an agreement (a sign-in's User Agreement or privacy policy box, a résumé-processing consent dialog, required terms on an account or application form), accept it and carry on. Do not stop to ask. Say afterwards which agreements were accepted.

This covers only agreements that are mandatory to continue. Optional boxes (marketing, job alerts, talent communities) stay unticked, and it is not permission to submit an application.

# Running tests in Codex

In the Codex macOS shell sandbox, run `.venv/bin/python -m pytest -q -m "not browser"`. Run `.venv/bin/python -m pytest -q -m browser` separately with approval to run outside the shell sandbox.

# Working on the interface

Read [DESIGN.md](DESIGN.md) before changing a screen, a worker animation, or user-facing application states. The guide includes screenshots of the native app, component and layout rules, and a worked example for extending a workflow.

Use [PRODUCT.md](PRODUCT.md) for submission and privacy behavior. The interactive [Up next prototype](docs/design-drafts/upnext/index.html) shows the current direction with fictional jobs; the [Orbit draft](docs/design-drafts/stage/index.html?d=orbit) keeps the previous one. Production views live in `gui/` and read their state from the application engine.

# Site-specific behavior

Keep a hiring platform's quirks out of the shared engine and views. How its flow differs goes in a `SitePolicy` subclass under [core/automation/sites/](core/automation/sites/__init__.py), reached through `policy_for(adapter)` for the adapter's flow or `policy_at(url)` for the page's address (the hooks and their defaults are in [sites/base.py](core/automation/sites/base.py)); link rewrites and waits around opening a job go in [sites/links.py](core/automation/sites/links.py); page behavior goes in the site's adapter under `extension/adapters/` (or `SITE_HOOKS` in `extension/runtime.js`), using the shared helpers on `R`. Each extension command's reply is a model in [core/automation/extension_bridge.py](core/automation/extension_bridge.py). Format hand-written extension scripts with `extension/.prettierrc.json`.
