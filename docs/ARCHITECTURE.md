# Architecture

> English overview for readers who don't read the (Chinese) in-code comments.
> The authoritative engineering docs are [AGENTS.md](../adams-mcp/AGENTS.md),
> [docs/decisions.md](../adams-mcp/docs/decisions.md) and
> [docs/adams-facts.md](../adams-mcp/docs/adams-facts.md).

## Problem statement

MSC Adams (View/Car) is a Windows GUI application with a command server on a
local TCP port. Driving it from an agent has four hard problems:

1. **The GUI is modal-happy.** A wrong command pops a dialog; the command
   channel stops replying; a naive driver waits forever. Distinguishing
   "slow solve" from "blocked by a dialog" is the core reliability problem.
2. **Success signals are weak.** The command server replies `cmd: 0` even when
   a batch contained failed commands in the middle (Adams continues executing
   a `.cmd` file past errors), and hardcopy can silently produce 0-byte files
   or PDFs disguised as PNGs. Trusting the reply alone corrupts agent state.
3. **Command knowledge is huge and versioned.** 2,900+ commands, ~19k
   parameters. An LLM will hallucinate command syntax unless every command is
   sourced from real documentation.
4. **Unit systems are session facts.** Numbers without units are interpreted
   in the session's unit system (meters vs millimeters, degrees vs radians);
   acting before reading them produces silently wrong models.

## Layering

```
┌────────────────────────────────────────────────────────────┐
│ server.py — MCP surface (34 tools, annotations, instructions)
│   · envelope: {ok, code, message, hint} on every tool
│   · annotations: read-only/destructive/idempotent/open-world
├────────────────────────────────────────────────────────────┤
│ session.py — orchestration
│   · session lifecycle (open/attach/adopt/recover/close)
│   · run_commands (batch + mid-batch error capture)
│   · dialog orchestration (detect → trace → act → record)
│   · screenshot orchestration + artifact validation
├───────────────┬───────────────┬────────────────────────────┤
│ bridge.py     │ jobs.py       │ dialogctl.py / screenshot.py
│ command       │ job dispatch  │ window layer (pure user32)
│ channel       │ threads,      │ PostMessage keys/clicks/
│ protocol      │ artifact      │ WM_CHAR, focus acquisition,
│ (cmd:N, hook) │ criteria,     │ PrintWindow capture, PNG
│               │ solver        │ encoder, magic-byte checks
│               │ verdicts      │
├───────────────┴───────────────┴────────────────────────────┤
│ knowledge/ + kbload.py + cmdsearch.py + cmdcheck.py        │
│   word lists (locally generated) + offline validator        │
│ preflight.py — routing gates before submission              │
└────────────────────────────────────────────────────────────┘
```

### Failure semantics (the envelope)

Every tool returns `{ok, code, message, hint, duration_ms, ...}`.

- `ok` = *the call itself* succeeded. Whether the work succeeded is carried
  by `state`/`code` (jobs) or `error`/`errors` (commands).
- `hint` is always the next concrete action for the agent — never a null
  pointer.
- Success paths are evidence-checked:
  - `run_commands` scans the message-mirror increment even on `cmd: 0` and
    attributes errors to the batch by its `.cmd` filename (mid-batch
    failures would otherwise be invisible);
  - screenshots are validated by magic bytes before delivery;
  - jobs finish with `solver_state` / `termination_status` /
    `effect_verified` derived from fresh solver output.

### Dialog stack (layered, cheapest-first)

| Layer | Mechanism | When |
|---|---|---|
| Dedicated | `adams_dialog_inspect` exports the dialog structure; `interface field set` / `interface push_button execute` / `interface dialog_box execute` operate it directly | Adams-built dialogs (the vast majority) |
| Message-level | `PostMessage` Enter (default button), coordinate clicks (`WM_LBUTTONDOWN/UP` with client-coord conversion), text input (`WM_CHAR` per UTF-16 unit after focus acquisition) | Native Qt dialogs (file dialogs, self-drawn windows) |
| Visual | Engine-rendered screenshots (`hardcopy` → PNG) and `PrintWindow` dialog capture, returned as MCP image content | Verification and disambiguation |

Safety properties of the message layer: only windows in the current window
list can be targeted; messages posted to a vanished window are dropped; the
real mouse cursor is never moved (concurrent human use is safe).

### Knowledge layer

`knowledge/adams_cmd.json` merges help-doc extraction (1,077 records with
examples) and macro exports (1,881 records with parameter definitions and
defaults). `adams_search_commands` searches it; `adams_validate_commands`
rejects unknown commands offline. The data files are **not** shipped
(MSC content); `tools/extract_*.py` regenerate them from a user's own
installation, with a provenance ledger (`knowledge/PROVENANCE.json`) and an
extraction-quality report (`knowledge/EXTRACTION_REPORT.md`).

## Concurrency model

- Adams processes the command channel serially on its GUI event loop
  (~2 s per round trip). Batching N commands into one `.cmd` file is the
  performance primitive.
- All channel sends happen under a per-session lock.
- No watcher threads: while waiting for a reply, the receive loop polls a
  hook (window check) every 2 s — short commands blocked by a dialog are
  detected in seconds; long commands wait for their natural reply.

## Testing

- `tests/test_*_offline.py` — 22 suites, no Adams needed (fake channel,
  tkinter/Win32 windows for the window layer, stubs for pywin32).
- `tests/smoke_test.py` — MCP contract check (tool list, schemas, in-process
  call path).
- `tests/*_live.py` — real-machine verification scripts (require a licensed
  Adams; they are author-verification, not CI).
- See [tests/README.md](../adams-mcp/tests/README.md).
