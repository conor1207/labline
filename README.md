# Lab Line

A phone agent for people whose hands are busy in a lab. Say a reading out loud. Lab Line reads it back, questions values that look wrong, and saves it only after you confirm.

The language model turns speech into a structured request. It never decides what gets saved: ordinary Python code checks the value, reads it back and waits for a yes.

**Status:** Milestone 1 of 7 is planned. Nothing runs yet. See [DESIGN.md](DESIGN.md) and [the current plan](docs/plans/2026-12-31-milestone-1.md).

Lab Line is a demo, not an official lab record. Please use made-up data.

Built with Claude Code for the Twilio Voice AI Hackathon. MIT licence.
