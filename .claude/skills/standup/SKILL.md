---
name: standup
description: Casey's cross-project standup. Use when Casey asks for a standup, morning check, "what's going on", or the state of their projects.
---

# Standup

Run from the repo root (`C:/Users/you/Projects/chief-of-staff`). Notes are read by other sessions through the SessionStart hook, so keep them terse and factual.

1. **Live state.** Run `python bin/status.py --all --fetch --save --text` for the table (this machine plus every enabled machine; `--save` refreshes `state/<machine>.json`). Run `python bin/status.py --all` too when you need field detail. Note uncommitted or untracked work, commits not pushed or pulled, stashes, and dirty worktrees. A machine shown as `snapshot` or `unavailable` was not reachable: say so in the brief and treat its numbers as that old.
2. **Sessions.** Call `mcp__ccd_session_mgmt__list_sessions` (limit 30). Match sessions to projects by `cwd` using `session_cwds` in `config/projects.json`. Flag sessions that show as running but have had no activity for more than 24 hours, and piles of old repeat sessions (same title) that could be archived.
3. **Refresh stale notes.**
   - A note is stale if the project's `memory_last_written` or last commit from step 1 is newer than the note's `updated:` date. Spawn one Sonnet subagent per stale project (`model: "sonnet"`, in parallel) to rewrite `portfolio/<id>.md` in the `portfolio/_template.md` shape from the project's memory folder, CLAUDE.md/status docs and `git log` since the note's date. About 50 lines max, read only in the project repo.
   - **Drop expired Alerts.** In every note (stale or not), delete `## Alerts` lines whose expiry (`YYYY-MM-DD → YYYY-MM-DD`, the second date) is before today.
   - **Add new Alerts** for cross-project risks you found today, e.g. an uncommitted change to an export, schema or contract another project reads, or a dependency one project's change could break for another. Put each in the affected project's note as `- <today> → <expiry> — text (source)`, with a short expiry (about a week) and a source (file, commit or session).
4. **Due soon.** Collect "Dated follow-ups" and "Waiting on Casey" items from all notes. Anything due within 7 days or overdue goes at the top.
5. **Dream due.** If `proposals/` has no file dated within the last 7 days, add "Dream due: run `/dream`" to the brief.
6. **Write the day.** Append to `daily/<today>.md` (create it if missing; later runs the same day append): time, the brief below and the status table. Then commit this repo with `standup <date>` and push (`git add -A && git commit -m "standup <date>" && git push`). Include `state/` and any changed notes in the commit.
7. **Brief Casey** in chat, under ~200 words:
   - **Needs you:** decisions or manual steps, most urgent first
   - **Due soon:** items within 7 days
   - **Per project:** one line each (what moved since last standup, what's next)
   - **Hygiene:** uncommitted or unpushed work, dirty worktrees, stale sessions, a machine that was unreachable, "Dream due" if it applies. Offer to archive stale sessions; only archive on Casey's yes.
   - **Cross-project:** a contract or dependency that one project's change could break for another, including any Alerts added today
