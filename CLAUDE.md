# Lab Line

Read [DESIGN.md](DESIGN.md) fully before writing code. It holds the rules, scope and milestones. The plan for the current milestone is in `docs/plans/`.

- One milestone at a time: propose a plan, wait for approval, stop at the end.
- Write the test first for numbers, units, confirmation and saving.
- The language model never decides what gets saved.
- Values are `Decimal`, stored as text. Never float.
- `Session._save` is the only place readings are saved, and only after `split_yes` recognises a yes or key 1 is pressed while confirming.
- Never print, log or commit secrets.

## Commands

```
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check
mypy
pytest
python simulate.py
```

## Who does what

To save credits, Sonnet does the routine work: plans, code, tests and docs. The `opus-advisor` subagent checks two things only: each milestone plan before approval, and each milestone's changes before merge. Don't call it for anything smaller.
