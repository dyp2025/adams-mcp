# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Fixed

- Release drill (fresh clone → install → knowledge generation → smoke) exposed
  and closed the following gaps:
  - wheel distribution was missing six modules (`carsummary`, `dialogctl`,
    `fnsearch`, `preflight`, `pysearch`, `screenshot`) — a non-editable
    `pip install` produced a server that crashes on import.
  - missing knowledge base no longer raises `FileNotFoundError` →
    `INTERNAL_ERROR`: search tools return empty results with a "generate the
    KB first" note, and `adams_validate_commands` checks text-level errors
    while adding a prominent `KB_NOT_BUILT` warning (text checks still work
    without the word lists).
  - smoke test: vocabulary-dependent checks now SKIP (instead of FAIL) when
    the knowledge base is absent — CI/new-machine runs stay green.
  - README / knowledge README knowledge-generation pipeline corrected:
    `--out` is required on step ①, `--help-dir` semantics on step ②,
    macro export on step ③ is `list_info macro macro_name="*" brief=off
    file_name=...` (not `dump_car_api_in_session.py`, which exports the
    Python API), with a "wait for the write to finish before merging" note;
    optional Python-API index documented as step ④.

### Changed

- Restructured README / README.zh.md into positioning → capabilities &
  scenarios → quick start → architecture → documentation / troubleshooting /
  license; folded the handover checklist and FAQ back in.
- Added a visual architecture overview (docs/images/architecture.png, with
  SVG source); the server-package README now points to the root one.

## [0.1.0] — initial public shape

### Added

- 34 MCP tools across six groups: session lifecycle, execution, jobs,
  anti-hallucination knowledge, model & results, dialogs.
- Uniform result envelope (`ok`/`code`/`message`/`hint`) on every tool.
- Mid-batch command-error capture on the success reply path
  (filename-attributed message-mirror scan).
- Solver verdict fields on terminal jobs
  (`solver_state` / `termination_status` / `effect_verified`).
- Dialog stack: detection with source tracing and a countermeasures menu;
  session-level auto-confirm with audit trail; structure export
  (`adams_dialog_inspect`) with the `interface`-family dedicated route;
  message-level coordinate click and text input; engine-rendered and
  PrintWindow screenshots returned as image content.
- Knowledge-base generation pipeline (`tools/extract_*.py`,
  `tools/build_command_kb.py`) with provenance ledger and extraction-quality
  report; data files excluded from the repository.
- 22 offline test suites plus an MCP contract smoke test.

### Notes

- MSC content (help-doc extractions, macro exports) is not redistributed;
  users generate the word lists from their own licensed installation.
