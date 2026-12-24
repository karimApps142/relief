# Docs index

Start with the repo-root `CLAUDE.md` (commands, critical rules). Then read only what the task needs.

## Current (maintained, trust these)

| Doc | Read it when |
|---|---|
| [FEATURE_PLAYBOOK.md](FEATURE_PLAYBOOK.md) | Adding or changing a feature: checklist, templates, conventions, tests |
| [BACKEND_RUNTIME.md](BACKEND_RUNTIME.md) | Job flow, VRAM rules, progress, lite vs full, models, routes, env vars |
| [FRONTEND.md](FRONTEND.md) | Any `web/src` change: schema → controls, results rendering, hardcoded ids |
| [KNOWN_ISSUES.md](KNOWN_ISSUES.md) | Before trusting a behaviour; bugs and traps by area |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Code map: symbols per subsystem, HTTP API, feature catalog, models, deployment |
| [RELIEF_ENGINE.md](RELIEF_ENGINE.md) | Clay mode: picture → height map with our own network, clean-up, settings, CNC files |
| [RELIEF_QUALITY_RESEARCH.md](RELIEF_QUALITY_RESEARCH.md) | Relief algorithm rationale (mostly current) |

## Stale (history and rationale only, verify before trusting)

`DEV_WORKFLOW_AND_HANDOVER.md`, `REMOTE_ACCESS_AND_DOCKER.md`, `WINDOWS_SETUP.md`, `UI_UX_DATA_SPEC.md`, `TEXT2IMG_KREA_PLAN.md`, `cnc-bas-relief-build-plan.md`, `parts/*`, `ui-ux/*` (design mockup). What's wrong in each: ARCHITECTURE.md §11.

## Keeping docs current

- New feature → ARCHITECTURE.md §6 (+ §7 if new models).
- New route → ARCHITECTURE.md §5 and BACKEND_RUNTIME.md §7 if it changes the pattern.
- New UI hardcoding by feature id → FRONTEND.md §5.
- Fixed a listed bug → delete it from KNOWN_ISSUES.md.
