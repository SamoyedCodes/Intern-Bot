# Live testing: mandatory agreements

Ben gave standing, explicit permission (2026-11-16): when a live test of an application cannot continue without accepting an agreement (a sign-in's User Agreement or privacy policy box, a résumé-processing consent dialog, required terms on an account or application form), accept it and carry on. Do not stop to ask. Say afterwards which agreements were accepted.

This covers only agreements that are mandatory to continue. Optional boxes (marketing, job alerts, talent communities) stay unticked, and it is not permission to submit an application.

# Working on the interface

Read [DESIGN.md](DESIGN.md) before changing a screen, a worker animation, or user-facing application states. The guide includes screenshots of the native app, component and layout rules, and a worked example for extending a workflow.

Use [PRODUCT.md](PRODUCT.md) for submission and privacy behavior. The interactive [Orbit draft](docs/design-drafts/stage/index.html?d=orbit) shows the current direction with fictional jobs; the [Application Crew prototype](docs/design-drafts/crew/index.html) keeps the previous one. Production views live in `gui/` and read their state from the application engine.
