"""Shared config loading for the chief-of-staff scripts.

COS_REPO and COS_CONFIG override the repo root and config path (used by tests).
"""

import json
import os
import socket
from pathlib import Path

REPO = Path(os.environ.get("COS_REPO") or Path(__file__).resolve().parent.parent)
CONFIG = Path(os.environ.get("COS_CONFIG") or REPO / "config" / "projects.json")


def load_config():
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def expand(path):
    return Path(os.path.expanduser(path))


def this_machine(cfg):
    """Return (name, machine dict) for the machine we're running on."""
    host = socket.gethostname().lower()
    machines = cfg["machines"]
    for name, m in machines.items():
        if name.lower() == host:
            return name, m
    # Fall back to the first machine whose projects root exists here.
    for name, m in machines.items():
        if expand(m["projects_root"]).is_dir():
            return name, m
    raise SystemExit(f"no machine in config matches host {host!r}")


def active_projects(cfg, machine_name=None):
    """Active projects, optionally only those configured for one machine."""
    out = []
    for p in cfg["projects"]:
        if not p.get("active", True):
            continue
        if machine_name and machine_name not in p.get("machines", cfg["machines"].keys()):
            continue
        out.append(p)
    return out


def memory_folders(project, machine_name):
    """Memory folder names for a project on a machine (a plain list means home-pc)."""
    mem = project.get("memory", [])
    if isinstance(mem, dict):
        return mem.get(machine_name, [])
    return mem if machine_name == "home-pc" else []


def norm(path):
    return str(Path(path)).replace("\\", "/").rstrip("/").lower()
