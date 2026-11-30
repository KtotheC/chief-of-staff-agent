"""Extract readable session digests from Claude Code transcripts for /dream.

    python bin/dream_extract.py                        # last 7 days, all active projects
    python bin/dream_extract.py --days 3 --project storefront # one project
    python bin/dream_extract.py --session path/to.jsonl  # one file, for debugging

Reads `<claude_projects>/<memory folder>/*.jsonl` read-only, streaming line by line
(transcripts reach 500 MB), and writes to `--out` (default dream/work/<today>, gitignored):

    <out>/<project>/<date>_<session id>.md   one digest per session
    <out>/<project>/_memory_index.md         MEMORY.md plus each memory file's description

Kept: Casey's typed turns (not tool results, system reminders, or sidechains), assistant
text blocks (each capped at 1,500 chars), every mcp__ccd_turn__wrap_up recap/ask, one line
per hook-context injection, and the custom title. Everything else is dropped.
A digest aims at 40,000 chars: all Casey turns and recaps stay, Claude turns are trimmed
from the middle; if Casey turns and recaps alone are most of the budget, long ones are
shortened (down to 1,000 chars). With hundreds of Casey turns a digest can still run over.
"""

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (REPO, active_projects, expand, load_config,  # noqa: E402
                    memory_folders, this_machine)

FILE_CAP = 40_000
CLAUDE_TURN_CAP = 1_500
CASEY_TURN_CAP = 4_000       # a pasted log is not worth more than this
RECAP_CAP = 3_000
SKIP_PREFIXES = ("<system-reminder>", "<task-notification>", "<local-command-stdout>",
                 "<local-command-caveat>")
# Cheap pre-filter: only parse lines that mention a type we might keep.
WANTED_TYPE = re.compile(r'"type"\s*:\s*"(?:user|assistant|system|custom-title)"')


def clip(text, cap):
    text = text.strip()
    if len(text) <= cap:
        return text
    return text[:cap].rstrip() + f" [... {len(text) - cap} chars cut]"


PASTED = re.compile(r"(<pasted_content[^>]*>)(.*?)(</pasted_content>)", re.S)
PASTED_CAP = 600
COMPACTION = "This session is being continued from a previous conversation"
INTERRUPTED = re.compile(r"\[Request interrupted by user[^\]]*\]\s*")


def tidy_user(text):
    """Shrink pasted blobs, drop the harness's compaction summary and interrupt markers."""
    text = text.strip()
    if text.startswith(COMPACTION):
        return ""
    text = INTERRUPTED.sub("", text).strip()
    return PASTED.sub(lambda m: m.group(1) + clip(m.group(2), PASTED_CAP) + m.group(3), text)


def user_text(entry):
    """Casey's typed text from a user entry, or '' if it is a tool result / reminder."""
    if entry.get("isSidechain") or entry.get("isMeta"):
        return ""
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        parts = [content]
    elif isinstance(content, list):
        parts = []
        for block in content:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text" and isinstance(block.get("text"), str):
                parts.append(block["text"])
            elif kind == "image":
                parts.append("[image]")
    else:
        return ""
    parts = [p.strip() for p in parts if p.strip() and not p.lstrip().startswith(SKIP_PREFIXES)]
    # An entry that is only an image (no words) is not worth a turn.
    if all(p == "[image]" for p in parts):
        return ""
    return tidy_user("\n".join(parts))


def read_session(path):
    """Stream one transcript. Returns dict(turns, title, first, last, cwd, session)."""
    turns = []   # (kind, text) with kind in casey|claude|recap|hook
    title = None
    first = last = cwd = session = None
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not WANTED_TYPE.search(line):
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            kind = entry.get("type")
            if kind == "custom-title":
                if isinstance(entry.get("customTitle"), str) and entry["customTitle"].strip():
                    title = entry["customTitle"].strip()
                continue
            if kind == "system":
                ctx = entry.get("hookAdditionalContext")
                if ctx:
                    n = len(ctx) if isinstance(ctx, str) else len(json.dumps(ctx))
                    turns.append(("hook", f"[hook context injected: {n} chars]"))
                continue
            if kind not in ("user", "assistant"):
                continue
            if entry.get("isSidechain"):
                continue
            ts = entry.get("timestamp")
            if isinstance(ts, str):
                first = first or ts
                last = ts
            cwd = cwd or entry.get("cwd")
            session = session or entry.get("sessionId")
            if kind == "user":
                text = user_text(entry)
                if text:
                    turns.append(("casey", clip(text, CASEY_TURN_CAP)))
                continue
            content = (entry.get("message") or {}).get("content")
            if isinstance(content, str):
                content = [{"type": "text", "text": content}]
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and isinstance(block.get("text"), str):
                    if block["text"].strip():
                        turns.append(("claude", clip(block["text"], CLAUDE_TURN_CAP)))
                elif (block.get("type") == "tool_use"
                      and block.get("name") == "mcp__ccd_turn__wrap_up"):
                    inp = block.get("input") or {}
                    recap = inp.get("recap") if isinstance(inp, dict) else None
                    ask = inp.get("ask") if isinstance(inp, dict) else None
                    text = ""
                    if isinstance(recap, str) and recap.strip():
                        text = clip(recap, RECAP_CAP)
                    if isinstance(ask, str) and ask.strip():
                        text += ("\n" if text else "") + "Ask: " + clip(ask, 500)
                    if text:
                        turns.append(("recap", text))
    return {"turns": turns, "title": title, "first": first, "last": last,
            "cwd": cwd, "session": session}


LABELS = {"casey": "**Casey:** ", "claude": "**Claude:** ", "recap": "**Recap:** ",
          "hook": "", "note": ""}
SEP = 2  # length of the blank line between turns


def render_turns(turns):
    return "\n\n".join(LABELS[k] + t for k, t in turns)


def turn_len(turn):
    return len(LABELS[turn[0]]) + len(turn[1]) + SEP


def trim_claude_middle(turns, budget):
    """Keep every non-Claude turn, then Claude turns from both ends inward; drop the middle."""
    marker_room = 80
    fixed = sum(turn_len(t) for t in turns if t[0] != "claude") + marker_room
    claude = [i for i, t in enumerate(turns) if t[0] == "claude"]
    left, right = 0, len(claude) - 1
    kept, room, front = set(), budget - fixed, True
    while left <= right:
        i = claude[left] if front else claude[right]
        cost = turn_len(turns[i])
        if cost > room:
            break
        room -= cost
        kept.add(i)
        if front:
            left += 1
        else:
            right -= 1
        front = not front
    out, dropped, marked = [], 0, False
    for i, t in enumerate(turns):
        if t[0] == "claude" and i not in kept:
            dropped += 1
            if not marked:
                out.append(("note", ""))
                marked = True
            continue
        out.append(t)
    return [("note", f"[... {dropped} Claude turns trimmed from the middle ...]")
            if t == ("note", "") else t for t in out]


def fit_to_cap(turns, budget):
    """Fit the body into budget. Order of sacrifice: Claude turns from the middle first;
    if Casey turns and recaps alone use more than 80% of the budget, shorten the long ones
    (2000, then 1000 chars) until they do. Every Casey turn and recap always stays; if
    that is still too much (hundreds of turns) the digest runs over the cap rather than
    losing Casey's words."""
    if len(render_turns(turns)) <= budget:
        return turns
    shrunk = False
    for cap in (None, 2_000, 1_000):
        cur = turns if cap is None else [
            (k, clip(t, cap) if k in ("casey", "recap") else t) for k, t in turns]
        fixed = sum(turn_len(t) for t in cur if t[0] != "claude")
        shrunk = cap is not None
        if fixed <= budget * 0.8:
            break
    if shrunk:
        cur = [("note", "[... long Casey/recap turns shortened to fit ...]")] + cur
    if sum(turn_len(t) for t in cur if t[0] != "claude") + 80 <= budget:
        return trim_claude_middle(cur, budget)
    return [t for t in cur if t[0] != "claude"] + [
        ("note", "[... all Claude turns removed; Casey turns alone exceed the cap ...]")]


def format_session(project_id, path, data):
    header = [
        f"# Session {data['session'] or path.stem}",
        "",
        f"- project: {project_id}",
        f"- session id: {data['session'] or path.stem}",
        f"- title: {data['title'] or '(none)'}",
        f"- first: {data['first'] or '?'}",
        f"- last: {data['last'] or '?'}",
        f"- cwd: {data['cwd'] or '?'}",
        f"- transcript: {path.name}",
        "",
        "---",
        "",
    ]
    head = "\n".join(header)
    body = render_turns(fit_to_cap(data["turns"], max(FILE_CAP - len(head) - 1, 1_000)))
    return head + body + "\n"


def session_date(data, path):
    ts = data["first"] or ""
    if re.match(r"\d{4}-\d{2}-\d{2}", ts):
        return ts[:10]
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")


def parse_frontmatter(text):
    """Return {key: value} for simple `key: value` frontmatter, else {}."""
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    meta = {}
    for ln in text[3:end].splitlines():
        if ":" in ln and not ln.startswith((" ", "\t")):
            k, v = ln.split(":", 1)
            meta[k.strip()] = v.strip().strip("'\"")
    return meta


def memory_index(project, folders, claude_projects):
    lines = [f"# Memory index: {project['id']}", ""]
    found = False
    for folder in folders:
        mem = claude_projects / folder / "memory"
        lines += [f"## {folder}", f"- path: {mem}", ""]
        if not mem.is_dir():
            lines += ["(no memory folder)", ""]
            continue
        found = True
        index = mem / "MEMORY.md"
        if index.is_file():
            text = index.read_text(encoding="utf-8", errors="replace")
            lines += ["### MEMORY.md", "", clip(text, 20_000), ""]
        lines += ["### Files", ""]
        for f in sorted(mem.rglob("*.md")):
            if f.name == "MEMORY.md":
                continue
            meta = parse_frontmatter(f.read_text(encoding="utf-8", errors="replace")[:4000])
            rel = f.relative_to(mem).as_posix()
            desc = meta.get("description", "")
            kind = meta.get("type", "")
            lines.append(f"- {rel}" + (f" [{kind}]" if kind else "")
                         + (f": {desc}" if desc else ""))
        lines.append("")
    return "\n".join(lines), found


def recent_transcripts(folder, cutoff):
    if not folder.is_dir():
        return []
    out = []
    for p in folder.glob("*.jsonl"):
        try:
            if p.stat().st_mtime >= cutoff:
                out.append(p)
        except OSError:
            continue
    return sorted(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--days", type=float, default=7)
    ap.add_argument("--project", action="append", default=[])
    ap.add_argument("--out", help="output folder (default dream/work/<today> in the repo)")
    ap.add_argument("--claude-projects", help="transcripts root (default: this machine's)")
    ap.add_argument("--session", help="extract this one transcript file and exit")
    args = ap.parse_args(argv)

    out_root = Path(args.out) if args.out else REPO / "dream" / "work" / datetime.now().strftime("%Y-%m-%d")

    if args.session:
        path = Path(args.session)
        data = read_session(path)
        dest = out_root / "_session"
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / f"{session_date(data, path)}_{path.stem}.md"
        target.write_text(format_session("(adhoc)", path, data), encoding="utf-8")
        print(f"{target}  ({target.stat().st_size / 1024:.1f} KB from {path.stat().st_size / 1e6:.2f} MB)")
        return 0

    cfg = load_config()
    machine_name, machine = this_machine(cfg)
    claude_projects = Path(args.claude_projects) if args.claude_projects \
        else expand(machine["claude_projects"])
    projects = active_projects(cfg, machine_name)
    if args.project:
        known = {p["id"] for p in projects}
        missing = [i for i in args.project if i not in known]
        if missing:
            raise SystemExit(f"unknown or inactive project id(s): {', '.join(missing)} "
                             f"(known: {', '.join(sorted(known))})")
        projects = [p for p in projects if p["id"] in args.project]

    cutoff = time.time() - args.days * 86400
    rows = []
    for project in projects:
        folders = memory_folders(project, machine_name)
        pdir = out_root / project["id"]
        pdir.mkdir(parents=True, exist_ok=True)
        index_text, _ = memory_index(project, folders, claude_projects)
        (pdir / "_memory_index.md").write_text(index_text, encoding="utf-8")
        sessions = empty = raw = extracted = 0
        for folder in folders:
            for path in recent_transcripts(claude_projects / folder, cutoff):
                raw += path.stat().st_size
                data = read_session(path)
                if not data["turns"]:
                    empty += 1
                    continue
                text = format_session(project["id"], path, data)
                target = pdir / f"{session_date(data, path)}_{path.stem}.md"
                target.write_text(text, encoding="utf-8")
                sessions += 1
                extracted += len(text.encode("utf-8"))
        rows.append((project["id"], sessions, empty, raw / 1e6, extracted / 1024))

    print(f"out: {out_root}   window: last {args.days:g} days")
    print(f"{'project':<14}{'sessions':>9}{'empty':>7}{'raw MB':>10}{'extracted KB':>14}")
    for pid, n, e, mb, kb in rows:
        print(f"{pid:<14}{n:>9}{e:>7}{mb:>10.1f}{kb:>14.1f}")
    print(f"{'total':<14}{sum(r[1] for r in rows):>9}{sum(r[2] for r in rows):>7}"
          f"{sum(r[3] for r in rows):>10.1f}{sum(r[4] for r in rows):>14.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
