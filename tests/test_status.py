"""Tests for bin/status.py. Runs it as a subprocess against temp git repos and a temp config."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATUS = ROOT / "bin" / "status.py"
sys.path.insert(0, str(ROOT / "bin"))

LOCAL = "home-pc"
REMOTE = "mac-test"
UNREACHABLE = "nonexistent-host.invalid"


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), "-c", "commit.gpgsign=false", *args],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, f"git {args} failed: {r.stderr}"
    return r.stdout.strip()


def init_repo(path, bare_upstream=None):
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@example.com")
    (path / "a.txt").write_text("one\n")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "init")
    if bare_upstream is not None:
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare_upstream)],
                       check=True)
        git(path, "remote", "add", "origin", str(bare_upstream))
        git(path, "push", "-q", "-u", "origin", "main")
    return path


def commit_file(repo, name, text="x\n", msg="more"):
    (repo / name).write_text(text)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", msg)


@pytest.fixture(scope="module")
def tmp_root():
    """Own temp root (pytest's default basetemp is not always writable here)."""
    d = Path(tempfile.mkdtemp(prefix="cos-status-test-")).resolve()
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def tmp_path(tmp_root):
    return Path(tempfile.mkdtemp(dir=tmp_root))


@pytest.fixture(scope="module")
def world(tmp_root):
    base = Path(tempfile.mkdtemp(dir=tmp_root))
    root = base / "Projects"
    claude = base / "claude"
    root.mkdir()
    claude.mkdir()

    init_repo(root / "clean")

    dirty = init_repo(root / "dirty")
    (dirty / "a.txt").write_text("stashed\n")
    git(dirty, "stash", "-q")
    (dirty / "a.txt").write_text("changed\n")  # one tracked change, one stash
    (dirty / "new.txt").write_text("new\n")
    (dirty / "c.txt").write_text("c\n")

    ahead = init_repo(root / "ahead", base / "ahead-up.git")
    commit_file(ahead, "local.txt", msg="local only")

    behind = init_repo(root / "behind", base / "behind-up.git")
    other = base / "behind-other"
    subprocess.run(["git", "clone", "-q", str(base / "behind-up.git"), str(other)], check=True)
    git(other, "config", "user.name", "Test")
    git(other, "config", "user.email", "test@example.com")
    commit_file(other, "remote.txt", msg="from elsewhere")
    git(other, "push", "-q", "origin", "main")

    wt = init_repo(root / "wt")
    git(wt, "worktree", "add", "-q", "-b", "feat-clean", str(root / "wt-clean"))
    git(wt, "worktree", "add", "-q", "-b", "feat-dirty", str(root / "wt-dirty"))
    (root / "wt-dirty" / "scratch.txt").write_text("wip\n")

    # Memory: a project with two memory folders, one with a transcript.
    mem_a = claude / "mem-a"
    (mem_a / "memory").mkdir(parents=True)
    (mem_a / "memory" / "MEMORY.md").write_text("- note\n")
    (mem_a / "memory" / "topic.md").write_text("topic\n")
    (mem_a / "session1.jsonl").write_text("{}\n")
    (claude / "mem-b" / "memory").mkdir(parents=True)
    (claude / "mem-b" / "memory" / "other.md").write_text("other\n")
    (claude / "mem-mac").mkdir()
    (claude / "mem-mac" / "mac.jsonl").write_text("{}\n")

    cfg = {
        "machines": {
            LOCAL: {"projects_root": str(root), "claude_projects": str(claude)},
            REMOTE: {"projects_root": str(base / "no-such-root"),
                     "claude_projects": str(base / "no-such-claude"),
                     "ssh_host": UNREACHABLE, "python": "python3",
                     "repo_path": "~/Projects/chief-of-staff"},
        },
        "projects": [
            {"id": "clean", "name": "Clean", "repos": ["clean"],
             "memory": ["mem-a", "mem-b"], "session_cwds": ["clean"]},
            {"id": "dirty", "name": "Dirty", "repos": ["dirty"], "memory": ["missing-mem"],
             "session_cwds": ["dirty"]},
            {"id": "ahead", "name": "Ahead", "repos": ["ahead"], "session_cwds": ["ahead"]},
            {"id": "behind", "name": "Behind", "repos": ["behind"], "session_cwds": ["behind"]},
            {"id": "wt", "name": "Wt", "repos": ["wt"], "session_cwds": ["wt"]},
            {"id": "gone", "name": "Gone", "repos": ["not-cloned-here"],
             "session_cwds": ["gone"]},
            {"id": "multi", "name": "Multi", "repos": ["clean", "ahead"],
             "memory": {LOCAL: ["mem-b"], REMOTE: ["mem-mac"]}, "session_cwds": ["multi"]},
            {"id": "off", "name": "Off", "repos": ["clean"], "active": False,
             "session_cwds": ["off"]},
            {"id": "remote-only", "name": "RemoteOnly", "repos": ["clean"],
             "machines": [REMOTE], "session_cwds": ["ro"]},
        ],
    }
    return {"base": base, "root": root, "claude": claude, "cfg": cfg}


def write_cfg(world, tmp_path, cfg=None):
    path = tmp_path / "projects.json"
    path.write_text(json.dumps(cfg or world["cfg"]))
    return path


def run(world, tmp_path, *args, cfg=None, timeout="8"):
    """Run status.py with a temp config and a temp COS_REPO (tmp_path)."""
    env = dict(os.environ)
    env["COS_CONFIG"] = str(write_cfg(world, tmp_path, cfg))
    env["COS_REPO"] = str(tmp_path)
    env["COS_SSH_TIMEOUT"] = timeout
    r = subprocess.run([sys.executable, str(STATUS), *args], capture_output=True, text=True,
                       encoding="utf-8", env=env, timeout=120)
    assert r.returncode == 0, r.stderr
    return r.stdout


def by_id(status):
    return {p["id"]: p for p in status["projects"]}


def repo(status, pid, i=0):
    return by_id(status)[pid]["repos"][i]


@pytest.fixture(scope="module")
def plain(world, tmp_root):
    return json.loads(run(world, Path(tempfile.mkdtemp(dir=tmp_root))))


def test_default_json_shape(plain):
    assert set(plain) == {"machine", "at", "projects"}
    assert plain["machine"] == LOCAL
    datetime.fromisoformat(plain["at"])
    p = by_id(plain)["clean"]
    assert set(p) == {"id", "name", "repos", "memory_last_written", "last_session"}
    assert set(p["repos"][0]) == {
        "path", "branch", "changed", "untracked", "changed_files", "untracked_files",
        "ahead", "behind", "stashes", "last_commit", "worktrees", "worktrees_dirty"}


def test_only_active_projects_for_this_machine(plain):
    assert set(by_id(plain)) == {"clean", "dirty", "ahead", "behind", "wt", "gone", "multi"}


def test_clean_repo(plain):
    r = repo(plain, "clean")
    assert r["branch"] == "main"
    assert (r["changed"], r["untracked"], r["stashes"]) == (0, 0, 0)
    assert r["changed_files"] == [] and r["untracked_files"] == []
    assert r["ahead"] is None and r["behind"] is None  # no upstream
    assert r["last_commit"].endswith("init")
    assert r["worktrees"] == 0 and r["worktrees_dirty"] == []


def test_dirty_and_untracked_repo(plain):
    r = repo(plain, "dirty")
    assert r["changed"] == 1 and r["changed_files"] == ["a.txt"]
    assert r["untracked"] == 2 and sorted(r["untracked_files"]) == ["c.txt", "new.txt"]
    assert r["stashes"] == 1


def test_ahead_repo(plain):
    r = repo(plain, "ahead")
    assert (r["ahead"], r["behind"]) == (1, 0)


def test_behind_needs_fetch(world, tmp_path):
    # Without --fetch the clone does not know about the new upstream commit.
    r = repo(json.loads(run(world, tmp_path)), "behind")
    assert (r["ahead"], r["behind"]) == (0, 0)
    r = repo(json.loads(run(world, tmp_path, "--fetch")), "behind")
    assert (r["ahead"], r["behind"]) == (0, 1)


def test_worktrees_exclude_main_and_list_dirty(world, plain):
    r = repo(plain, "wt")
    assert r["worktrees"] == 2
    assert len(r["worktrees_dirty"]) == 1
    assert Path(r["worktrees_dirty"][0]).resolve() == (world["root"] / "wt-dirty").resolve()


def test_worktree_dirty_check_skipped_when_many(world, monkeypatch):
    import status
    monkeypatch.setattr(status, "WORKTREE_DIRTY_MAX", 1)
    assert status.worktree_state(world["root"] / "wt") == (2, None)
    monkeypatch.setattr(status, "WORKTREE_DIRTY_MAX", 25)
    count, dirty = status.worktree_state(world["root"] / "wt")
    assert count == 2 and len(dirty) == 1


def test_worktree_dirty_list_capped(world, monkeypatch):
    import status
    monkeypatch.setattr(status, "WORKTREE_DIRTY_LIST", 1)
    # A second dirty worktree: the list still stops at the cap.
    extra = world["root"] / "wt-clean"
    (extra / "wip.txt").write_text("wip\n")
    try:
        count, dirty = status.worktree_state(world["root"] / "wt")
        assert count == 2 and len(dirty) == 1
    finally:
        (extra / "wip.txt").unlink()


def test_absent_repo(plain, world):
    r = repo(plain, "gone")
    assert set(r) == {"path", "absent"} and r["absent"] is True
    assert Path(r["path"]) == world["root"] / "not-cloned-here"


def test_not_a_git_repo(world, tmp_path):
    (world["root"] / "plain-folder").mkdir(exist_ok=True)
    cfg = json.loads(json.dumps(world["cfg"]))
    cfg["projects"] = [{"id": "pf", "name": "PF", "repos": ["plain-folder"]}]
    out = json.loads(run(world, tmp_path, cfg=cfg))
    assert repo(out, "pf")["error"] == "not a git repo here"


def test_memory_and_last_session(plain, world):
    p = by_id(plain)["clean"]
    assert p["memory_last_written"]["file"] in {"MEMORY.md", "topic.md", "other.md"}
    datetime.fromisoformat(p["memory_last_written"]["at"])
    assert p["last_session"]["file"] == "session1.jsonl"
    # Missing memory folder and a project with no memory key are fine.
    d = by_id(plain)["dirty"]
    assert d["memory_last_written"] is None and d["last_session"] is None
    assert by_id(plain)["ahead"]["memory_last_written"] is None


def test_per_machine_memory_dict(plain):
    # On the local machine only the LOCAL list applies (mem-b has other.md, no transcript).
    m = by_id(plain)["multi"]
    assert m["memory_last_written"]["file"] == "other.md"
    assert m["last_session"] is None


def test_text_output(world, tmp_path):
    out = run(world, tmp_path, "--text")
    assert out.splitlines()[0].startswith(f"{LOCAL} @ ")
    assert "Clean" in out and "Dirty" in out
    assert "+1/-0" in out  # ahead
    assert "2 worktrees (1 dirty)" in out
    assert "absent" in out
    assert "1 changed, 2 untracked, 1 stash" in out


def test_text_labels_multi_repo_projects_by_folder(world, tmp_path):
    cfg = json.loads(json.dumps(world["cfg"]))
    cfg["projects"] = [
        {"id": "two", "name": "Two", "repos": ["clean", "ahead"]},
        {"id": "one", "name": "One", "repos": ["dirty"]},
    ]
    out = run(world, tmp_path, "--text", cfg=cfg)
    rows = out.splitlines()[1:]
    assert len(rows) == 3
    assert rows[0].startswith("  Two/clean ") and rows[1].startswith("  Two/ahead ")
    assert rows[2].startswith("  One ") and "One/" not in out
    # Rows line up: the branch starts in the same column on every row.
    assert len({row.index("main") for row in rows}) == 1
    # JSON keeps the plain project name.
    data = json.loads(run(world, tmp_path, cfg=cfg))
    assert [p["name"] for p in data["projects"]] == ["Two", "One"]


def test_no_state_written_without_save(world, tmp_path):
    run(world, tmp_path)
    assert not (tmp_path / "state").exists()


def test_save_writes_sorted_pretty_json(world, tmp_path):
    out = json.loads(run(world, tmp_path, "--save"))
    snap = tmp_path / "state" / f"{LOCAL}.json"
    text = snap.read_bytes().decode("utf-8")
    saved = json.loads(text)
    assert saved["machine"] == LOCAL
    assert set(saved) == set(out)
    assert saved["projects"] == out["projects"]
    assert text == json.dumps(saved, indent=2, sort_keys=True) + "\n"
    assert "\r" not in text


def test_all_unreachable_without_snapshot_is_unavailable(world, tmp_path):
    out = json.loads(run(world, tmp_path, "--all"))
    assert [m["machine"] for m in out["machines"]] == [LOCAL, REMOTE]
    local, remote = out["machines"]
    assert local["source"] == "local" and "projects" in local
    assert remote["source"] == "unavailable"
    assert remote["error"] and remote["projects"] == []
    assert "age_hours" not in remote


def test_all_falls_back_to_snapshot_with_age(world, tmp_path):
    then = datetime.now().astimezone() - timedelta(hours=14)
    snap = {"machine": REMOTE, "at": then.isoformat(timespec="minutes"),
            "projects": [{"id": "clean", "name": "Clean", "repos": [
                {"path": "~/Projects/clean", "branch": "main", "changed": 3, "untracked": 0,
                 "changed_files": [], "untracked_files": [], "ahead": 0, "behind": 0,
                 "stashes": 0, "last_commit": "abc123 2026-11-04 x", "worktrees": 1,
                 "worktrees_dirty": []}],
                "memory_last_written": None, "last_session": None}]}
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / f"{REMOTE}.json").write_text(json.dumps(snap))
    out = json.loads(run(world, tmp_path, "--all"))
    remote = out["machines"][1]
    assert remote["source"] == "snapshot"
    assert 13.9 <= remote["age_hours"] <= 14.2
    assert remote["error"]
    assert remote["projects"] == snap["projects"]

    text = run(world, tmp_path, "--all", "--text")
    assert f"{REMOTE} (snapshot, 14h old)" in text
    assert f"{LOCAL} (local) @ " in text
    assert "3 changed" in text and "1 worktree (0 dirty)" in text


def test_all_text_unavailable_header(world, tmp_path):
    text = run(world, tmp_path, "--all", "--text")
    assert f"{REMOTE} (unavailable: " in text


def test_all_with_corrupt_snapshot_is_unavailable(world, tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / f"{REMOTE}.json").write_text("not json")
    remote = json.loads(run(world, tmp_path, "--all"))["machines"][1]
    assert remote["source"] == "unavailable"


def test_all_skips_disabled_machines(world, tmp_path):
    cfg = json.loads(json.dumps(world["cfg"]))
    cfg["machines"][REMOTE]["enabled"] = False
    out = json.loads(run(world, tmp_path, "--all", cfg=cfg))
    assert [m["machine"] for m in out["machines"]] == [LOCAL]
    # Without --all a second machine never appears either.
    assert "machines" not in json.loads(run(world, tmp_path, cfg=cfg))


def test_save_with_all_saves_only_local_machine(world, tmp_path):
    run(world, tmp_path, "--all", "--save")
    files = sorted(p.name for p in (tmp_path / "state").iterdir())
    assert files == [f"{LOCAL}.json"]
    assert "machines" not in json.loads((tmp_path / "state" / f"{LOCAL}.json").read_text())
