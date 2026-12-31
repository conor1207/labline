# Lab Line

**The voice agent that won't write down a wrong number.**

You're in a teaching lab with gloves on, and there is no lab software to log into. Phone Lab Line and say a reading out loud. It reads the value back, questions it if it looks wrong, and saves it only after you confirm. There is nothing to install or sign up for.

The language model turns speech into a structured request. It never decides what gets saved: ordinary Python code checks the value, reads it back and waits for a yes.

**Status:** Milestone 1 of 7. The call logic works by typing. There is no phone number, Gemini or web page yet. See [DESIGN.md](DESIGN.md) and [the current plan](docs/plans/2026-12-31-milestone-1.md).

## Try it

You need Python 3.12 or later. No key or account is needed.

```
git clone https://github.com/conor1207/labline
cd labline
python3.12 -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python simulate.py
```

Then type this call, one line at a time:

```
Sample A, mass, fifteen grams.
Yes.
Sample A, mass, fifty grams.
No, fifteen point two.
Yes. That's everything.
```

Until Gemini is connected, the simulator knows only a few phrases. To try anything else, type a structured request:

```
{"intent":"log","readings":[{"sample":"A","quantity":"temperature","value":"-300","unit":"°C"}]}
```

## Tests

```
ruff check
mypy
pytest
```

Lab Line is a demo, not an official lab record. Please use made-up data.

Built with Claude Code for the Twilio Voice AI Hackathon. MIT licence.
