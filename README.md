# Lab Line

**The voice agent that won't write down a wrong number.**

You're in a teaching lab with gloves on, and there is no lab software to log into. Phone Lab Line and say a reading out loud. It reads the value back, questions it if it looks wrong, and saves it only after you confirm. There is nothing to install or sign up for.

The language model turns speech into a structured request. It never decides what gets saved: ordinary Python code checks the value, reads it back and waits for a yes.

**Status:** Milestone 2 of 7. You can talk to it by typing, and Gemini understands ordinary sentences. There is no phone number or web page yet. See [DESIGN.md](DESIGN.md) and [the current plan](docs/plans/2026-12-31-milestone-2.md).

## Set up

You need Python 3.12 or later.

Windows (PowerShell):

```
git clone https://github.com/conor1207/labline
cd labline
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
copy .env.example .env
notepad .env
```

Mac or Linux:

```
git clone https://github.com/conor1207/labline
cd labline
python3.12 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
cp .env.example .env
```

For Gemini, put a key from [Google AI Studio](https://aistudio.google.com/app/apikey) after `GEMINI_API_KEY=` in `.env`. Git ignores that file. Never commit it or paste the key anywhere else. Skip the `copy` line if you already have a `.env`, because it would replace your key.

## Try it

On Windows write `.venv\Scripts\python`; on Mac or Linux, `.venv/bin/python`.

```
.venv\Scripts\python simulate.py --gemini    # talk to it by typing
.venv\Scripts\python -m labline.phrase_check  # measure how well Gemini understands
```

Without `--gemini` no key is needed, but the simulator knows only the example call:

```
Sample A, mass, fifteen grams.
Yes.
Sample A, mass, fifty grams.
No, fifteen point two.
Yes. That's everything.
```

On the free tier, Google may limit how fast and how often you can call it. The phrase test waits 4 seconds between phrases; use `--delay 8` if phrases are reported as "not run" with status 429, which can also mean the day's limit is used up.

If you see status 400 or 403, check the key in `.env`. For 404, check `GEMINI_MODEL`.

## Tests

The tests use a fake in place of Gemini, so they need no key.

```
ruff check
mypy
pytest
```

Lab Line is a demo, not an official lab record. Please use made-up data.

Built with Claude Code for the Twilio Voice AI Hackathon. MIT licence.
