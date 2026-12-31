# Lab Line

Read [DESIGN.md](DESIGN.md) fully before writing code. It holds the rules, scope and milestones. The plan for the current milestone is in `docs/plans/`.

- One milestone at a time: propose a plan, wait for approval, stop at the end.
- Write the test first for numbers, units, confirmation and saving.
- The language model never decides what gets saved.
- Values are `Decimal`, stored as text. Never float.
- Never print, log or commit secrets.

## Commands (available from Milestone 1, Task 1)

```
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check
mypy
pytest
python simulate.py
```
