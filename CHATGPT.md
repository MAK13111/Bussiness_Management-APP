<!--
  CLAUDE.md - Project rules every AI assistant must follow
  ============================================================
  Project      : Flask Live Detection App
  Audience     : Claude, Gemini, ChatGPT, Kimi and any other agent
  Description  : Mandatory rules for every change to this project,
                 plus a step-by-step recipe for building a NEW
                 feature on your own. The same text is kept in
                 CLAUDE.md, GEMINI.md, AGENTS.md, KIMI.md and
                 CHATGPT.md; edit all five together. Read it before
                 touching code, then run tools/check_rules.py.
  Last Updated : 2026-10-28
-->

# Project rules - ALWAYS follow

## The 7 rules
1. **Many small files.** Every specific task gets its own file.
2. **Under 100 lines.** No file may exceed 99 lines. Split it instead.
3. **Header on every file.** The file starts with a 10-15 line comment:
   path + title, project, feature, description, dependencies, date.
4. **Meaningful names.** `mjpeg_generator.py`, not `utils2.py`.
5. **Save in real time.** Results are written to disk the moment they
   exist, never held in memory for a later "save all".
6. **Resumable.** If the program is stopped at any point, the next
   start continues from where it stopped. Persist progress in
   `backend/state/` with `core/atomic_json.py` (atomic writes).
7. **One config.py.** Everything a user may customise lives in
   `backend/config.py`. It is the ONLY file allowed over 99 lines.
   Never hard-code settings anywhere else.

## Layout
- `backend/` and `frontend/` stay separate; both are grouped by feature:
  `backend/features/<feature>/` and `frontend/features/<feature>/`.
- Shared code: `backend/core/` and `frontend/shared/`.
- Run the server: `python main.py` inside `backend/`.
- Existing features: camera, live_stream, detection, annotation,
  hierarchy, captures, report, frontend_pages. Read their file headers
  to learn how they work before changing them.
- Legacy (not yet split, being migrated): `backend/report_generator.py`
  and everything in `frontend/`. Never add code to a legacy file; put
  new or changed logic in a feature file and call it from there.

## Adding a NEW feature - do all of this yourself
Do not ask for permission or for structure; build it end to end.
1. **Name it.** Short snake_case (`barcode_scan`). First check
   `backend/features/` - extend an existing feature if it fits.
2. **Backend folder** `backend/features/<name>/`: one file per task.
   If it needs web endpoints add `routes.py` with a Blueprint named
   `<name>_bp`; `core/blueprint_loader.py` registers it automatically,
   so do NOT edit `app_factory.py` or `main.py`.
3. **Imports.** `from features.<name>.<file> import ...`, helpers from
   `core.*`, settings from `config`. Use another feature only through its
   public entry file (e.g. `detector.py`, `tree_builder.py`).
4. **Config.** Add a labelled section for the feature to `config.py`
   with every number, path, colour, threshold and text a user may tune.
5. **Persistence.** Write outputs immediately; keep progress in
   `config.STATE_DIR` via `write_json`; on start-up load it and skip work
   already done (rules 5 and 6). Never keep results only in memory.
6. **Frontend folder** `frontend/features/<name>/` with `<name>.html`
   (markup fragment), `<name>.css`, `<name>.js`, each split further if
   near 100 lines. Link them from the page that shows the feature as
   `/assets/features/<name>/<file>`. Shared styles/scripts go in
   `frontend/shared/`. Talk to the backend only through its API.
7. **Headers.** Copy the layout of any file in `backend/core/`.
8. **Verify.** Run `python tools/check_rules.py` (must print "All files
   follow the rules" for your files) and start `python main.py`.
9. **Report.** List every file you created or changed, one line each.
   Ask the user a question only if the feature's purpose is unclear;
   then ask exactly one and build.

## Every change, big or small
- Edit the fewest files; add a new file rather than grow one past 99.
- Update "Last Updated" in the header of every file you touch.
- Run `python tools/check_rules.py` and fix every FAIL you caused.
