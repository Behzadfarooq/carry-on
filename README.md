# carry-on

A skill for Claude Code and Codex, for the work you hand over before you go to sleep. In the morning it often stands where it stood five minutes after you left, because the agent had a question, or thought it was done. Or it was compacted, and went on with details that were never true.

```
/carry-on finish the import, add the tests, and clean up the old branches
```

**It does not stop for a question.** It looks for the answer where you would send it: in what you said, in the project's rules and notes, in how the code already does it, in the official documentation, in how well-kept projects solve it. It decides, and writes down what it chose, where that comes from, and how to undo it.

**It does not stop too early.** It keeps a list of everything you asked for and goes on while a line is open. When every line is closed, it gets your own words back and compares before it may finish.

**It does not decide what is yours.** A release, a merge into the main branch, a deletion, a message, money, permissions: these wait for the morning with its suggestion beside them, unless you allowed them when you left.

**It remembers after a compaction,** in every chat, day and night. At 93% full it writes its own handoff while it still knows everything. After the compaction it gets that back, together with your own messages (a long one with its middle cut, and it says so) and the state of the code. You need no handoff by hand any more.

## How it works

A hook in both apps, no network and no model of its own:

| When | What happens |
|---|---|
| after a tool call | Is the chat 93% full? Then the agent writes the handoff now. In a smaller chat it needs more room before the app compacts: at 71% of 200,000 tokens in Claude Code, at 85% in Codex. |
| after a compaction | The agent gets the handoff, the list, your words and `git status`. |
| it wants to stop | During a run: not while the list has open lines. It may wait for a background job, whose result wakes it up. If it wants to stop four times in a row without having done anything, or twelve times without a change in the list, it may, instead of going round in circles. |
| it wants to ask | During a run: it is sent to the sources instead. |

The list and the handoff are in `.carry-on/` in your project, which git does not see.

## Install

```bash
git clone https://github.com/Behzadfarooq/carry-on ~/.claude/skills/carry-on
mkdir -p ~/.agents/skills && ln -s ~/.claude/skills/carry-on ~/.agents/skills/   # also use it from Codex
python3 -I ~/.claude/skills/carry-on/carry_on.py on
```

`on` adds one hook to `~/.claude/settings.json` and `~/.codex/hooks.json` and leaves everything else in them alone; `off` takes it out. Codex asks you to review a new hook before it runs it. It needs Python 3.9 or newer on macOS or Linux, and nothing else. Tests: `python3 -m unittest` in this folder.

## What can still stop a night

- **A sleeping computer.** On a Mac it is kept awake for up to 12 hours; the screen may go dark. A closed laptop still sleeps, and then nothing works. Use a cloud session for that.
- **Permission prompts.** Use auto mode (Claude Code) or a mode without prompts that you trust. carry-on never answers a permission prompt for you.
- **A usage limit.** Claude Code goes on by itself after the 5-hour limit if "Continue automatically at usage limit" is on.
- **Signing out, or an app that is closed.**

It uses your plan all night. Give it work that is worth that, in a project where a mistake can be undone.
