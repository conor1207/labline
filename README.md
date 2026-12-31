# Lab Line

**The voice agent that won't write down a wrong number.**

You're in a teaching lab with gloves on, and there is no lab software to log into. Phone Lab Line and say a reading out loud. It reads the value back, questions it if it looks wrong, and saves it only after you confirm. There is nothing to install or sign up for.

Built for the Twilio Voice AI Hackathon, Track 1 (The Voice AI Agent).

**Status:** the phone call, web page, CSV download and phone linking are written and tested against a stand-in for Twilio. Lab Line has not taken a real call or been hosted yet.

## A call

> **Lab Line:** Lab Line, an AI logging assistant. Tell me a reading, like "sample A, temperature, eight hundred and fifty degrees Celsius". For this demo, please use made-up data.
>
> **Caller:** Sample A, mass, fifteen grams.
>
> **Lab Line:** Fifteen, one five, grams. Mass, sample A. Is that right?
>
> **Caller:** Yes.
>
> **Lab Line:** Saved. Next?
>
> **Caller:** Sample A, mass, fifty grams.
>
> **Lab Line:** Fifty, five zero, grams. Mass, sample A. That's over three times your last reading of fifteen. Is it right?
>
> **Caller:** No, fifteen point two.
>
> **Lab Line:** Fifteen point two, one five point two, grams. Mass, sample A. Is that right?
>
> **Caller:** Yes. That's everything.
>
> **Lab Line:** Saved. You logged two readings, with none flagged. Your run code is four one seven, zero nine three. Enter it on the Lab Line page to see your log.

## Architecture

The language model turns speech into a structured request. **It never decides what gets saved.** Ordinary Python code checks the value, reads it back and waits for a yes.

```mermaid
flowchart TB
    phone([Caller's phone]) <-->|voice and keypad| relay[Twilio Conversation Relay<br/>speech to text and back]
    relay <-->|signed WebSocket| session

    subgraph server [Lab Line server]
        session[Session<br/>call state and replies]
        checks[Checks and read-back<br/>units, limits, jumps]
        gate{Yes, or<br/>key 1?}
        store[(SQLite)]
        web[Web page and CSV]
        session <--> checks
        session --> gate
        gate -->|save| store
        store --> web
    end

    session <-->|words out, request back| gemini[Gemini]
    web <--> browser([Browser])
```

One turn of a call:

1. Twilio sends the words the caller said.
2. A plain yes or no to a read-back is handled by code. So are keypad presses and requests such as "link 437093". None of these reach Gemini.
3. Anything else goes to Gemini, which returns one request such as "log" or "correct". Pydantic rejects anything malformed. After a failure or four seconds it tries once more, then asks the caller to repeat.
4. Code checks the value and builds the reply from fixed templates, so the model never words a read-back.
5. A reading is saved in one place in the code, and only after a yes or key 1.

## What it does

- **Separates sound-alike numbers.** Every value is said twice over: "fifteen, one five".
- **Questions odd values.** Impossible ones, such as a temperature below absolute zero, are refused. Unusual ones, and jumps of three times or more from the last reading, need a confirmation and are saved with a flag.
- **Keeps precision.** `15.20` stays `15.20` from the call to the CSV.
- **Handles interruptions.** If you talk over a read-back before hearing the value, a "yes" saves nothing.
- **Lets you fix mistakes.** Correct a value, undo the last reading, add a note or ask what you last logged. Press 2 to type a number when speech struggles.
- **Shows the log.** Each reading appears on a web page beside the words that were heard, with a CSV download.
- **Stays hands-free.** Link your phone once and your readings appear on your page, with no run code to write down.

Lab Line handles temperature, mass, pressure, resistance, time and length.

## Known limitations

- It has not taken a real call yet, so how well it hears speech on a phone line is untested. The [phrase test](tests/phrases.jsonl) scored 50 of 50 on typed phrases with `gemini-3.5-flash-lite`, which says nothing about speech recognition.
- It reads values back, but it can't help if the caller says yes to a wrong one.
- English only. Negative values can be spoken but not typed. It never converts units.
- The jump check needs an earlier reading of the same sample, quantity and unit.
- There are no accounts. Anyone with a run code can see that run, and caller ID can be faked (see [the web page](#the-web-page)).
- What you say goes to Google's Gemini API as text. On the free tier, outside the UK, EEA and Switzerland, Google's [terms](https://ai.google.dev/gemini-api/terms) let it use that to improve its products. Use made-up data.
- It runs as one server process with a SQLite file, sized for a demo.
- It is not an official lab record and gives no safety advice.

## AI tools used

- **Claude Code** wrote the plans, code, tests and documentation from a [design document](DESIGN.md), one milestone at a time. Claude Sonnet did most of the work and Claude Opus reviewed plans and changes.
- **Gemini** (`gemini-3.5-flash-lite`) turns each transcript into a structured request while the app runs.
- **Twilio Conversation Relay** does the speech recognition and the spoken voice.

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

## Phone calls

You need an upgraded Twilio account with the AI/ML terms accepted, a voice number and [ngrok](https://ngrok.com/download).

1. Run `.venv\Scripts\python -m pip install -e ".[dev]"` to get anything new.
2. Run `ngrok config add-authtoken <your token>` once, then `ngrok http 8000`.
3. In `.env`, set `PUBLIC_HOST` to the host ngrok shows, `TWILIO_AUTH_TOKEN` from the Twilio Console, and `PHONE_HASH_KEY` to a random value from `python -c "import secrets; print(secrets.token_hex(32))"`. `PHONE_NUMBER` is optional and is shown on the web page.
4. Start the server with `.venv\Scripts\python -m labline.main`.
5. Set the number's "A call comes in" to `https://<public host>/twiml`, method POST.

### On a call

- While a value is being read back, press 1 for yes or 2 to type it. Use `*` for the decimal point and `#` to finish.
- After 15 seconds of silence it asks if you are there, and hangs up 15 seconds later.
- Calls end after 6 minutes, with a warning at 5.
- `MAX_CONCURRENT_CALLS` (5) and `MAX_CALLS_PER_DAY` (100) can be set in `.env`. The day resets at midnight UTC.

## The web page

Open `https://<public host>/`. Enter a run code to see that call's readings, what was heard beside each one, and a CSV download. Runs are deleted after 30 days.

To skip the run code, press **Link my phone** and, on a call, type the code shown and press `#`, or say "link" and the digits. Say "unlink this phone" to undo it.

- Only a keyed hash of a linked phone's number is stored, never the number or audio.
- Someone who fakes your caller ID could link your number to their page and see readings you log afterwards. Use made-up data.
- A hidden number can't be linked.
- Your browser remembers the page. If you clear its cookies, link again. Readings logged before that can't be reached, because linked calls aren't given a run code.

## Host it

[Put Lab Line on Railway](docs/deploy.md) so it works with your computer off.

## Tests

The tests use a fake in place of Gemini, so they need no key.

```
ruff check
mypy
pytest
```

## Licence

[MIT](LICENSE).
