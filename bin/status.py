"""Read-only live state of the tracked projects, on this machine and optionally the others.

    python bin/status.py           # JSON for this machine (what /standup and SSH callers read)
    python bin/status.py --text    # short human-readable table
    python bin/status.py --fetch   # git fetch first so ahead/behind is current
    python bin/status.py --save    # also write state/<machine>.json (stable key order)
    python bin/status.py --all     # this machine plus every other enabled machine

--all runs this script over ssh on each other enabled machine; if that fails it falls
back to that machine's saved snapshot in state/, else reports the machine unavailable.
COS_SSH_TIMEOUT (seconds, default 20) bounds each ssh call.

Never writes to any repo except `git fetch` when --fetch is passed, and never writes
anything here except state/<machine>.json when --save is passed.
"""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
from common import (active_projects, expand, load_config, memory_folders,  # noqa: E402
                    this_machine)

SSH_TIMEOUT = 20
WORKTREE_DIRTY_MAX = 25   # above this many worktrees, skip the per-worktree dirty check
WORKTREE_DIRTY_LIST = 10  # report at most this many dirty worktree paths


def git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return r.stdout.rstrip() if r.returncode == 0 else None


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).astimezone().isoformat(timespec="minutes")


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="minutes")


def worktree_state(path):
    """(count excluding the main worktree, dirty paths or None when skipped)."""
    out = git(path, "worktree", "list", "--porcelain") or ""
    trees = [l[len("worktree "):] for l in out.splitlines() if l.startswith("worktree ")]
    others = trees[1:]  # git lists the main worktree first
    if len(others) > WORKTREE_DIRTY_MAX:
        return len(others), None
    dirty = []
    for wt in others:
        if git(wt, "status", "--porcelain"):
            dirty.append(wt)
            if len(dirty) >= WORKTREE_DIRTY_LIST:
                break
    return len(others), dirty


def repo_state(path, fetch):
    if not path.exists():
        return {"path": str(path), "absent": True}
    if not (path / ".git").exists():
        return {"path": str(path), "error": "not a git repo here"}
    if fetch:
        git(path, "fetch", "--quiet")
    porcelain = (git(path, "status", "--porcelain") or "").splitlines()
    changed = [l[3:] for l in porcelain if not l.startswith("??")]
    untracked = [l[3:] for l in porcelain if l.startswith("??")]
    ahead = behind = None
    counts = git(path, "rev-list", "--left-right", "--count", "HEAD...@{upstream}")
    if counts:
        ahead, behind = (int(x) for x in counts.split())
    stashes = git(path, "stash", "list") or ""
    worktrees, worktrees_dirty = worktree_state(path)
    return {
        "path": str(path),
        "branch": git(path, "branch", "--show-current"),
        "changed": len(changed),
        "untracked": len(untracked),
        "changed_files": changed[:10],
        "untracked_files": untracked[:10],
        "ahead": ahead,
        "behind": behind,
        "stashes": len(stashes.splitlines()),
        "last_commit": git(path, "log", "-1", "--format=%h %ci %s"),
        "worktrees": worktrees,
        "worktrees_dirty": worktrees_dirty,
    }


def newest(paths, pattern):
    best = None
    for p in paths:
        for f in p.glob(pattern):
            try:
                m = f.stat().st_mtime
            except OSError:
                continue
            if best is None or m > best[0]:
                best = (m, f.name)
    return {"file": best[1], "at": iso(best[0])} if best else None


def local_status(cfg, name, machine, fetch):
    root = expand(machine["projects_root"])
    cprojects = expand(machine["claude_projects"])
    out = {"machine": name, "at": now_iso(), "projects": []}
    projects = active_projects(cfg, name)
    # Repos are independent and git spawns are slow on Windows, so read them in parallel.
    paths = list(dict.fromkeys(root / r for p in projects for r in p["repos"]))
    with ThreadPoolExecutor(max_workers=8) as pool:
        states = dict(zip(paths, pool.map(lambda x: repo_state(x, fetch), paths)))
    for p in projects:
        mem_dirs = [cprojects / m for m in memory_folders(p, name)]
        out["projects"].append({
            "id": p["id"],
            "name": p["name"],
            "repos": [dict(states[root / r]) for r in p["repos"]],
            "memory_last_written": newest([d / "memory" for d in mem_dirs], "*.md"),
            "last_session": newest(mem_dirs, "*.jsonl"),
        })
    return out


def save_snapshot(status):
    state_dir = common.REPO / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps(status, indent=2, sort_keys=True) + "\n"
    (state_dir / (status["machine"] + ".json")).write_text(text, encoding="utf-8", newline="\n")


def ssh_timeout():
    try:
        return float(os.environ.get("COS_SSH_TIMEOUT") or SSH_TIMEOUT)
    except ValueError:
        return SSH_TIMEOUT


def ssh_status(machine):
    """Run status.py on another machine over ssh. Returns (data or None, error or None)."""
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", machine["ssh_host"],
           f"{machine['python']} {machine['repo_path']}/bin/status.py"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=ssh_timeout())
    except subprocess.TimeoutExpired:
        return None, f"ssh timed out after {ssh_timeout():g}s"
    except OSError as e:
        return None, f"cannot run ssh: {e}"
    if r.returncode != 0:
        return None, (r.stderr.strip() or f"ssh exited {r.returncode}")[-300:]
    try:
        data = json.loads(r.stdout)
    except ValueError:
        return None, "ssh output was not JSON: " + r.stdout.strip()[:200]
    if not isinstance(data, dict) or "projects" not in data:
        return None, "ssh output had no projects"
    return data, None


def age_hours(at):
    try:
        then = datetime.fromisoformat(at)
        if then.tzinfo is None:
            then = then.astimezone()
        return round((datetime.now(timezone.utc) - then).total_seconds() / 3600, 1)
    except (TypeError, ValueError):
        return None


def remote_status(name, machine):
    data, error = ssh_status(machine)
    if data is not None:
        return {"machine": name, "source": "ssh", "at": data.get("at"),
                "projects": data["projects"]}
    snap = common.REPO / "state" / (name + ".json")
    try:
        data = json.loads(snap.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "projects" not in data:
            raise ValueError("snapshot has no projects")
    except (OSError, ValueError) as e:
        return {"machine": name, "source": "unavailable",
                "error": f"{error}; no usable snapshot ({e})", "projects": []}
    return {"machine": name, "source": "snapshot", "age_hours": age_hours(data.get("at")),
            "at": data.get("at"), "error": error, "projects": data["projects"]}


def header(m):
    src = m.get("source")
    if src == "snapshot":
        age = m.get("age_hours")
        old = "age unknown" if age is None else ("<1h old" if age < 1 else f"{age:.0f}h old")
        return f"{m['machine']} (snapshot, {old})"
    if src == "unavailable":
        return f"{m['machine']} (unavailable: {m.get('error')})"
    label = {"local": " (local)", "ssh": " (ssh)"}.get(src, "")
    return f"{m['machine']}{label} @ {m.get('at')}"


def repo_label(project, repo):
    """Row label: the project name, or name/folder when the project has several repos."""
    if len(project["repos"]) < 2:
        return project["name"]
    folder = str(repo.get("path", "")).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    return f"{project['name']}/{folder}" if folder else project["name"]


def print_machine(m):
    print(header(m))
    width = max([11] + [len(repo_label(p, r)) for p in m["projects"] for r in p["repos"]])
    for p in m["projects"]:
        for r in p["repos"]:
            label = f"{repo_label(p, r):<{width}}"
            if r.get("absent"):
                print(f"  {label} absent ({r['path']})")
                continue
            if "error" in r:
                print(f"  {label} {r['error']}")
                continue
            sync = "" if r["ahead"] is None else f" +{r['ahead']}/-{r['behind']}"
            wt = ""
            if r.get("worktrees"):
                dirty = r.get("worktrees_dirty")
                note = "dirty unchecked" if dirty is None else f"{len(dirty)} dirty"
                wt = f", {r['worktrees']} worktree{'s' if r['worktrees'] != 1 else ''} ({note})"
            print(f"  {label} {r['branch']}{sync}  {r['changed']} changed, "
                  f"{r['untracked']} untracked, {r['stashes']} stash{wt}  | {r['last_commit']}")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = sys.argv[1:]
    cfg = load_config()
    name, machine = this_machine(cfg)
    local = local_status(cfg, name, machine, "--fetch" in args)
    if "--save" in args:
        save_snapshot(local)

    if "--all" in args:
        machines = [dict(local, source="local")]
        for other, m in cfg["machines"].items():
            if other == name or m.get("enabled") is False:
                continue
            machines.append(remote_status(other, m))
        result = {"at": now_iso(), "machines": machines}
        if "--text" in args:
            for m in machines:
                print_machine(m)
        else:
            print(json.dumps(result, indent=2))
    elif "--text" in args:
        print_machine(dict(local, source="plain"))
    else:
        print(json.dumps(local, indent=2))


if __name__ == "__main__":
    main()
