"""Tests for the /dream pieces: bin/dream_extract.py, bin/dream_backup.py, the skill text.

Everything runs against temp folders and a temp config (COS_REPO / COS_CONFIG), as
subprocesses because bin/common.py reads those variables at import time. Nothing here
touches ~/.claude/projects.
"""

import json
import os
import subprocess
import sys
import time
import tracemalloc
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"
SKILL = ROOT / ".claude" / "skills" / "dream" / "SKILL.md"
TODAY = datetime.now().strftime("%Y-%m-%d")

FOLDER_A = "C--proj-alpha"
FOLDER_B = "C--proj-beta"


# --------------------------------------------------------------------------- fixtures


@pytest.fixture
def env(tmp_path):
    """Temp repo, temp ~/.claude/projects, temp config with two active projects and one inactive."""
    repo = tmp_path / "repo"
    repo.mkdir()
    claude = tmp_path / "claude_projects"
    claude.mkdir()
    projects_root = tmp_path / "projects"
    projects_root.mkdir()
    cfg = {
        "machines": {"home-pc": {"projects_root": str(projects_root),
                                 "claude_projects": str(claude)}},
        "projects": [
            {"id": "alpha", "name": "Alpha", "repos": ["alpha"], "memory": [FOLDER_A],
             "session_cwds": ["alpha"]},
            {"id": "beta", "name": "Beta", "repos": ["beta"], "memory": [FOLDER_B],
             "session_cwds": ["beta"]},
            {"id": "gone", "name": "Gone", "repos": ["gone"], "memory": ["C--proj-gone"],
             "session_cwds": ["gone"], "active": False},
        ],
    }
    cfg_path = tmp_path / "projects.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    e = os.environ.copy()
    e.update({"COS_REPO": str(repo), "COS_CONFIG": str(cfg_path), "PYTHONIOENCODING": "utf-8"})
    e.pop("COS_HOOK_OFF", None)
    return {"repo": repo, "claude": claude, "cfg": cfg_path, "env": e, "tmp": tmp_path}


def run(env, script, *args):
    return subprocess.run([sys.executable, str(BIN / script), *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env=env["env"], timeout=300)


def extract(env, *args):
    n = env.setdefault("runs", 0)
    env["runs"] = n + 1
    out = env["tmp"] / f"out{n}"   # fresh output folder per call
    r = run(env, "dream_extract.py", "--claude-projects", env["claude"], "--out", out, *args)
    assert r.returncode == 0, r.stderr
    return out, r


def write_jsonl(path, entries, extra_lines=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for e in entries:
            fh.write((e if isinstance(e, str) else json.dumps(e)) + "\n")
        for line in extra_lines:
            fh.write(line + "\n")
    return path


def age(path, days):
    t = time.time() - days * 86400
    os.utime(path, (t, t))


def U(content, ts="2026-11-03T10:00:00.000Z", **kw):
    return {"type": "user", "timestamp": ts, "sessionId": "sess-1", "cwd": "C:/proj/alpha",
            "isSidechain": False, "message": {"role": "user", "content": content}, **kw}


def A(blocks, ts="2026-11-03T10:00:05.000Z", **kw):
    if isinstance(blocks, str):
        blocks = [{"type": "text", "text": blocks}]
    return {"type": "assistant", "timestamp": ts, "sessionId": "sess-1", "cwd": "C:/proj/alpha",
            "isSidechain": False, "message": {"role": "assistant", "content": blocks}, **kw}


def wrap_up(recap, ask=None, ts="2026-11-03T10:10:00.000Z"):
    inp = {"recap": recap}
    if ask:
        inp["ask"] = ask
    return A([{"type": "tool_use", "id": "t1", "name": "mcp__ccd_turn__wrap_up", "input": inp}],
             ts=ts)


def session_files(out, project):
    return sorted(p for p in (out / project).glob("*.md") if not p.name.startswith("_"))


# --------------------------------------------------------------------------- extract: kept/skipped


NOISE_TYPES = ["queue-operation", "attachment", "api-request", "api-request-blob",
               "bridge-session", "last-prompt", "agent-name", "mode", "file-history-snapshot",
               "file-history-backup", "cost-state", "progress", "summary"]


def kitchen_sink():
    entries = [
        {"type": "custom-title", "customTitle": "Fix the lineup bug", "sessionId": "sess-1"},
        U("KEEP user string turn"),
        U([{"type": "text", "text": "KEEP user text block one"},
           {"type": "text", "text": "KEEP user text block two"}]),
        # tool results come back as user entries: skip them
        U([{"type": "tool_result", "tool_use_id": "t1", "content": "SKIP tool result output"}]),
        U([{"type": "tool_result", "tool_use_id": "t2", "content": "SKIP second result"},
           {"type": "text", "text": "KEEP text next to a tool result"}]),
        U("<system-reminder>SKIP reminder string</system-reminder>"),
        U([{"type": "text", "text": "<system-reminder>SKIP reminder block</system-reminder>"}]),
        U("<task-notification>SKIP task note</task-notification>"),
        U("SKIP sidechain user turn", isSidechain=True),
        U("SKIP meta caveat", isMeta=True),
        U([{"type": "image", "source": {"type": "base64", "data": "SKIPIMAGEDATA"}}]),
        A([{"type": "thinking", "thinking": "SKIP private thinking"},
           {"type": "text", "text": "KEEP assistant text"}]),
        A([{"type": "tool_use", "id": "t3", "name": "Bash",
            "input": {"command": "SKIP shell command"}}]),
        A("SKIP sidechain assistant", isSidechain=True),
        A("x" * 2400),  # over the 1,500 cap
        wrap_up("KEEP recap text", ask="KEEP ask text"),
        {"type": "system", "subtype": "hook", "hookAdditionalContext": "h" * 1234,
         "timestamp": "2026-11-03T10:00:01.000Z"},
        {"type": "system", "subtype": "other", "content": "SKIP plain system entry"},
        U("KEEP last casey turn", ts="2026-11-03T11:00:00.000Z"),
    ]
    for t in NOISE_TYPES:
        entries.append({"type": t, "content": f"SKIP noise {t}", "text": f"SKIP noise {t}",
                        "message": {"content": [{"type": "text", "text": f"SKIP noise {t}"}]}})
    return entries


def test_every_kept_and_skipped_entry_type(env):
    sess = env["claude"] / FOLDER_A / "sess-1.jsonl"
    write_jsonl(sess, kitchen_sink())
    out, _ = extract(env)
    files = session_files(out, "alpha")
    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")

    for kept in ["KEEP user string turn", "KEEP user text block one", "KEEP user text block two",
                 "KEEP text next to a tool result", "KEEP assistant text", "KEEP recap text",
                 "KEEP ask text", "KEEP last casey turn"]:
        assert kept in text, kept
    assert "SKIP" not in text
    assert "thinking" not in text.lower().replace("(none)", "")
    assert "[hook context injected: 1234 chars]" in text

    # header
    assert "project: alpha" in text
    assert "session id: sess-1" in text
    assert "title: Fix the lineup bug" in text
    assert "first: 2026-11-03T10:00:00.000Z" in text
    assert "last: 2026-11-03T11:00:00.000Z" in text
    assert "cwd: C:/proj/alpha" in text

    # labels and order
    assert text.index("**Casey:** KEEP user string turn") < text.index("**Claude:** KEEP assistant text")
    assert "**Recap:** KEEP recap text" in text
    assert text.index("KEEP recap text") < text.index("KEEP last casey turn")
    # the 2,400-char assistant message is capped near 1,500
    longest_x = max(len(line) for line in text.splitlines() if line.startswith("**Claude:** xxx"))
    assert longest_x < 1_700
    # filename carries the date of the first entry
    assert files[0].name.startswith("2026-11-03_")


def test_malformed_lines_are_skipped(env):
    sess = env["claude"] / FOLDER_A / "bad.jsonl"
    write_jsonl(sess, [U("KEEP before the damage")], extra_lines=[
        "{not json at all",
        "",
        "   ",
        '{"type": "user", "message": {"content": "truncated line',   # cut off mid-string
        "[1, 2, 3]",
        "null",
        '{"type": "user", "message": null}',
        '{"type": "user", "message": {"content": 42}}',
        '{"type": "assistant", "message": {"content": "KEEP string assistant content"}}',
        json.dumps(U("KEEP after the damage", ts="2026-11-03T12:00:00.000Z")),
    ])
    with open(sess, "ab") as fh:  # invalid UTF-8 in the middle of a file
        fh.write(b'\xff\xfe{"type":"user","message":{"content":"garbled"}}\n')
        fh.write((json.dumps(U("KEEP after the bytes")) + "\n").encode())
    out, _ = extract(env)
    text = session_files(out, "alpha")[0].read_text(encoding="utf-8")
    assert "KEEP before the damage" in text
    assert "KEEP after the damage" in text
    assert "KEEP string assistant content" in text
    assert "KEEP after the bytes" in text
    assert "truncated line" not in text


def test_session_with_nothing_kept_writes_no_file_but_is_counted(env):
    write_jsonl(env["claude"] / FOLDER_A / "empty.jsonl", [
        U([{"type": "tool_result", "tool_use_id": "t", "content": "x"}]),
        {"type": "queue-operation", "content": "y"},
    ])
    out, r = extract(env)
    assert session_files(out, "alpha") == []
    row = next(ln for ln in r.stdout.splitlines() if ln.startswith("alpha"))
    assert row.split()[1] == "0" and row.split()[2] == "1"   # sessions, empty


# --------------------------------------------------------------------------- extract: cap


def test_cap_keeps_every_casey_turn_and_recap(env):
    entries = []
    for i in range(300):  # 300 x 1,500 chars of Claude text, far over the cap
        entries.append(A(f"CLAUDE-{i:03d} " + "c" * 1480, ts=f"2026-11-03T10:{i // 60:02d}:{i % 60:02d}.000Z"))
        if i % 10 == 0:
            entries.append(U(f"CASEY-{i:03d} " + "q" * 300, ts=f"2026-11-03T10:{i // 60:02d}:{i % 60:02d}.500Z"))
        if i % 60 == 0:
            entries.append(wrap_up(f"RECAP-{i:03d} done", ask=f"ASK-{i:03d}?"))
    write_jsonl(env["claude"] / FOLDER_A / "big-session.jsonl", entries)
    out, _ = extract(env)
    text = session_files(out, "alpha")[0].read_text(encoding="utf-8")

    assert len(text) <= 40_000
    for i in range(0, 300, 10):
        assert f"CASEY-{i:03d}" in text
    for i in range(0, 300, 60):
        assert f"RECAP-{i:03d} done" in text and f"ASK-{i:03d}?" in text
    assert "Claude turns trimmed from the middle" in text
    # Trimmed from the middle: the first and last Claude turns survive, a middle one does not.
    assert "CLAUDE-000" in text and "CLAUDE-299" in text
    assert "CLAUDE-150" not in text
    # order is preserved
    assert text.index("CASEY-000") < text.index("CASEY-100") < text.index("CASEY-290")


def test_long_casey_turns_are_shortened_before_any_are_dropped(env):
    entries = []
    for i in range(30):   # 30 x 1,500 chars of Casey = 45k, over the cap on their own
        entries.append(U(f"CASEY-{i:02d} " + "w" * 1_490, ts=f"2026-11-03T10:00:{i:02d}.000Z"))
        entries.append(A(f"CLAUDE-{i:02d} reply"))
    write_jsonl(env["claude"] / FOLDER_A / "talky.jsonl", entries)
    out, _ = extract(env)
    text = session_files(out, "alpha")[0].read_text(encoding="utf-8")
    for i in range(30):
        assert f"CASEY-{i:02d}" in text
    assert len(text) <= 40_000
    assert "shortened" in text


def test_pasted_blobs_compaction_summaries_and_interrupts(env):
    pasted = '<pasted_content id="a1">' + "log line\n" * 2_000 + "</pasted_content>"
    write_jsonl(env["claude"] / FOLDER_A / "p.jsonl", [
        U("KEEP see this " + pasted),
        U("This session is being continued from a previous conversation. SKIP summary " + "s" * 5_000),
        U("[Request interrupted by user]"),
        U("KEEP after the interrupt"),
    ])
    out, _ = extract(env)
    text = session_files(out, "alpha")[0].read_text(encoding="utf-8")
    assert "KEEP see this" in text and "KEEP after the interrupt" in text
    assert "SKIP" not in text and "interrupted" not in text
    assert text.count("log line") < 200          # pasted blob was clipped, not kept whole


def test_small_session_is_not_trimmed(env):
    write_jsonl(env["claude"] / FOLDER_A / "small.jsonl", [U("hello"), A("hi there")])
    out, _ = extract(env)
    assert "trimmed" not in session_files(out, "alpha")[0].read_text(encoding="utf-8")


# --------------------------------------------------------------------------- extract: big file


def make_big_transcript(path, target_mb=50):
    """~50 MB of mostly tool noise (the shape of real transcripts) with a few real turns."""
    blob = "z" * 250_000
    noisy = json.dumps(U([{"type": "tool_result", "tool_use_id": "t", "content": blob}]))
    noise2 = json.dumps({"type": "api-request-blob", "blob": "b" * 200_000})
    huge = json.dumps(U([{"type": "tool_result", "tool_use_id": "t", "content": "h" * 2_000_000}]))
    written = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        n = 0
        while written < target_mb * 1_000_000:
            for line in (json.dumps(U(f"BIGKEEP-{n}", ts=f"2026-11-03T10:00:{n % 60:02d}.000Z")),
                         noisy, noise2, json.dumps(A(f"BIGCLAUDE-{n}"))):
                fh.write(line + "\n")
                written += len(line) + 1
            if n == 20:
                fh.write(huge + "\n")
                written += len(huge) + 1
            n += 1
    return n


def test_large_file_is_streamed_not_loaded(env):
    sess = env["claude"] / FOLDER_A / "huge.jsonl"
    n = make_big_transcript(sess)
    assert sess.stat().st_size >= 50_000_000

    # Memory: parse it in-process and watch the allocation peak. Reading the whole file
    # (or a list of its lines) would peak at 50 MB or more.
    sys.path.insert(0, str(BIN))
    try:
        import dream_extract
    finally:
        sys.path.remove(str(BIN))
    tracemalloc.start()
    try:
        data = dream_extract.read_session(sess)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 25_000_000, f"peak {peak / 1e6:.1f} MB suggests the file was loaded whole"
    assert sum(1 for k, _ in data["turns"] if k == "casey") == n

    # End to end: completes, and the digest is tiny next to the 50 MB input.
    started = time.time()
    out, r = extract(env)
    assert time.time() - started < 120
    f = session_files(out, "alpha")[0]
    assert f.stat().st_size <= 40_000 + 100
    assert "BIGKEEP-0" in f.read_text(encoding="utf-8")
    row = next(ln for ln in r.stdout.splitlines() if ln.startswith("alpha")).split()
    assert float(row[3]) >= 50.0          # raw MB
    assert float(row[4]) < 100.0          # extracted KB


# --------------------------------------------------------------------------- extract: window, projects


def test_days_filters_by_mtime(env):
    d = env["claude"] / FOLDER_A
    for name, days in [("fresh", 0.5), ("midweek", 5), ("old", 20)]:
        age(write_jsonl(d / f"{name}.jsonl", [U(f"KEEP {name}", ts="2026-11-01T10:00:00.000Z",
                                                  sessionId=name)]), days)

    out, r = extract(env, "--days", "7")
    names = " ".join(p.name for p in session_files(out, "alpha"))
    assert "fresh" in names and "midweek" in names and "old" not in names
    assert next(ln for ln in r.stdout.splitlines() if ln.startswith("alpha")).split()[1] == "2"

    out2, _ = extract(env, "--days", "1")
    names = " ".join(p.name for p in session_files(out2, "alpha"))
    assert "fresh" in names and "midweek" not in names

    out3, _ = extract(env, "--days", "30")
    assert len(session_files(out3, "alpha")) == 3


def test_default_window_is_seven_days(env):
    d = env["claude"] / FOLDER_A
    age(write_jsonl(d / "in.jsonl", [U("KEEP in")]), 6)
    age(write_jsonl(d / "out.jsonl", [U("KEEP out")]), 8)
    out, _ = extract(env)
    assert [p.name.split("_", 1)[1] for p in session_files(out, "alpha")] == ["in.md"]


def test_project_filter_and_inactive_projects(env):
    write_jsonl(env["claude"] / FOLDER_A / "a.jsonl", [U("KEEP alpha")])
    write_jsonl(env["claude"] / FOLDER_B / "b.jsonl", [U("KEEP beta")])
    write_jsonl(env["claude"] / "C--proj-gone" / "g.jsonl", [U("KEEP gone")])

    out, r = extract(env)
    assert session_files(out, "alpha") and session_files(out, "beta")
    assert not (out / "gone").exists()
    assert "gone" not in r.stdout

    out2, r2 = extract(env, "--project", "beta")
    assert session_files(out2, "beta") and not (out2 / "alpha").exists()

    out3, _ = extract(env, "--project", "alpha", "--project", "beta")
    assert session_files(out3, "alpha") and session_files(out3, "beta")


def test_unknown_project_is_an_error(env):
    r = run(env, "dream_extract.py", "--claude-projects", env["claude"],
            "--out", env["tmp"] / "o", "--project", "nope")
    assert r.returncode != 0
    assert "nope" in r.stderr + r.stdout


def test_only_direct_children_are_read(env):
    d = env["claude"] / FOLDER_A
    write_jsonl(d / "top.jsonl", [U("KEEP top level")])
    write_jsonl(d / "top" / "subagents" / "agent-1.jsonl", [U("SKIP nested subagent")])
    write_jsonl(d / "memory" / "stray.jsonl", [U("SKIP in memory folder")])
    out, _ = extract(env)
    body = "".join(p.read_text(encoding="utf-8") for p in session_files(out, "alpha"))
    assert "KEEP top level" in body and "SKIP" not in body


def test_two_projects_may_share_a_memory_folder(env):
    cfg = json.loads(env["cfg"].read_text())
    cfg["projects"][1]["memory"] = [FOLDER_A]
    env["cfg"].write_text(json.dumps(cfg))
    write_jsonl(env["claude"] / FOLDER_A / "s.jsonl", [U("KEEP shared")])
    out, _ = extract(env)
    assert session_files(out, "alpha") and session_files(out, "beta")


def test_summary_table(env):
    write_jsonl(env["claude"] / FOLDER_A / "a1.jsonl", [U("KEEP one")])
    write_jsonl(env["claude"] / FOLDER_A / "a2.jsonl", [U("KEEP two")])
    _, r = extract(env)
    lines = r.stdout.splitlines()
    header = next(ln for ln in lines if ln.startswith("project"))
    assert "sessions" in header and "raw MB" in header and "extracted KB" in header
    alpha = next(ln for ln in lines if ln.startswith("alpha")).split()
    beta = next(ln for ln in lines if ln.startswith("beta")).split()
    assert alpha[1] == "2" and beta[1] == "0"


def test_default_out_is_dream_work_today_under_the_repo(env):
    write_jsonl(env["claude"] / FOLDER_A / "a.jsonl", [U("KEEP default out")])
    r = run(env, "dream_extract.py", "--claude-projects", env["claude"])
    assert r.returncode == 0, r.stderr
    assert session_files(env["repo"] / "dream" / "work" / TODAY, "alpha")


def test_single_session_mode(env):
    sess = write_jsonl(env["tmp"] / "loose.jsonl", [U("KEEP loose session"), A("KEEP loose reply")])
    out = env["tmp"] / "adhoc"
    r = run(env, "dream_extract.py", "--session", sess, "--out", out)
    assert r.returncode == 0, r.stderr
    files = list((out / "_session").glob("*.md"))
    assert len(files) == 1
    body = files[0].read_text(encoding="utf-8")
    assert "KEEP loose session" in body and "KEEP loose reply" in body


# --------------------------------------------------------------------------- extract: memory index


def test_memory_index(env):
    mem = env["claude"] / FOLDER_A / "memory"
    mem.mkdir(parents=True)
    (mem / "MEMORY.md").write_text("- [Style](feedback_style.md) — terse replies\n"
                                   "- [Deadline](project_deadline.md) — Friday\n", encoding="utf-8")
    (mem / "feedback_style.md").write_text(
        "---\nname: Style\ndescription: Casey wants terse replies\ntype: feedback\n---\nBody\n",
        encoding="utf-8")
    (mem / "project_deadline.md").write_text("no frontmatter here\n", encoding="utf-8")
    write_jsonl(env["claude"] / FOLDER_A / "a.jsonl", [U("KEEP x")])
    out, _ = extract(env)
    idx = (out / "alpha" / "_memory_index.md").read_text(encoding="utf-8")
    assert "terse replies" in idx                       # MEMORY.md content
    assert "feedback_style.md [feedback]: Casey wants terse replies" in idx
    assert "project_deadline.md" in idx
    assert str(mem) in idx                               # absolute path for the subagents


def test_missing_memory_folder_is_not_an_error(env):
    out, r = extract(env)
    idx = (out / "alpha" / "_memory_index.md").read_text(encoding="utf-8")
    assert "no memory folder" in idx.lower()
    assert (out / "beta" / "_memory_index.md").exists()


# --------------------------------------------------------------------------- dream_backup


def backup(env, *files, root=True):
    args = ["--claude-projects", env["claude"]] if root else []
    return run(env, "dream_backup.py", *args, *files)


def test_backup_copies_under_dated_folder(env):
    mem = env["claude"] / FOLDER_A / "memory"
    mem.mkdir(parents=True)
    f1 = mem / "MEMORY.md"
    f2 = mem / "feedback_style.md"
    f1.write_text("index v1", encoding="utf-8")
    f2.write_text("style v1", encoding="utf-8")
    r = backup(env, f1, f2)
    assert r.returncode == 0, r.stderr
    snap = env["repo"] / "memory-snapshots" / TODAY / FOLDER_A / "memory"
    assert (snap / "MEMORY.md").read_text(encoding="utf-8") == "index v1"
    assert (snap / "feedback_style.md").read_text(encoding="utf-8") == "style v1"
    assert "MEMORY.md" in r.stdout and "feedback_style.md" in r.stdout
    assert f1.read_text(encoding="utf-8") == "index v1"      # original untouched


def test_backup_happens_before_the_edit_and_survives_a_second_run(env):
    mem = env["claude"] / FOLDER_A / "memory"
    mem.mkdir(parents=True)
    f = mem / "rule.md"
    f.write_text("original", encoding="utf-8")
    assert backup(env, f).returncode == 0
    f.write_text("edited by apply", encoding="utf-8")          # the apply step
    # a second apply the same day backs up again: the pre-edit original must survive
    r = backup(env, f)
    assert r.returncode == 0
    snap = env["repo"] / "memory-snapshots" / TODAY / FOLDER_A / "memory" / "rule.md"
    assert snap.read_text(encoding="utf-8") == "original"
    assert "kept existing backup" in r.stdout


def test_backup_refuses_files_outside_claude_projects(env):
    inside = env["claude"] / FOLDER_A / "memory" / "ok.md"
    inside.parent.mkdir(parents=True)
    inside.write_text("ok", encoding="utf-8")
    outside = env["tmp"] / "elsewhere.md"
    outside.write_text("nope", encoding="utf-8")
    r = backup(env, inside, outside)
    assert r.returncode != 0
    assert "outside" in r.stderr
    # all-or-nothing: the valid file in the same call was not copied either
    assert not (env["repo"] / "memory-snapshots").exists()


def test_backup_refuses_path_traversal(env):
    sneaky = env["claude"] / FOLDER_A / ".." / ".." / "elsewhere.md"
    (env["tmp"] / "elsewhere.md").write_text("nope", encoding="utf-8")
    r = backup(env, sneaky)
    assert r.returncode != 0 and not (env["repo"] / "memory-snapshots").exists()


def test_backup_refuses_missing_file_and_bare_root_file(env):
    r = backup(env, env["claude"] / FOLDER_A / "memory" / "missing.md")
    assert r.returncode != 0 and "not a file" in r.stderr
    top = env["claude"] / "stray.md"
    top.write_text("x", encoding="utf-8")
    r = backup(env, top)
    assert r.returncode != 0
    assert not (env["repo"] / "memory-snapshots").exists()


def test_backup_defaults_to_this_machines_claude_projects(env):
    f = env["claude"] / FOLDER_B / "memory" / "m.md"
    f.parent.mkdir(parents=True)
    f.write_text("m", encoding="utf-8")
    r = backup(env, f, root=False)       # root comes from COS_CONFIG
    assert r.returncode == 0, r.stderr
    assert (env["repo"] / "memory-snapshots" / TODAY / FOLDER_B / "memory" / "m.md").exists()


# --------------------------------------------------------------------------- skill contract


@pytest.fixture(scope="module")
def skill():
    return SKILL.read_text(encoding="utf-8")


def test_skill_frontmatter(skill):
    assert skill.startswith("---\nname: dream\n")
    assert "description:" in skill.split("---")[1]


def test_skill_analyze_contract(skill):
    for needle in ["bin/dream_extract.py", 'model: "sonnet"', "evidence", "DATA",
                   "promote", "alert", "merge", "delete", "update", "add",
                   "prevalence", "proposals/<today>.md", "dream <date>",
                   "core/rules.md", "_memory_index.md", "verbatim", "200 chars"]:
        assert needle in skill, needle


def test_skill_apply_contract(skill):
    apply_part = skill.split("## Apply", 1)[1]
    for needle in ["/dream apply 1,3,7", "bin/dream_backup.py", "MEMORY.md",
                   "applied", "failed", "dream apply <date>", "push",
                   "exactly the named items", "Never touch memory files not named"]:
        assert needle in apply_part, needle
    # backup comes before the edit step
    assert apply_part.index("dream_backup.py") < apply_part.index("Apply by type")
    # and the skill states that nothing happens without item numbers
    assert "unless Casey names item numbers" in skill


def test_skill_does_not_apply_during_analyze(skill):
    analyze = skill.split("## Analyze", 1)[1].split("## Apply", 1)[0]
    assert "Do not apply anything" in analyze
