"""SessionStart hook: give a tracked project's session its chief-of-staff note.

Wired in ~/.claude/settings.json. Reads the hook JSON on stdin, matches the
session's cwd to an active project on this machine (config/projects.json) and
prints a slim slice of that project's portfolio note plus core/rules.md as
additionalContext: What it is, unexpired Alerts, Links to other projects and
Rules other agents should know. The full note path is in the header so a
session can read the rest. Sessions in any other folder get nothing.

Budget is 3,500 characters. Over budget, the note's Rules go first, then its
Links; the header and Alerts are never trimmed. Each run appends a line to
logs/hook.log. It must never break a session, so every failure exits 0
silently. Set COS_HOOK_OFF=1 to disable. Standard library only.
"""

import datetime
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import REPO, active_projects, expand, load_config, norm, this_machine  # noqa: E402

LIMIT = 3500
ALERT_RE = re.compile(r"^\s*[-*]\s*(\d{4}-\d{2}-\d{2})\s*(?:→|->)\s*(\d{4}-\d{2}-\d{2})")


def read_stdin():
    try:
        raw = sys.stdin.buffer.read().decode("utf-8-sig", errors="replace")
        data = json.loads(raw) if raw.strip() else {}
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def match_project(cfg, machine_name, root, cwd):
    """Most specific active project on this machine whose session_cwds contain cwd."""
    cwd = norm(cwd)
    best, best_len = None, -1
    for p in active_projects(cfg, machine_name):
        for rel in p.get("session_cwds", []):
            base = norm(expand(root) / rel)
            if (cwd == base or cwd.startswith(base + "/")) and len(base) > best_len:
                best, best_len = p, len(base)
    return best


def sections(text):
    """Split note text into {lowercased heading: [body lines]}; '' holds the preamble."""
    out, name = {"": []}, ""
    for line in text.splitlines():
        if line.startswith("## "):
            name = line[3:].strip().lower()
            out[name] = []
        else:
            out[name].append(line)
    return out


def find_section(secs, prefix):
    for name, lines in secs.items():
        if name.startswith(prefix):
            return lines
    return []


def what_it_is(preamble):
    out, on = [], False
    for line in preamble:
        if line.startswith("**What it is:**"):
            on = True
        elif on and (not line.strip() or line.startswith(("**", "#"))):
            break
        if on:
            out.append(line)
    return "\n".join(out)


def live_alerts(lines, today):
    """Alert lines whose end date is today or later; undated lines are kept."""
    out, skipping = [], False
    for line in lines:
        if not line.strip():
            continue
        m = ALERT_RE.match(line)
        if m:
            skipping = m.group(2) < today
            if skipping:
                continue
        elif skipping and line[:1].isspace():
            continue  # continuation of an expired alert
        else:
            skipping = False
        out.append(line.rstrip())
    return out


def block(heading, lines):
    body = [ln.rstrip() for ln in lines if ln.strip()]
    return [f"## {heading}", *body] if body else []


def build_context(project, note_path, note_text, rules_text, today):
    secs = sections(note_text)
    header = (f"Chief-of-staff note for {project['name']} (full note: {note_path.as_posix()}). "
              f"This project's own memory and CLAUDE.md take precedence where they differ.")
    intro = what_it_is(secs[""])
    alerts = block("Alerts", live_alerts(find_section(secs, "alerts"), today))
    links = [ln for ln in find_section(secs, "links to other projects") if ln.strip()]
    rules = [ln for ln in find_section(secs, "rules other agents should know") if ln.strip()]
    core = [ln for ln in rules_text.strip().splitlines()]
    marker = f"[trimmed; full note at {note_path.as_posix()}]"

    def render(links_, rules_, core_):
        parts = [header]
        if intro:
            parts.append(intro)
        if alerts:
            parts.append("\n".join(alerts))
        if links_:
            parts.append("\n".join(["## Links to other projects", *links_]))
        if rules_:
            parts.append("\n".join(["## Rules other agents should know", *rules_]))
        if core_:
            parts.append("\n".join(core_))
        return "\n\n".join(parts)

    ctx = render(links, rules, core)
    if len(ctx) <= LIMIT:
        return ctx
    room = LIMIT - len(marker) - 2  # leave space for blank line + marker
    # Trim order: note Rules, then Links, then (last resort) core rules.
    # Drop whole lines from the end of a section; header and Alerts are never touched.
    for part in (rules, links, core):
        while part and len(render(links, rules, core)) > room:
            part.pop()
    return render(links, rules, core) + "\n\n" + marker


def log_line(source, cwd, project_id, chars):
    try:
        logs = REPO / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        fields = [datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                  source, cwd, project_id or "-", str(chars)]
        clean = [re.sub(r"[\t\r\n]+", " ", f) for f in fields]
        with open(logs / "hook.log", "a", encoding="utf-8") as fh:
            fh.write("\t".join(clean) + "\n")
    except Exception:
        pass


def main():
    if os.environ.get("COS_HOOK_OFF"):
        return
    data = read_stdin()
    cwd = str(data.get("cwd") or os.getcwd())
    source = str(data.get("source") or "-")
    cfg = load_config()
    name, machine = this_machine(cfg)
    project = match_project(cfg, name, machine["projects_root"], cwd)
    chars, ctx = 0, None
    if project:
        note_path = REPO / "portfolio" / f"{project['id']}.md"
        if note_path.is_file():
            note = note_path.read_text(encoding="utf-8")
            rules_path = REPO / "core" / "rules.md"
            rules = rules_path.read_text(encoding="utf-8") if rules_path.is_file() else ""
            ctx = build_context(project, note_path, note, rules, datetime.date.today().isoformat())
            chars = len(ctx)
    log_line(source, cwd, project["id"] if project else None, chars)
    if ctx:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                 "additionalContext": ctx}}))


if __name__ == "__main__":
    try:
        main()
    except BaseException:  # never break a session (this_machine raises SystemExit)
        pass
    sys.exit(0)
