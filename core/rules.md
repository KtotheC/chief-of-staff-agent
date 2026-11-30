# Rules that hold across Casey's projects

Example rules. Each one names where it came from, so it can be traced and retired.

- Default in every project: coding and tasks (runs, sweeps, merges, checks over ~3 tool calls) go to Sonnet subagents (`model: "sonnet"`); the lead briefs, decides and reports. (Casey 11/05)
- Default in every project: work lands on main. Run the repo's local gate, then commit to main, or merge the branch/PR to main, and push; don't leave finished work on a branch. (Casey 11/05)
- Casey's terminal is Windows PowerShell 5.1: no `&&`; give separate lines or `;`, tagged `powershell`. (home 9/21)
- Tests and gates are measurements that report evidence, never permission. Anything involving money still needs Casey's word.
- Don't relay between sessions or hand work to another machine's agent unless Casey asks.
- Reporting style differs by project. Follow the project's own memory, not another project's.
