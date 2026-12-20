# Test suite layout

## Offline suites (CI-able, no Adams, no license)

`tests/test_*_offline.py` — 22 suites. They use:

- a fake command-channel (in-process protocol mocks),
- real tkinter / raw Win32 windows for the window layer (`dialogctl`,
  `screenshot`),
- stubs for `pywin32` (see `PYTHONPATH` note below).

Run everything:

```bash
# Windows, from adams-mcp/
python tests/smoke_test.py
for f in tests/test_*_offline.py; do python "$f"; done
```

Or on CI: see `.github/workflows/tests.yml`.

> Note for local Windows environments: if your venv interpreter is a
> Low-Integrity process, `tempfile` may fail and `pywin32` may be missing.
> The suites then run with the system Python plus:
> `PYTHONPATH=<venv site-packages>;<pywin32-stub-dir>` and
> `TEMP`/`TMP` pointed at a writable directory.

## Live scripts (real-machine verification)

`tests/*_live.py` and `tests/verify_*_live.py` — these drive a real Adams
installation (license required) and exist to **verify**, on a real machine,
behaviors that cannot be faked offline (real dialogs, real solver runs).
They are author-verification scripts, not part of CI, and some write scratch
output under `tests/_live_out/` (git-ignored).

## Conventions

- One offline suite per feature area; new features add regression cases to
  the matching suite.
- Suites print `PASS/FAIL` lines and exit non-zero on any failure.
