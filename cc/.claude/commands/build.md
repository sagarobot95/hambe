---
description: Build one module (or all) with the builder chosen in hambe.yaml, or override with "via"
argument-hint: <module|all> [via local|claude|agy]
---
Build request: $ARGUMENTS

- Parse "<module|all> [via <builder>]". For "all", call `project_assignments` and build modules one at a time
  in plan order, stopping at the first failure.
- For each module call `build_module` (module, via if given). If it is REFUSED, show the reason and stop;
  never work around it.
- Local build: work only in the returned worktree, inside the module's path.
- After each build: call `plan_checks`, run every relevant command in the worktree with Bash, AND call
  `run_check` for every item under "REQUIRED REAL CHECKS" in the build result (GNOME extensions load in a
  test GNOME Shell; install scripts run in a sandbox). Show each verdict and its evidence. Never say a check
  passed without running it. If a check fails, fix it once (locally), re-run, and report. Never merge a module
  whose required check FAILED.
- If a check found a mistake that could happen again, call `lesson_propose` and tell the user how to approve it.
- Then show `git -C <worktree> status --short` and ask the user before merging the branch hambe/<module>.
