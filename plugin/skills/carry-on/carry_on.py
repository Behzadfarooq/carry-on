"""carry-on: an agent that keeps working while the person is away, and that knows after a compaction what it knew before.

python3 -I carry_on.py on | off        add the hook to Claude Code and Codex, or take it out
python3 -I carry_on.py start | stop    what the agent runs when the person hands over the work, or takes it back
python3 -I carry_on.py hook            what both apps run at the events below

When nearly full     save the record first, then ask the agent for a fuller handoff. Check again just before compaction.
After a compaction   the agent gets back the handoff, the person's own words and the state of the code.
When it wants to stop, during a run: it goes on while its list has open lines, then compares the list with their words.
When it wants to ask, during a run: it looks for the answer itself and decides.

It uses no network and no model. What it knows about a chat comes from the record the app keeps of it.
"""
import argparse, collections, contextlib, datetime, fcntl, hashlib, json, os, re, shlex, shutil, signal, subprocess, sys, tempfile, time

HOME = os.path.expanduser("~/.carry-on")
CLAUDE = os.path.expanduser("~/.claude/settings.json")
CODEX_HOME = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
FULL = 0.93          # how full a chat is when its handoff is due
ROOM = 25_000        # tokens the handoff and one more step need before the app compacts by itself, which can be earlier than that
STEP = 30_000        # tokens one step brings in at most; a picture is written down much longer than it counts
AGAIN = 8_000        # tokens after which it is asked once more for a handoff it did not write
IDLE = 3             # times in a row the agent may want to stop without having done anything
STUCK = 12           # the same with work in between, but no change in its list
BACK = 9_500         # characters that come back after a compaction; Claude Code takes 10,000
COMMON = {"SessionStart": "compact", "PostToolUse": "", "Stop": "", "PreCompact": ""}
EVENTS = {CLAUDE: {**COMMON, "PreToolUse": "AskUserQuestion"}, os.path.join(CODEX_HOME, "hooks.json"): COMMON}
# What the apps and other agents send as if it were typed.
MACHINE = re.compile(r"\s*(?:<(?:task-notification|agent-message|cross-session-message|teammate-message|scheduled-task|side-sessions-event|ci-monitor-event|local-command|bash-|system-reminder)|\[SYSTEM|\[Request interrupted|Another Claude session sent|Stop hook feedback|This session is being continued|Base directory for this skill|From (?:the |a )?(?:Claude|Codex)[^\n:]{0,120}, not )")

AUTOMATIC = re.compile(r"(?:This is an app-generated request for a suggested next user message\. The user did not write this message\."
                       r"|The context window filled up while you were working, so the conversation was compacted\. Please continue from where you left off\.\Z)")

DECIDE = """Find the answer yourself, from the best source that has it, in this order:
1. The person: what they said in this chat, the project's rules (CLAUDE.md, AGENTS.md), its notes and decision records, and any place those files point to.
2. The code: how this project already does the same thing. Read the neighbours, the tests, and why it was done that way in the git history.
3. The official documentation, for the version in use.
4. How well-kept projects solve exactly this.
Look until the sources agree or you have read them all; one search is not a look. Their words win over the code's habits, the code's habits over general advice. Among answers that fit, take the simplest that can be undone.
Then do it, and write it down: `- [x] DECIDED <question>: <answer>. Because <source, with its place>. To undo: <how>`.
Only what cannot be undone or reaches other people stays theirs, unless they allowed it when they handed over: releasing, merging into the main branch, deleting what you did not make, sending, spending, changing permissions or secrets. Write `- [morning] <question>. I would: <your answer, and why>` and go on with everything that does not depend on it."""
RULES = """[carry-on] The run has begun. The person is away until it is done; a question would wait for hours, so nobody is asked.
Your list: %s
Make it now, before the work: one line for each thing they asked for, `- [ ] <thing>`, in their order, with nothing left out. Add what you discover. Close a line only as `- [x] <thing>: <the proof: the command and its result, or where to see it>`.
When you would ask something:
""" + DECIDE + """
When something fails, find the cause and fix it; after three different attempts write down what you tried, mark the line `- [morning]` and take the next one. A command that hangs is stopped and run another way. Never make a check pass by weakening it.%s"""
MANUAL = "\nTell the person in one line before anything else: this chat asks for permission step by step (%s), so the run will stop at the first prompt; auto mode avoids that."
GO_ON = """[carry-on] Not yet: the person is away and will not answer. %s
%s
If you wanted to ask something:
""" + DECIDE
WAITING = """This still runs in the background:
%s
If an open line cannot go on before one of them has a result, write `(waits for: <its id>)` behind that line. If all open lines wait, end your turn again: the result wakes you up. A server or a watcher never has a result, and a job that has hung neither: do not wait for those, go on."""
COMPARE = """[carry-on] Every line is closed. Before you finish, compare the list (%s) with what the person really asked for, word for word:
%s

Is anything missing, only partly done, or closed without a proof you can point to? Then open that line again (`- [ ]`) and do it. If all of it is there, end with a short report: what is done and how to see it, what you decided for them and how to undo it, and what waits for them."""
HANDOFF = """[carry-on] This chat is %d%% full. An automatic handoff is saved. Before any other work, replace it with your fuller handoff. Write to:
%s
At most 5,000 characters, facts only, each marked CHECKED (you looked just now; say how) or REPORTED (from earlier in this chat):
1. What the person wants in the end, and the limits they set.
2. What is finished, with the proof. What is half done, and exactly where it stands.
3. The files that matter: path, what it is for, its state.
4. Decisions: what, who made it, why. What was tried and did not work.
5. Traps: names, numbers, ids, commands and paths that are easy to get wrong, copied exactly.
6. The next step.
Check the state of the code and of anything still running before you write it down. Then go on with the work; if something important changes before the chat is shortened, change the file."""
AFTER = """[carry-on] This chat was just shortened. The summary above can leave things out and get details wrong. What follows was saved before or read from the records just now; where they differ, this counts. Before you state something from the summary that is not here, look it up (in the files, in git, or in this chat's record: %s).
%s"""


def name_of(event):
    """A name of its own for each chat, which is safe as the name of a file."""
    return hashlib.sha256(event["session_id"].encode()).hexdigest()[:16]


@contextlib.contextmanager
def state_of(event):
    """What is kept about one chat between two events. Saved on leaving."""
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    path = os.path.join(HOME, name_of(event) + ".json")
    with open(path + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        kept = {}
        with contextlib.suppress(OSError, ValueError), open(path, encoding="utf-8") as f:
            kept = json.load(f)
        yield kept
        save(path, kept)


def save(path, content, mode=0o600):
    """Writes the whole file or nothing, through a link if the path is one."""
    path = os.path.realpath(path)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=os.path.dirname(path), delete=False) as f:
        if isinstance(content, str):
            f.write(content)
        else:
            json.dump(content, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.chmod(f.name, mode)
    os.replace(f.name, path)


def read(path):
    with contextlib.suppress(OSError, TypeError), open(path, encoding="utf-8", errors="replace") as f:
        return f.read()
    return ""


def folder_of(event):
    """Where this chat's list and handoff are: in the project, because an agent may be allowed to write only there, and unseen by git."""
    top = os.path.join(event["cwd"], ".carry-on")
    if os.path.islink(top):   # it would lead out of the project
        top = os.path.join(HOME, "chats")
    folder = os.path.join(top, name_of(event))
    os.makedirs(folder, exist_ok=True)
    with contextlib.suppress(FileExistsError), open(os.path.join(top, ".gitignore"), "x") as f:
        f.write("*\n")
    return folder


def fresh(event, name):
    """The place of a new file for this chat; an older one is kept beside it."""
    path = os.path.join(folder_of(event), name)
    with contextlib.suppress(FileNotFoundError):
        os.replace(path, path[:-3] + "-before.md")
    return path


def cards(answers):
    """What the person picked or wrote on question cards, given as (question, answer)."""
    return "\n".join("%s → %s" % (q, ", ".join(a) if isinstance(a, list) else a) for q, a in answers if not str(a).startswith("[User did not answer"))


def typed(record, progress=None, through=None):
    """The person's own messages in a chat, oldest first, as either app keeps them. What an agent or a tool wrote is never one,
    whatever it looks like: only the app says who sent a message, in the outermost fields of a line."""
    found, asked, automatic = {}, set(), set()
    with contextlib.suppress(OSError, TypeError), open(record, "rb") as f:
        # Claude can start compaction before flushing its last tool turn to the transcript.
        deadline = time.monotonic() + 1
        tool = through.encode() if through else None
        while True:
            line = f.readline()
            if not line:
                if tool and time.monotonic() < deadline:
                    time.sleep(0.025)
                    continue
                break
            if tool and tool in line:
                tool = None
            if not re.search(rb'"kind":"human"|"role":"user","content":"|"UserMessage"|"AskUserQuestion"|"answers":|"task_started"', line) and not (
                    progress is not None and (b'"AgentMessage"' in line or b'"type":"assistant"' in line)):
                continue
            with contextlib.suppress(ValueError, KeyError, TypeError, AttributeError):
                r = json.loads(line)
                if r.get("isSidechain") or r.get("turnOrigin") == "host_synthetic" or r.get("promptSource") == "system":
                    continue
                if r["type"] == "event_msg":
                    event = r["payload"]
                    turn = event.get("turn_id")
                    if event["type"] == "task_started":
                        source = (event.get("turn_attribution") or {}).get("turn_trigger")
                        if turn and source and source not in ("composer", "remote_ios", "edit_user_message", "send_user_message_async_question"):
                            automatic.add(turn)
                        continue
                    if event["type"] != "item_completed":
                        continue
                    item = event["item"]
                    if item["type"] == "AgentMessage" and progress is not None:
                        progress.extend(b["text"] for b in item["content"] if b.get("text"))
                    if item["type"] != "UserMessage":
                        continue
                    if turn in automatic or (item.get("client_id") or "")[14:15] == "7":
                        automatic.discard(turn)
                        continue
                    id, content = item["id"], item["content"]
                elif r["type"] == "attachment" and r["attachment"]["type"] == "queued_command" and r["attachment"]["origin"]["kind"] == "human":
                    id, content = r["uuid"], r["attachment"]["prompt"]
                elif r["type"] == "assistant":
                    if progress is not None:
                        progress.extend(b["text"] for b in r["message"]["content"] if b["type"] == "text" and b.get("text"))
                    asked.update(b["id"] for b in r["message"]["content"] if b["type"] == "tool_use" and b["name"] == "AskUserQuestion")
                    continue
                elif r["type"] == "user" and isinstance(r.get("toolUseResult"), dict) and r["message"]["content"][0]["tool_use_id"] in asked:
                    id, content = r["uuid"], cards(r["toolUseResult"]["answers"].items())
                elif r["type"] == "user" and not (r.get("isMeta") or r.get("isCompactSummary")) and (r.get("origin") or {}).get("kind", "human") == "human":
                    id, content = r["uuid"], r["message"]["content"]
                else:
                    continue
                text = content if isinstance(content, str) else "\n".join(b["text"] for b in content if b.get("type", "text") == "text")
                card = re.fullmatch(r"\s*<send_user_message_question_reply>(.*)</send_user_message_question_reply>\s*", text, re.S)
                if card and r["type"] == "event_msg":
                    text = cards((a["question"], a["answer"]) for a in json.loads(card[1]))
                command = re.match(r"\s*<command-(?:message|name)>.*?<command-name>(.*?)</command-name>(?:.*?<command-args>(.*?)</command-args>)?|\s*<command-name>(.*?)</command-name>(?:.*?<command-args>(.*?)</command-args>)?", text, re.S)
                if command:
                    text = " ".join(filter(None, command.groups())).strip()
                text = re.sub(r"\A\s*(?:<system-reminder.*?</system-reminder[^>]*>\s*)+", "", text, flags=re.S).strip()
                if text and not MACHINE.match(text) and not AUTOMATIC.match(text) and not text.startswith("/compact"):
                    found[id] = text   # an app can write one message down twice
    return list(found.values())


def last_count(written, event, since):
    """The newest count of tokens in a piece of a record: how many the chat holds, how many it can hold, at how many the app
    compacts it, and how much was written after that count. Nothing if there is none."""
    after = 0
    for line in reversed(written.split(b"\n")):
        with contextlib.suppress(ValueError, KeyError, TypeError):
            if b'"token_count"' in line[:400]:
                r = json.loads(line)
                holds, window = r["payload"]["info"]["last_token_usage"]["total_tokens"], r["payload"]["info"]["model_context_window"]
                compacts = 0.945 * window
            elif b'"type":"assistant"' in line and b'"usage"' in line:
                r = json.loads(line)
                u = r["message"]["usage"]
                holds = 0 if r.get("isSidechain") else u["input_tokens"] + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("output_tokens", 0)
                window = (event.get("context_window") or {}).get("context_window_size") or (1_000_000 if holds > 200_000 else 200_000)
                compacts = window - 33_000
            else:
                holds = 0
            if holds and r.get("timestamp", "9") > since:   # after a compaction the app writes some older messages down again
                return holds, window, compacts, after
        after += len(line) + 1
    return None


def fullness(event, kept):
    """The same for the whole chat, from what was written since the last look. The app counts only with each answer, so what
    came in after it is estimated, at four letters a token."""
    path = event.get("transcript_path") or ""
    size = os.path.getsize(path) if os.path.exists(path) else 0
    reach = 1_000_000 if "at" not in kept else size - kept["at"]
    while size:
        with open(path, "rb") as f:
            f.seek(max(0, size - reach))
            found = last_count(f.read(size - f.tell()), event, kept.get("since", ""))
        if found:
            kept.update(holds=found[:3], counted=size - found[3])
        if found or "at" in kept or reach >= min(size, 60_000_000):
            break
        reach *= 4   # one tool's result can be longer than that
    kept["at"] = size
    holds, window, compacts = kept.get("holds") or (0, 1_000_000, 1_000_000)
    return holds + min(STEP, (size - kept.get("counted", size)) // 4), window, compacts


def due(event, kept):
    """What to say when the handoff is due: once for each filling of the chat, and again if it was not written."""
    if kept.get("asked"):
        saved = read(kept["handoff"]).strip()
        if saved and saved != kept.get("automatic"):
            return ""
    holds, window, compacts = fullness(event, kept)
    if holds < min(FULL * window, compacts - ROOM) or kept.get("asked") and holds < kept["asked"] + AGAIN:
        return ""
    if not kept.get("asked"):
        save_handoff(event, kept)
    kept["asked"] = holds
    return HANDOFF % (100 * holds // window, kept["handoff"])


def shorten(text, longest, where=""):
    return text if len(text) <= longest else text[:longest].rsplit("\n", 1)[0] + "\n… [cut here%s]" % (", the rest is in " + where if where else "")


def middle(text, longest):
    """A message that is too long loses its middle, because what matters is often said last."""
    return text if len(text) <= longest else text[:longest // 3] + " … [middle cut, whole in the chat's record] … " + text[-(longest * 2 // 3 - 50):]


def newest(words, longest):
    """The last message, the first one, which set the goal, and as many of those before the last as fit."""
    if not words:
        return ""
    line = lambda text, most: "- " + middle(text, most).replace("\n", "\n  ")
    last = [line(words[-1], longest // 2)]
    first = [line(words[0], longest // 4)] if len(words) > 1 else []
    for n in range(len(words) - 2, 0, -1):
        one = line(words[n], longest // 4)
        if sum(map(len, first + last)) + len(one) > longest - 80:
            last.insert(0, "- … [%d earlier messages, in the chat's record]" % n)
            break
        last.insert(0, one)
    return "\n".join(first + last)


def git_state(event):
    git = subprocess.run(["git", "-C", event["cwd"], "status", "--short", "--branch"], capture_output=True, text=True)
    if git.returncode == 0:
        last = subprocess.run(["git", "-C", event["cwd"], "log", "-3", "--format=%h %<(90,trunc)%s (%cr)"], capture_output=True, text=True).stdout
        return "## The code right now (%s)\n%s\nLast commits:\n%s" % (event["cwd"], shorten(git.stdout, 500), last)
    return ""


def save_handoff(event, kept):
    """Save evidence before asking the agent, which may have no more turns."""
    if not kept.get("handoff"):
        kept["handoff"] = fresh(event, "handoff.md")
    progress = collections.deque(maxlen=3)
    words = typed(event.get("transcript_path"), progress, kept.get("last_tool"))
    parts = ["# Automatic handoff", "Working directory: " + event["cwd"]]
    if words:
        parts.append("## User messages\n" + newest(words, 1600))
    if progress:
        parts.append("## Recent agent updates (unverified)\n" + newest(list(progress), 1500))
    if kept.get("list"):
        parts.append("## Task list\n" + shorten(read(kept["list"]), 700, kept["list"]))
    parts.append(git_state(event))
    kept["automatic"] = "\n\n".join(parts).strip()
    save(kept["handoff"], kept["automatic"])


def after_compaction(event, kept):
    """What the agent gets back, within what the app takes."""
    kept.update(asked=0, holds=None, last_tool=None, since=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z")
    parts = []
    if kept.get("list"):
        parts.append("## The run is still on\nThe person is away; nobody is asked. When you would ask something: look in their words and the project's rules, then in the code and its history, then in the official documentation, decide, and note it in the list as `- [x] DECIDED …`. What cannot be undone or reaches other people waits as `- [morning] …`.\nYour list (%s):\n%s" % (kept["list"], shorten(read(kept["list"]), 1500, kept["list"])))
    git = git_state(event)
    if git:
        parts.append(git)
    automatic = kept.pop("automatic", "")
    handoff = read(kept.get("handoff")).strip() or automatic
    if handoff:
        heading = "" if handoff == automatic else "## The handoff you wrote before\n"
        parts.append(heading + shorten(handoff, 3800, kept["handoff"]))
    room = BACK - len(AFTER) - len(event.get("transcript_path") or "") - sum(map(len, parts)) - 100
    words = newest(typed(event.get("transcript_path")), max(800, room))
    if words:
        parts.insert(0, "## What the person said, in their own words\n" + words)
    kept["handoff"] = ""   # used; the next one is written when the chat fills up again
    return (AFTER % (event.get("transcript_path"), "\n".join(parts)))[:BACK]


def begin(event, kept):
    end(kept)   # a run that was still on
    kept.update(list=fresh(event, "list.md"), seen="", same=0, idle=0, steps=0, compared="")
    if sys.platform == "darwin" and shutil.which("caffeinate"):   # the screen may go dark, the computer must not sleep
        kept["awake"] = subprocess.Popen(["caffeinate", "-i", "-t", "43200"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True).pid
    mode = event.get("permission_mode")
    return RULES % (kept["list"], MANUAL % mode if mode in ("default", "plan") else "")


def end(kept):
    awake = kept.pop("awake", None)
    if awake and "caffeinate" in subprocess.run(["ps", "-o", "comm=", "-p", str(awake)], capture_output=True, text=True).stdout:
        os.kill(awake, signal.SIGTERM)
    kept["list"] = ""


def wants_to_stop(event, kept):
    """Why the agent goes on, or nothing when it may stop."""
    text = read(kept["list"])
    now = hashlib.sha256(text.encode()).hexdigest()
    lines = re.findall(r"^\s*[-*] \[[^\]]*\].*", text, re.M)
    left = [line for line in lines if re.match(r"\s*[-*] \[ ?\]", line)]
    if lines and not left:
        if kept["compared"] == now:
            return end(kept)
        kept["compared"] = now
        return COMPARE % (kept["list"], newest(typed(event.get("transcript_path")), 6000))
    running = {str(t.get("id")): t.get("description") or t.get("command") or "" for t in event.get("background_tasks") or [] if t.get("status") == "running"}
    waits = [re.search(r"\(waits for: *([^)]+?) *\)", line) for line in left]
    if left and all(w and w[1] in running for w in waits):   # the result wakes it up
        kept["idle"] = 0
        return None
    kept["idle"] = 0 if kept["steps"] else kept["idle"] + 1
    kept["same"] = kept["same"] + 1 if now == kept["seen"] else 0
    kept.update(seen=now, steps=0)
    if kept["idle"] > IDLE or kept["same"] >= STUCK:   # it goes round in circles; better to stop than to burn the night
        return end(kept)
    says = GO_ON % ("Your list has %d open lines:" % len(left) if lines else "Your list is missing. Make it first, in %s, from everything they asked for." % kept["list"], shorten("\n".join(left), 2000, kept["list"]))
    return says + "\n" + WAITING % "\n".join("- %s: %s" % task for task in running.items()) if running else says


def begins_or_ends(event):
    """"start" or "stop" if this very program was just run with it, by itself; a mere mention of it is no command."""
    ran = (event.get("tool_input") or {}).get("command") or ""
    if isinstance(ran, list):
        ran = ran[2] if len(ran) == 3 and os.path.basename(ran[0]) in ("bash", "zsh", "sh") and ran[1] in ("-c", "-lc") else shlex.join(map(str, ran))
    with contextlib.suppress(ValueError):   # an open quote
        words = shlex.split(ran)
        if len(words) == 4 and words[:2] == ["python3", "-I"] and mine(words[2]) and words[3] in ("start", "stop"):
            return words[3]
    return ""


def mine(path):
    return os.path.realpath(os.path.expanduser(path)) == os.path.realpath(__file__)


def hook(event):
    """What the app is to do now."""
    if event.get("agent_id"):   # a helper; its chat carries on
        return None
    name = event["hook_event_name"]
    with state_of(event) as kept:
        if name == "SessionStart":
            return {"additionalContext": after_compaction(event, kept)} if event.get("source") == "compact" else None
        if name == "PreCompact":
            # The app may log its token count only after PostToolUse, then compact immediately.
            current = read(kept.get("handoff")).strip()
            if not current or current == kept.get("automatic"):
                save_handoff(event, kept)
            return None
        if name == "PreToolUse":
            return {"permissionDecision": "deny", "permissionDecisionReason": GO_ON % ("Do not wait for an answer.", "")} if kept.get("list") else None
        if name == "PostToolUse":
            kept["last_tool"] = event.get("tool_use_id")
            kept["steps"] = kept.get("steps", 0) + 1
            command = begins_or_ends(event)
            if command == "start":
                return {"additionalContext": begin(event, kept)}
            if command:
                end(kept)
            says = due(event, kept)
            return {"additionalContext": says} if says else None
        if name == "Stop":
            says = due(event, kept) or kept.get("list") and wants_to_stop(event, kept)
            return {"decision": "block", "reason": says} if says else None


def ours(hook):
    with contextlib.suppress(ValueError):   # a command with an open quote is not
        words = shlex.split(hook.get("command") or "")
        return len(words) == 4 and words[:2] == ["python3", "-I"] and mine(words[2]) and words[3] == "hook"
    return False


def switch(on):
    """Puts the hook into both apps' settings or takes it out, leaving everything else in them as it was."""
    mine, found = {"type": "command", "command": "python3 -I %s hook" % shlex.quote(os.path.abspath(__file__)), "timeout": 60}, {}
    for path in EVENTS:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                try:
                    found[path] = json.load(f)
                except ValueError as e:
                    sys.exit("carry-on: %s is not valid JSON (%s). Nothing was changed." % (path, e))
        elif on and os.path.isdir(os.path.dirname(path)):   # else that app is not on this computer
            found[path] = {}
    for path, settings in found.items():
        hooks = settings.setdefault("hooks", {})
        for event, matcher in EVENTS[path].items():
            groups = []
            for group in hooks.pop(event, []):
                others = [h for h in group.get("hooks", []) if not ours(h)]
                if others or not group.get("hooks"):
                    groups.append(dict(group, hooks=others))
            if on:
                groups.append({**({"matcher": matcher} if matcher else {}), "hooks": [mine]})
            if groups:
                hooks[event] = groups
        if not hooks:
            del settings["hooks"]
    for path, settings in found.items():   # only once both are ready
        save(path, settings, os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o600)
        print("%s: %s" % ("on" if on else "off", path))
    if on:
        print("Codex runs a new hook only after you have trusted it: start `codex` in a terminal, it asks you to review it.")


def main():
    parser = argparse.ArgumentParser(prog="carry_on.py")
    parser.add_argument("command", choices=("on", "off", "start", "stop", "hook"))
    given = parser.parse_args().command
    if given == "hook":
        event = json.load(sys.stdin)
        says = hook(event)
        if says:
            print(json.dumps(says if "decision" in says else {"hookSpecificOutput": dict(says, hookEventName=event["hook_event_name"])}))
    elif given == "start":   # the hook sees this command and does the rest, because only it knows which chat this is
        print("If the app does not provide a [carry-on] note with the list location, Carry On is not switched on. Start a new session and complete any review the app offers.")
    elif given == "stop":
        print("The run has ended.")
    else:
        switch(given == "on")


if __name__ == "__main__":
    main()
