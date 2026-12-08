#!/usr/bin/env python3
"""Mark tmux tabs with the state of the Claude Code sessions in them.

Started by ~/.tmux.conf (run-shell -b). Every 2 s it sets the window option
@claude_state to a marker for the most urgent Claude session in each tab
(🔸 waiting for input, 🔹 working, nothing when idle), which the status bar and
iTerm2 title show after the tab name. Claude panes with an empty title (e.g.
`claude attach` viewers) get "✳ <session name>" as title, so automatic tab
naming works there too.

Reads Claude Code internals: ~/.claude/sessions/<pid>.json (never the *.key
files). If Claude Code changes those records, the emoji just stop appearing.
One copy runs per tmux server; it exits when the server goes away.
After editing this file: pkill -f claude_status.py; tmux source ~/.tmux.conf
"""
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

SESSIONS_DIR = Path.home() / ".claude" / "sessions"
INTERVAL = 2.0

# Record status -> marker, most urgent first. Claude writes waiting (with waitingFor,
# e.g. "input needed"), busy and idle; idle and anything else show nothing.
MARKERS = {
    "waiting": "🔸",
    "busy": "🔹",
}
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


# ---- functional core -------------------------------------------------------

def parse_ps(text: str) -> dict[int, tuple[int, str]]:
    """`ps -A -o pid=,ppid=,args=` output -> {pid: (ppid, args)}."""
    rows = (line.split(None, 2) for line in text.splitlines())
    return {int(r[0]): (int(r[1]), r[2] if len(r) > 2 else "")
            for r in rows if len(r) >= 2 and r[0].isdigit() and r[1].isdigit()}


def is_claude(args: str) -> bool:
    """The claude launcher, or the versioned binary it runs (e.g. .../versions/2.1.339)."""
    program = os.path.basename(args.split(" ", 1)[0]) if args else ""
    return program == "claude" or bool(VERSION_RE.match(program))


def descendants(root: int, procs: dict[int, tuple[int, str]]):
    """Processes under root, breadth first (root excluded)."""
    children: dict[int, list[int]] = {}
    for pid, (ppid, _) in procs.items():
        children.setdefault(ppid, []).append(pid)
    queue = list(children.get(root, []))
    while queue:
        pid = queue.pop(0)
        yield pid
        queue.extend(children.get(pid, []))


def attach_target(args: str) -> str | None:
    """`claude attach <id|name>` -> <id|name>."""
    parts = args.split()
    return parts[parts.index("attach") + 1] if "attach" in parts[1:-1] else None


def record_for(pid: int, args: str, records: list[dict]) -> dict | None:
    """The record that owns this process's conversation.

    A parked session's conversation lives in its background job; an attach viewer
    shows a background job chosen by id or name.
    """
    by_pid = {r.get("pid"): r for r in records}
    jobs = {r.get("jobId"): r for r in records if r.get("kind") == "bg" and r.get("jobId")}
    target = attach_target(args)
    if target is not None:
        named = (r for r in jobs.values() if r.get("name") == target)
        return jobs.get(target) or next(named, None)
    own = by_pid.get(pid)
    if own is None:
        return None
    return jobs.get(own.get("parkedJobId"), own)


def claude_record(pane_pid: int, procs, records) -> dict | None:
    """The record of the first Claude process under a pane that has one."""
    found = (record_for(pid, procs[pid][1], records)
             for pid in descendants(pane_pid, procs) if is_claude(procs[pid][1]))
    return next(filter(None, found), None)


def most_urgent(states) -> str:
    """Marker for the most urgent state present, or '' if none."""
    return next((mark for state, mark in MARKERS.items() if state in states), "")


def plan(panes: list[dict], procs, records) -> tuple[dict[str, str], dict[str, str]]:
    """-> ({window_id: marker}, {pane_id: title to set})."""
    states: dict[str, list[str]] = {}
    titles: dict[str, str] = {}
    for pane in panes:
        states.setdefault(pane["window"], [])
        record = claude_record(pane["pid"], procs, records)
        if record is None:
            continue
        states[pane["window"]].append(record.get("status"))
        if not pane["title"].strip() and record.get("name"):
            titles[pane["id"]] = f"✳ {record['name']}"
    return {w: most_urgent(s) for w, s in states.items()}, titles


# ---- imperative shell ------------------------------------------------------

def tmux(*args: str) -> str:
    return subprocess.run(["tmux", *args], capture_output=True, text=True, check=True).stdout


def read_panes() -> list[dict]:
    out = tmux("list-panes", "-a", "-F", "#{pane_id}\t#{window_id}\t#{pane_pid}\t#{pane_title}")
    rows = (line.split("\t", 3) for line in out.splitlines())
    return [{"id": r[0], "window": r[1], "pid": int(r[2]), "title": r[3] if len(r) > 3 else ""}
            for r in rows if len(r) >= 3 and r[2].isdigit()]


def read_procs() -> dict[int, tuple[int, str]]:
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,args="], capture_output=True, text=True).stdout
    return parse_ps(out)


def read_records() -> list[dict]:
    def load(path: Path):
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            return None
        return record if isinstance(record, dict) else None
    return list(filter(None, map(load, SESSIONS_DIR.glob("*.json"))))


def apply(emoji: dict[str, str], titles: dict[str, str], shown: dict[str, str]) -> None:
    """Send only what changed; `shown` remembers what each window has."""
    for window, mark in emoji.items():
        if shown.get(window) != mark:
            tmux("set", "-w", "-t", window, "@claude_state", mark)
            shown[window] = mark
    for pane, title in titles.items():
        tmux("select-pane", "-t", pane, "-T", title)


def single_instance() -> object:
    """Hold a lock per tmux server; exit if another copy already runs."""
    server = os.environ.get("TMUX", "default").split(",")[0].replace("/", "_")
    lock = open(Path(os.environ.get("TMPDIR", "/tmp")) / f"claude_status{server}.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit(0)
    return lock


def main() -> None:
    _lock = single_instance()
    shown: dict[str, str] = {}
    while True:
        try:
            panes = read_panes()
        except (subprocess.CalledProcessError, FileNotFoundError):
            return  # tmux server gone
        try:
            apply(*plan(panes, read_procs(), read_records()), shown)
        except subprocess.CalledProcessError:
            pass  # a window or pane closed mid-update; next tick catches up
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
