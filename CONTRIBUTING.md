# Contributing

## Scope

This project drives a real Adams installation. Contributions should respect
its core constraints — read [adams-mcp/AGENTS.md](adams-mcp/AGENTS.md) first
(engineering discipline, in Chinese) and
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (English overview).

The two hard rules:

1. **Adams semantics must have a source.** Any claim about Adams behavior in
   code or docs must be marked with its evidence (`✅` real-machine verified,
   `📖` from the official help docs, `👤` confirmed) or be treated as unknown.
   See the [facts ledger](adams-mcp/docs/adams-facts.md).
2. **The knowledge base ships no MSC content.** `knowledge/*.json` data files
   are generated from the user's own installation and are git-ignored. Do not
   commit them.

## Language

- Code comments and internal docs: Chinese (project origin).
- User-facing summary docs (`README.md`, `docs/ARCHITECTURE.md`,
  `tests/README.md`): English.
- New cross-referenced docs should keep this split.

## Testing

Every change should keep the offline suites green:

```bash
python adams-mcp/tests/smoke_test.py
# plus each tests/test_*_offline.py (see tests/README.md)
```

Real-machine behavior changes additionally need a verification note in the
facts ledger, with the same evidence discipline.

## Commit conventions

One logical change per commit; describe the *behavior* change, not the
development process. No evaluation/process codes in code comments.
