"""Back up memory files before `/dream apply` edits them.

    python bin/dream_backup.py <file> [<file> ...]

Copies each file, which must live under the machine's claude_projects folder
(~/.claude/projects), to memory-snapshots/<today>/<folder>/<relative path> in this repo.
An existing same-day backup is never overwritten (it holds the pre-edit original).
Refuses (non-zero exit, nothing copied) if any file is outside that folder or missing.
Reads the originals only; never writes under ~/.claude/projects.
"""

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import REPO, expand, load_config, this_machine  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--claude-projects", help="override the claude_projects folder (tests)")
    args = ap.parse_args(argv)

    if args.claude_projects:
        root = Path(args.claude_projects)
    else:
        _, machine = this_machine(load_config())
        root = expand(machine["claude_projects"])
    root = root.resolve()
    dest_root = REPO / "memory-snapshots" / datetime.now().strftime("%Y-%m-%d")

    plan = []
    for name in args.files:
        src = Path(name).expanduser().resolve()
        try:
            rel = src.relative_to(root)
        except ValueError:
            print(f"refused: {src} is outside {root}", file=sys.stderr)
            return 2
        if len(rel.parts) < 2:
            print(f"refused: {src} is not inside a project folder under {root}", file=sys.stderr)
            return 2
        if not src.is_file():
            print(f"refused: {src} is not a file", file=sys.stderr)
            return 2
        plan.append((src, dest_root / rel))

    for src, dest in plan:
        if dest.exists():
            # A same-day backup is the pre-edit original; a second apply must not replace it.
            print(f"kept existing backup {dest} (not overwritten)")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        print(f"copied {src} -> {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
