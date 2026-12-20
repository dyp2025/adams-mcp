# Adams MCP

An MCP server that turns a **live MSC Adams (View / Car) GUI session** into a tool surface an AI agent can operate: launch, attach and adopt sessions; batch-run validated commands; dispatch solver jobs with evidence-based verdicts; and get through dialogs via a layered stack — deterministic, verifiable workflows instead of "a human sitting at Adams".

> 中文文档：[README.zh.md](README.zh.md) · Code comments and internal docs are in Chinese; English architecture overview: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

> **Status**: the core mechanisms are implemented; systematic testing and cross-version Adams compatibility validation are not yet complete — that is the focus of the next phase.

## 1. Positioning

Drive real Adams View / Car with natural language: build models, change parameters, run simulations, read results. When a dialog pops up mid-task, the agent handles it as appropriate; it hands control back to you only when a decision is really yours to make.

Today, AI agents operating Adams are not good at it: they invent command flows or get stuck behind dialogs. Adams MCP exists to keep the agent from walking on in a wrong state:

### Command search & validation

Command syntax comes from a local knowledge base built from your own Adams help documentation and macro exports — never from the model's memory. `adams_run_commands` validates every batch offline before sending: clear errors are blocked before they reach Adams, and validation itself costs no license and no command round-trip. For custom syntax outside the word lists, the validator says "uncertain" instead of pretending to pass.

### Dialog handling

Adams dialogs can block the command channel. Adams' own dialog boxes are driven directly with the `interface` command family; native windows get Enter, clicks and text input via window messages — the real mouse never moves; only if that fails does a screenshot assist the decision. Auto-confirmations leave a record; anything still ambiguous goes back to you.

### Verification

When a command fails mid-batch, the tool names the failing line so only that one is redone. When a simulation ends, you are told whether it actually solved and exited cleanly — not "the command returned, so it must have worked". Screenshots and result files are checked for authenticity. Every step either carries evidence or says plainly that it failed.

*The full-vehicle, suspension and other analyses the author ran during testing used a companion skill library (planned to be open-sourced later).*

## 2. Capabilities

34 tools + 6 resources, grouped by layer:

| Group | Tools | Purpose |
|---|---|---|
| Session lifecycle | `adams_open` / `adams_close` / `adams_list_sessions` / `adams_attach` / `adams_adopt` / `adams_recover` / `list_adams_installations` | Launch View/Car (with `.bin`/`.asy`/`.tpl`), re-attach across MCP restarts, adopt sessions you opened yourself, license management, multi-version selection |
| Execution | `adams_run_commands` / `adams_run_python` | Batched command execution (one round-trip ≈ 2 s; batching is the performance primitive); arbitrary in-session Python (full Adamspy) |
| Jobs | `adams_submit` / `adams_job_wait` / `adams_job_status` / `adams_job_cancel` / `adams_list_jobs` | interactive/background submission; artifact-based completion criteria, timeout protection, and a **solver verdict** on terminal state (`solver_state` / `termination_status` / `effect_verified`) |
| Anti-hallucination knowledge | `adams_search_commands` / `adams_search_python_api` / `adams_search_functions` / `adams_validate_commands` / `adams_validate_macro` / `adams_validate_event` / `adams_dump_macro` / `adams_get_messages` | Command/function/Python-API search backed by real help-doc extraction; offline macro/event validation; message mirror |
| Model & results | `adams_get_model_info` / `adams_car_model_summary` / `adams_get_results` / `adams_solver_status` / `read_solver_message` | Session facts such as unit systems; results by session or job addressing |
| Dialogs | `adams_detect_dialogs` / `adams_dialog_confirm` / `adams_dialog_autoconfirm` / `adams_dialog_inspect` / `adams_dialog_click` / `adams_dialog_type` / `adams_screenshot` | Detection → source tracing → countermeasures menu; dedicated `interface`-command route; message-level Enter/click/typing; engine-rendered screenshots returned as image content |

Read-only resources: `adams://sessions`, `adams://sessions/{id}`, `adams://sessions/{id}/model`, `adams://jobs`, `adams://jobs/{id}`, `adams://errors`.

### Typical scenarios

#### Modeling and parameter changes

Build models and batch-change parameters in Adams View/Car without clicking through them one by one.

#### Running a simulation

You can say:

> Open Adams/Car, open a full-vehicle model, run a steering-angle pulse analysis, set the working directory under the project folder, and plot the post-processing curves in Adams.

The agent opens the assembly, checks the unit system, looks up and validates the analysis commands against the local knowledge base, and dispatches the job, waiting in segments. When the simulation ends you know for sure whether it actually solved and exited cleanly. Confirmation and overwrite prompts along the way are handled automatically and leave a record; anything that needs your call goes back to you.

#### Post-processing

After the solve, the agent can read the result curves directly, or screenshot Adams' plotting pages and look at them itself.

#### Taking over the Adams you already opened

If you already have Adams open with your model tuned, there's no need for a fresh session: run `command_server start` once in Adams' command window, then `adams_adopt` — the agent drives the very session on your screen and picks up where you left off. `adams_close` afterwards only detaches: no process killed, no unsaved model lost.

## 3. Quick start

**Prerequisites**: Windows · Python 3.10+ · a licensed Adams installation (View or Car; 2024.1 or later recommended). One session per machine at a time (the command server uses fixed port 5002).

> Car users: `%USERPROFILE%` must be writable — otherwise Car aborts at startup with `No default writable database exists`, and the visible symptom ("port not listening") hides the real cause.

### 3.1 Install

```bash
git clone <this-repo>
cd <repo>
pip install -e adams-mcp
```

### 3.2 Configure your MCP client

Add an entry to your client's MCP configuration (Claude Code example):

```json
{
  "mcpServers": {
    "adams": {
      "command": "python",
      "args": ["<repo>/adams-mcp/server.py"],
      "cwd": "<repo>/adams-mcp"
    }
  }
}
```

Any MCP-compatible client works (Claude Desktop: merge [config.example.json](adams-mcp/config.example.json) into `claude_desktop_config.json`; DeepSeek Harness: a ready patch ships at [adams-mcp/dsh-profile.patch.yml](adams-mcp/dsh-profile.patch.yml)). Give the client a generous tool-call timeout — long solves must outlive the default.

**Choose the Adams version.** Per session: `adams_open(version="2020")` ("2024.1" and "2024_1" are equivalent; a missing version returns `VERSION_NOT_FOUND` plus the available list; non-standard installs can point at `mdi_bat` directly). Globally: set `ADAMS_MDI` to your `mdi.bat` (e.g. `D:\MSC_Software\Adams\2024_1\common\mdi.bat`). If unset, the server auto-discovers registered installations and picks the newest — the `adams_open` reply's `mdi_selected_by` tells you what was actually used, and `list_adams_installations` lists what is installed.

### 3.3 Generate the knowledge base (one-time, a few minutes)

Command search/validation depends on word lists extracted from **your own** Adams installation (help documentation and macro exports are MSC content, so this repository ships only the extraction tooling, not the data). Run all of the following from the **repository root**:

```bash
# ① Help docs → command list (--out is required: without it the script only prints statistics)
python adams-mcp/tools/extract_help_commands.py --help-dir "<Adams>\help\adams_view_cmd" --out adams-mcp/knowledge/adams_view_cmd.json
# ② Help docs → function list (--help-dir points at the help root CONTAINING adams_view_fn, not the folder itself)
python adams-mcp/tools/extract_help_functions.py --help-dir "<Adams>\help"
```

③ Car and plugin commands are not in the help docs — they must be exported from a session. Open a Car session and run
`list_info macro macro_name="*" brief=off file_name="C:/path/macros_all.txt"`
(via `adams_run_commands`; `file_name` writes the listing straight to a file — no message-window scraping).
Wait for the write to finish (file size stops growing), then merge. A `macros_view.txt` exported the same way from a View session can be added with another `--dump` to cover plugin commands:

```bash
python adams-mcp/tools/build_command_kb.py --view-kb adams-mcp/knowledge/adams_view_cmd.json --dump C:/path/macros_all.txt --out adams-mcp/knowledge/adams_cmd.json
```

④ Python API index (optional; used by `adams_search_python_api`): set `ADAMS_HOME` to your Adams installation, then run:

```bash
python adams-mcp/tools/extract_python_api.py
```

See [adams-mcp/knowledge/README.md](adams-mcp/knowledge/README.md) (extraction quality report and provenance ledger live there too).

### 3.4 Verify

```bash
cd adams-mcp
python tests/smoke_test.py              # offline contract check, no Adams needed
# 22 offline suites under tests/test_*_offline.py — no license required.
# tests/*_live.py require a licensed Adams and are author-verification scripts.
```

Then a first real use, in order — stop at the first step that misbehaves:

1. `list_adams_installations` — all installed versions listed, `default` pointing at the one you want;
2. `adams_open(module="view")` — a `session_id` in ~15–20 s; on timeout, read `diagnostics.logs` in the reply;
3. `adams_run_python(session_id, "print(Adams.evaluate_exp('1+1'))")` — prints `2`;
4. `adams_close(session_id)` — `remaining_pids` empty.

For Car, use `adams_open(module="car", model="mdids://acar_shared/assemblies.tbl/mdi_front_vehicle.asy")` in step 2.

### 3.5 Acceptance checklist

- [ ] Licensed Adams on the machine
- [ ] `pip install -e adams-mcp` done on this machine (don't copy another machine's virtualenv)
- [ ] Smoke test ends with the all-green message
- [ ] Client config points at real paths on this machine
- [ ] `ADAMS_MDI` set (or auto-selection confirmed)
- [ ] open → run_python → close triple passes
- [ ] Car users: home directory writable

## 4. Architecture

![Architecture overview](docs/images/architecture.png)

*(Diagram labels are in Chinese; see the layer-by-layer description below. Vector source: [docs/images/architecture.svg](docs/images/architecture.svg))*

```
server.py      MCP surface: 34 tools, annotations, instructions (global rules, sent once)
session.py     Orchestration: session lifecycle, execution/job/dialog/screenshot flows, blocking state
bridge.py      Channel layer: command-channel protocol (cmd:N replies, window-check hook while waiting)
jobs.py        Job layer: dispatch threads, artifact criteria, solver verdicts, lazy reaping
dialogctl.py   Window layer: PostMessage Enter/click/WM_CHAR, focus acquisition (pure user32)
screenshot.py  Image layer: PrintWindow capture, minimal PNG encoder, magic-bytes validation
preflight.py   Preflight checks: analysis-family → assembly-level gates, output-prefix conflicts
knowledge/     Command word lists, function library, routing notes — generated locally
```

Design principles behind the layers:

1. **Failure is data, not exceptions.** Uniform envelope; `ok` ≠ success; `hint` points to the next concrete action; success paths verify evidence.
2. **Evidence culture.** Artifacts are validated, solver success needs proof, and every capability has a real-machine verification record (see the [facts ledger](adams-mcp/docs/adams-facts.md), in Chinese).
3. **Dedicated route first, generic fallback later.** `interface`-family commands → message-level actions → screenshots, ordered by determinism and cost.
4. **Resilience loop.** Modal dialogs are detected in seconds → countermeasures menu → auto-confirm with audit trail → self-recovery.
5. **Session facts first.** Unit systems and other session state are checked before acting.

English overview: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Documentation

| Doc | Content |
|---|---|
| [AGENTS.md](adams-mcp/AGENTS.md) | Engineering discipline: "confirm, then implement" (Chinese) |
| [docs/adams-facts.md](adams-mcp/docs/adams-facts.md) | Numbered Adams facts ledger with evidence markers (Chinese) |
| [docs/decisions.md](adams-mcp/docs/decisions.md) | Design decisions log (Chinese) |
| [docs/tool-naming.md](adams-mcp/docs/tool-naming.md) | Tool naming rules (Chinese) |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Architecture & design overview (English) |
| [tests/README.md](adams-mcp/tests/README.md) | Test suite layout: offline vs live (English) |
| [CHANGELOG.md](CHANGELOG.md) | Release history |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Language policy and contribution guide |

## Troubleshooting

**`PORT_BUSY` (5002 in use).** Usually a leftover Adams from a previous round. `adams_list_sessions` first — attach if it's yours, else `adams_close(force=True)`.

**`NOT_READY` (startup timeout).** Read `diagnostics.logs` in the reply. The two most common causes: a license popup (needs a human click) and Car's home directory not being writable.

**No `adams` tool in the client.** Run `tests\smoke_test.py` first to rule out the server; then check the config JSON is valid, the paths exist, and the client was fully restarted.

**Garbled Chinese.** Adams may emit GBK; decoding is attempted in code. For consoles, set `PYTHONIOENCODING=utf-8` and `[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()`.

**Don't put `\` in paths you send to Adams.** Adams treats `\` as an escape character — `C:\Users\...` becomes `C:Users...`. The tools handle `{run_dir}` for you; write your own paths with `/`.

**Never `print()` to stdout.** In stdio mode stdout is the protocol channel; any extra output breaks the client. Log to stderr.

**`WinError 5` in a sandboxed stdio run.** Restricted environments may forbid child-process pipes; run in a normal terminal or client (the smoke test uses an in-process connection and is unaffected).

**Runtime data keeps growing.** One directory per session (`.cmd`, logs, results) under `%LOCALAPPDATA%\adams-mcp\runs`. With no Adams running, clearing it wholesale is safe: `Remove-Item $env:LOCALAPPDATA\adams-mcp\runs\* -Recurse -Force`.

## License & disclaimer

- Code: [MIT License](LICENSE)
- Not affiliated with MSC Software / Hexagon; this is an unofficial project. You need your own licensed Adams installation.
- The knowledge-base word lists are **not** part of this repository; users generate them from their own installation (see above). Only the extraction tooling and quality reports are shipped.
- `adams_run_python` is an arbitrary-code-execution channel — use it only on a machine you trust.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Found a problem? Open an issue.
