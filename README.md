# Chief of staff

A Claude Code agent that keeps the picture across many active projects, so each project's own coding agent gets the cross-project context it can't see from its own repo.

It runs entirely inside Claude Code: Markdown files, a few standard-library Python scripts, three skills and a SessionStart hook. No database, no API keys.

## What it does

- **`/standup`**: checks git, worktree and memory state for every tracked repo (on this machine and, over SSH, on others), refreshes a short note per project, and writes a daily brief: what needs me, what's due, what's at risk between projects.
- **Context hook**: when a Claude Code session starts in a tracked repo, `bin/context_hook.py` injects that project's live alerts, cross-project links and shared rules, within a 3,500-character budget. It never fails a session.
- **`/dream`**: reads recent session transcripts, finds memory that is stale, duplicated or contradicted, and writes evidence-backed proposals. Nothing changes until I approve specific items, and every approved edit is backed up first.
- **`/add-project`**: finds a repo's memory folders and session folders, adds it to the config and drafts its note.

Design and boundaries are in [docs/SPEC.md](docs/SPEC.md).

## Layout

| Path | What it is |
|---|---|
| `config/projects.json` | Machines and tracked projects (the checked-in file holds example projects) |
| `portfolio/<id>.md` | One short note per project ([template](portfolio/_template.md), [example](portfolio/storefront.md)) |
| `core/rules.md` | Rules shared by every project's sessions |
| `bin/` | `status.py`, `context_hook.py`, `dream_extract.py`, `dream_backup.py` |
| `.claude/skills/` | `/standup`, `/dream`, `/add-project` |
| `tests/` | pytest suite using temp repos, temp configs and synthetic transcripts |

## Run it

Requires Python 3 and pytest.

```
python -m pytest -q
python bin/status.py --text
```

To wire the hook, add a SessionStart command to `~/.claude/settings.json` that runs `python <repo>/bin/context_hook.py` (see SPEC section 12).

## How it was built

Designed by me and built with Claude Code, with Sonnet subagents doing the reading and extraction work. The principles: memory as plain files, one writer per layer, propose rather than rewrite, a small always-loaded context, and everything versioned with its source.
