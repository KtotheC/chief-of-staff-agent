"""Tests for bin/context_hook.py: run it as a subprocess against a temp repo and config."""

import datetime
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parent.parent / "bin" / "context_hook.py"

TODAY = datetime.date.today()


def day(offset):
    return (TODAY + datetime.timedelta(days=offset)).isoformat()


def note(name="Alpha", pid="alpha", alerts="", links="- Beta reads our export.\n",
         rules="- Never touch the live desk.\n", intro="Alpha is a test project."):
    return (
        f"---\nproject: {pid}\nupdated: 2026-11-05\n---\n# {name}\n"
        f"**What it is:** {intro}\n"
        f"**Repo:** o/{pid} · `Projects/{pid}` · desktop session \"{name}\"\n\n"
        f"## Alerts\n{alerts}\n"
        "## Now (in flight)\n- NOW-SECTION-MARKER should never be injected\n\n"
        "## Next\n- NEXT-SECTION-MARKER\n\n"
        "## Waiting on Casey (decisions)\n- WAITING-MARKER\n\n"
        "## Dated follow-ups\n- 2026-11-07 — FOLLOWUP-MARKER\n\n"
        f"## Links to other projects\n{links}\n"
        f"## Rules other agents should know\n{rules}"
    )


@pytest.fixture
def env():
    """A temp chief-of-staff repo plus a projects_root with one folder per session cwd."""
    # tempfile rather than tmp_path: pytest's shared basetemp can be unreadable on Windows.
    with tempfile.TemporaryDirectory(prefix="cos-hook-") as td:
        yield build_env(Path(td).resolve())


def build_env(tmp_path):
    repo = tmp_path / "cos"
    (repo / "portfolio").mkdir(parents=True)
    (repo / "core").mkdir()
    (repo / "config").mkdir()
    root = tmp_path / "projects"
    for folder in ("alpha", "beta", "shared", "gamma"):
        (root / folder).mkdir(parents=True)
    (repo / "core" / "rules.md").write_text("# Core rules\n- CORE-RULE-MARKER\n", encoding="utf-8")
    (repo / "portfolio" / "alpha.md").write_text(note(), encoding="utf-8")
    (repo / "portfolio" / "beta.md").write_text(note("Beta", "beta"), encoding="utf-8")
    cfg = {
        "machines": {"testbox": {"projects_root": root.as_posix(),
                                 "claude_projects": (tmp_path / "claude").as_posix()},
                     "othermachine": {"projects_root": (tmp_path / "nowhere").as_posix(),
                                      "claude_projects": (tmp_path / "x").as_posix()}},
        "projects": [
            {"id": "alpha", "name": "Alpha", "session_cwds": ["alpha", "shared"]},
            {"id": "beta", "name": "Beta", "session_cwds": ["beta"]},
            {"id": "gamma", "name": "Gamma", "session_cwds": ["gamma"], "active": False},
            {"id": "delta", "name": "Delta", "session_cwds": ["delta"], "machines": ["othermachine"]},
        ],
    }
    (repo / "config" / "projects.json").write_text(json.dumps(cfg), encoding="utf-8")
    (repo / "portfolio" / "gamma.md").write_text(note("Gamma", "gamma"), encoding="utf-8")
    (root / "delta").mkdir()
    (repo / "portfolio" / "delta.md").write_text(note("Delta", "delta"), encoding="utf-8")
    return type("Env", (), {"repo": repo, "root": root, "cfg": cfg,
                            "cfg_path": repo / "config" / "projects.json"})


def run(env, stdin, extra_env=None, cwd=None):
    e = dict(os.environ)
    e.pop("COS_HOOK_OFF", None)
    e.update({"COS_REPO": str(env.repo), "COS_CONFIG": str(env.cfg_path), "PYTHONIOENCODING": "utf-8"})
    e.update(extra_env or {})
    if not isinstance(stdin, (bytes, str)):
        stdin = json.dumps(stdin)
    if isinstance(stdin, str):
        stdin = stdin.encode("utf-8")
    return subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True,
                          env=e, cwd=str(cwd or env.repo), timeout=20)


def context(result):
    assert result.returncode == 0, result.stderr
    out = result.stdout.decode("utf-8")
    assert out.strip(), "expected hook output"
    payload = json.loads(out)["hookSpecificOutput"]
    assert payload["hookEventName"] == "SessionStart"
    return payload["additionalContext"]


def hook_cwd(env, rel):
    return str(env.root / rel)


def test_match_outputs_note_slice_and_core_rules(env):
    ctx = context(run(env, {"cwd": hook_cwd(env, "alpha"), "source": "startup"}))
    note_path = (env.repo / "portfolio" / "alpha.md").as_posix()
    first = ctx.splitlines()[0]
    assert "Alpha" in first and note_path in first
    assert "own memory and CLAUDE.md" in first
    assert "Alpha is a test project." in ctx
    assert "Beta reads our export." in ctx
    assert "Never touch the live desk." in ctx
    assert "CORE-RULE-MARKER" in ctx
    assert "trimmed" not in ctx
    assert len(ctx) <= 3500


def test_only_slim_sections_are_injected(env):
    ctx = context(run(env, {"cwd": hook_cwd(env, "alpha")}))
    for marker in ("NOW-SECTION-MARKER", "NEXT-SECTION-MARKER", "WAITING-MARKER", "FOLLOWUP-MARKER"):
        assert marker not in ctx
    assert "project: alpha" not in ctx  # no frontmatter


def test_subfolder_match_case_and_backslashes(env):
    deep = str(env.root / "ALPHA" / "src" / "pkg").replace("/", "\\")
    ctx = context(run(env, {"cwd": deep}))
    assert "Alpha is a test project." in ctx


def test_second_session_cwd_of_same_project(env):
    ctx = context(run(env, {"cwd": hook_cwd(env, "shared")}))
    assert "Alpha is a test project." in ctx


def test_other_project_gets_its_own_note(env):
    ctx = context(run(env, {"cwd": hook_cwd(env, "beta")}))
    assert "Beta is a test project." not in ctx  # note text says "Alpha is a test project."
    assert "Chief-of-staff note for Beta" in ctx


def test_sibling_prefix_does_not_match(env):
    (env.root / "alpha-extra").mkdir()
    r = run(env, {"cwd": hook_cwd(env, "alpha-extra")})
    assert r.returncode == 0 and r.stdout.strip() == b""


def test_no_match_prints_nothing(env):
    r = run(env, {"cwd": str(env.root.parent / "elsewhere"), "source": "startup"})
    assert r.returncode == 0
    assert r.stdout.strip() == b""


def test_inactive_project_gets_nothing(env):
    r = run(env, {"cwd": hook_cwd(env, "gamma")})
    assert r.returncode == 0 and r.stdout.strip() == b""


def test_project_not_configured_for_this_machine_gets_nothing(env):
    r = run(env, {"cwd": hook_cwd(env, "delta")})
    assert r.returncode == 0 and r.stdout.strip() == b""


@pytest.mark.parametrize("stdin", [b"", b"   \n", b"not json {", b"[1, 2]", b'{"source": "startup"}',
                                   b'{"cwd": null}'])
def test_bad_stdin_falls_back_to_process_cwd(env, stdin):
    ctx = context(run(env, stdin, cwd=env.root / "alpha"))
    assert "Alpha is a test project." in ctx


def test_bad_stdin_outside_a_project_is_silent(env):
    r = run(env, b"garbage", cwd=env.repo)
    assert r.returncode == 0 and r.stdout.strip() == b""


def test_missing_note_is_silent(env):
    (env.repo / "portfolio" / "alpha.md").unlink()
    r = run(env, {"cwd": hook_cwd(env, "alpha")})
    assert r.returncode == 0 and r.stdout.strip() == b""
    line = (env.repo / "logs" / "hook.log").read_text(encoding="utf-8").strip().split("\t")
    assert line[3:] == ["alpha", "0"]


def test_missing_core_rules_still_outputs_note(env):
    (env.repo / "core" / "rules.md").unlink()
    ctx = context(run(env, {"cwd": hook_cwd(env, "alpha")}))
    assert "Alpha is a test project." in ctx and "CORE-RULE-MARKER" not in ctx


@pytest.mark.parametrize("breakage", ["missing", "garbage"])
def test_broken_config_is_silent(env, breakage):
    if breakage == "missing":
        env.cfg_path.unlink()
    else:
        env.cfg_path.write_text("{ nope", encoding="utf-8")
    r = run(env, {"cwd": hook_cwd(env, "alpha")})
    assert r.returncode == 0 and r.stdout.strip() == b""


def test_no_machine_matches_is_silent(env):
    env.cfg["machines"] = {"ghost": {"projects_root": str(env.root.parent / "nope"),
                                     "claude_projects": "x"}}
    env.cfg_path.write_text(json.dumps(env.cfg), encoding="utf-8")
    r = run(env, {"cwd": hook_cwd(env, "alpha")})
    assert r.returncode == 0 and r.stdout.strip() == b""


def test_expired_alerts_are_dropped(env):
    alerts = (
        f"- {day(-10)} → {day(-1)} — EXPIRED-YESTERDAY (src)\n"
        f"- {day(-3)} → {day(0)} — ENDS-TODAY (src)\n"
        f"- {day(0)} → {day(7)} — FUTURE-END (src)\n"
        f"- {day(-30)} → {day(-20)} — EXPIRED-LONG-AGO (src)\n"
        "  continuation of nothing\n"
    )
    (env.repo / "portfolio" / "alpha.md").write_text(note(alerts=alerts), encoding="utf-8")
    ctx = context(run(env, {"cwd": hook_cwd(env, "alpha")}))
    assert "EXPIRED-YESTERDAY" not in ctx and "EXPIRED-LONG-AGO" not in ctx
    assert "ENDS-TODAY" in ctx and "FUTURE-END" in ctx
    assert "## Alerts" in ctx


def test_ascii_arrow_alert_dates_are_understood(env):
    alerts = f"- {day(-9)} -> {day(-2)} — ASCII-EXPIRED (src)\n- {day(0)} -> {day(3)} — ASCII-LIVE (src)\n"
    (env.repo / "portfolio" / "alpha.md").write_text(note(alerts=alerts), encoding="utf-8")
    ctx = context(run(env, {"cwd": hook_cwd(env, "alpha")}))
    assert "ASCII-EXPIRED" not in ctx and "ASCII-LIVE" in ctx


def test_alerts_heading_omitted_when_all_expired(env):
    alerts = f"- {day(-10)} → {day(-1)} — EXPIRED (src)\n"
    (env.repo / "portfolio" / "alpha.md").write_text(note(alerts=alerts), encoding="utf-8")
    ctx = context(run(env, {"cwd": hook_cwd(env, "alpha")}))
    assert "EXPIRED" not in ctx and "## Alerts" not in ctx


def big_bullets(tag, n, size):
    return "".join(f"- {tag}{i} " + "x" * size + "\n" for i in range(n))


def test_over_budget_trims_rules_before_links_and_marks(env):
    # Links ~800 chars, Rules ~2,400 chars: dropping part of Rules alone is enough.
    links = big_bullets("LINK", 4, 190)
    rules = big_bullets("RULE", 12, 190)
    (env.repo / "portfolio" / "alpha.md").write_text(note(links=links, rules=rules), encoding="utf-8")
    ctx = context(run(env, {"cwd": hook_cwd(env, "alpha")}))
    note_path = (env.repo / "portfolio" / "alpha.md").as_posix()
    assert len(ctx) <= 3500
    assert ctx.rstrip().endswith(f"[trimmed; full note at {note_path}]")
    for i in range(4):
        assert f"LINK{i} " in ctx  # Links untouched
    assert "RULE0 " in ctx and "RULE11 " not in ctx  # Rules trimmed from the end
    assert "CORE-RULE-MARKER" in ctx


def test_over_budget_trims_links_after_rules_are_gone(env):
    links = big_bullets("LINK", 20, 190)
    rules = big_bullets("RULE", 12, 190)
    (env.repo / "portfolio" / "alpha.md").write_text(note(links=links, rules=rules), encoding="utf-8")
    ctx = context(run(env, {"cwd": hook_cwd(env, "alpha")}))
    assert len(ctx) <= 3500
    assert "RULE0 " not in ctx and "## Rules other agents should know" not in ctx
    assert "LINK0 " in ctx and "LINK19 " not in ctx
    assert "[trimmed; full note at " in ctx


def test_trimming_never_touches_header_or_alerts(env):
    alerts = "".join(f"- {day(0)} → {day(5)} — ALERT{i} " + "y" * 150 + " (src)\n" for i in range(6))
    links = big_bullets("LINK", 12, 190)
    rules = big_bullets("RULE", 12, 190)
    (env.repo / "portfolio" / "alpha.md").write_text(
        note(alerts=alerts, links=links, rules=rules), encoding="utf-8")
    ctx = context(run(env, {"cwd": hook_cwd(env, "alpha")}))
    assert len(ctx) <= 3500
    note_path = (env.repo / "portfolio" / "alpha.md").as_posix()
    assert f"full note: {note_path}" in ctx.splitlines()[0]
    assert "Alpha is a test project." in ctx
    for i in range(6):
        assert f"ALERT{i} " in ctx
    assert "RULE0 " not in ctx
    assert ctx.rstrip().endswith("]") and "[trimmed; full note at " in ctx


def test_oversize_alerts_are_kept_even_over_budget(env):
    alerts = "".join(f"- {day(0)} → {day(5)} — ALERT{i} " + "y" * 400 + " (src)\n" for i in range(10))
    (env.repo / "portfolio" / "alpha.md").write_text(note(alerts=alerts), encoding="utf-8")
    ctx = context(run(env, {"cwd": hook_cwd(env, "alpha")}))
    for i in range(10):
        assert f"ALERT{i} " in ctx
    assert "[trimmed; full note at " in ctx
    assert "Never touch the live desk." not in ctx


def test_under_budget_has_no_trim_marker(env):
    ctx = context(run(env, {"cwd": hook_cwd(env, "alpha")}))
    assert "[trimmed" not in ctx


def test_log_line_written(env):
    assert not (env.repo / "logs").exists()
    r = run(env, {"cwd": hook_cwd(env, "alpha"), "source": "resume"})
    ctx = context(r)
    lines = (env.repo / "logs" / "hook.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    when, source, cwd, pid, chars = lines[0].split("\t")
    datetime.datetime.fromisoformat(when)
    assert (source, cwd, pid) == ("resume", hook_cwd(env, "alpha"), "alpha")
    assert int(chars) == len(ctx)


def test_log_line_appended_for_no_match(env):
    run(env, {"cwd": hook_cwd(env, "alpha"), "source": "startup"})
    run(env, {"cwd": str(env.root.parent / "elsewhere"), "source": "clear"})
    lines = (env.repo / "logs" / "hook.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert lines[1].split("\t")[1] == "clear"
    assert lines[1].split("\t")[3:] == ["-", "0"]


def test_log_failure_is_ignored(env):
    (env.repo / "logs").write_text("i am a file, not a folder", encoding="utf-8")
    ctx = context(run(env, {"cwd": hook_cwd(env, "alpha")}))
    assert "Alpha is a test project." in ctx


def test_hook_off_prints_and_logs_nothing(env):
    r = run(env, {"cwd": hook_cwd(env, "alpha")}, extra_env={"COS_HOOK_OFF": "1"})
    assert r.returncode == 0 and r.stdout.strip() == b""
    assert not (env.repo / "logs").exists()
