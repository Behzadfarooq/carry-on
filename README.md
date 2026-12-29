# Carry On

Give your agent a task list. Carry On helps it work through questions, save a handoff before the chat fills up, and resume with the details it needs.

Carry On uses your existing plan. It saves notes locally and leaves permissions to you.

## Install

On macOS or Linux, paste the line for your app into Terminal. Use both lines if you use both apps. You need Python 3.9+, Git and the current CLI for each app you choose.

**Claude Code**

```sh
claude plugin install carry-on --marketplace Behzadfarooq/carry-on
```

**Codex**

```sh
codex plugin marketplace add Behzadfarooq/carry-on && codex plugin add carry-on@carry-on && codex
```

Codex asks for approval at startup. If only Carry On’s four commands are pending, choose **Trust all and continue**. If anything else is listed, choose **Review hooks** and approve only what you recognize. Updates can require another review.

## Try it

In a new chat, say **“Use Carry On to finish the import and run its tests.”** You can also type `/carry-on` in Claude Code or select Carry On from the `$` menu in Codex and add your task. The agent starts by making a task list. Automatic handoffs also work outside a run.

**It looks for answers.** It checks your instructions, project rules, notes, code and official documentation. It records what it decided, where the answer came from and how to undo the change.

**It tracks unfinished work.** It keeps a list of everything you asked for and goes on while a line is open. When every line is closed, it gets your own words back and compares before it may finish.

**You control consequential actions.** A release, a merge into the main branch, a deletion, a message, money, permissions: these wait for the morning with its suggestion beside them, unless you allowed them when you left.

**It saves a handoff before the app shortens a chat.** Carry On saves your requests, recent agent updates, the task list if there is one, and the current Git state. It then asks the agent for a fuller account. If the agent runs out of room, the automatic note is already there. Agent updates are reports to verify.

## How it works

A hook in both apps, no network and no model of its own:

| When | What happens |
|---|---|
| after a tool call | Carry On saves a note at 93% or earlier when it estimates the app will shorten the chat sooner. This requires a chat record with a token count. |
| just before compaction | It checks again, even when the count arrived too late. It updates its automatic note and keeps a handoff the agent wrote. |
| after a compaction | The agent gets the handoff, the list, your words and `git status`. |
| it wants to stop | During a run: not while the list has open lines. It may wait for a background job, whose result wakes it up. If it wants to stop four times in a row without having done anything, or twelve times without a change in the list, it may, instead of going round in circles. |
| it wants to ask | During a run: it is sent to the sources instead. |

The list and handoff live in the project's Git-ignored `.carry-on/` folder. The automatic note can only include messages the app has written to its record. When the final tool call is missing it waits up to one second for it. The next chat gets an excerpt and the file path if the note is long.

## What can still stop a night

- **A sleeping computer.** On a Mac it is kept awake for up to 12 hours; the screen may go dark. A closed laptop still sleeps, and then nothing works. Use a cloud session for that.
- **Permission prompts.** Use auto mode (Claude Code) or a mode without prompts that you trust. carry-on never answers a permission prompt for you.
- **A usage limit.** Claude Code goes on by itself after the 5-hour limit if "Continue automatically at usage limit" is on.
- **Signing out, or an app that is closed.**

Give it work you can review and undo.

<details>
<summary>Prefer to install inside Claude Code?</summary>

In Claude Code 2.1.337 or later, type `/plugin install` and paste `Behzadfarooq/carry-on` after a space. [Claude Code installation guide](https://code.claude.com/docs/en/plugins/install#install-from-a-git-address).

</details>

## Remove

In Claude Code, enter `/plugin uninstall carry-on@carry-on`. For Codex, run `codex plugin remove carry-on@carry-on` in Terminal. Start a new chat after removing the plugin. Your local notes remain on your computer.

<details>
<summary>Already installed with git clone?</summary>

If you used the old three-command setup, you can keep it. To switch to the plugin, first run `python3 -I carry_on.py off` from your original checkout. That turns off the old integration in both apps. Install the plugin in each app you want. Do not run the old `on` command alongside the plugin.

</details>

## Development

Run `python3 -B -m unittest` from the repository root.
