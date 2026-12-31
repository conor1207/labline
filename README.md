# Lab Line

**The voice agent that won't write down a wrong number.**

You're in a teaching lab with gloves on, and there is no lab software to log into. Phone Lab Line and say a reading out loud. It reads the value back, questions it if it looks wrong, and saves it only after you confirm. There is nothing to install or sign up for.

The language model turns speech into a structured request. It never decides what gets saved: ordinary Python code checks the value, reads it back and waits for a yes.

**Status:** Milestone 1 of 7 is planned. Nothing runs yet. See [DESIGN.md](DESIGN.md) and [the current plan](docs/plans/2026-12-31-milestone-1.md).

Lab Line is a demo, not an official lab record. Please use made-up data.

Built with Claude Code for the Twilio Voice AI Hackathon. MIT licence.
