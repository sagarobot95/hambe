---
description: Build one module (or all) with the builder chosen in hambe.yaml, or override with "via"
argument-hint: "<module|all> [via local|claude|agy]"
---
Build request: $ARGUMENTS

- Parse "<module|all> [via <builder>]".
- For "all" (or several modules) without "via": call `build_start` (modules omitted = all). Cloud modules build in
  parallel in the background. Then build the LOCAL modules it lists yourself, one at a time (steps below), and
  between them call `build_status(job, wait=0)`; when the local ones are done, keep calling
  `build_status(job, wait=120)` until it says DONE. Show each finished module's result to the user as it arrives
  (files, builder notes, real check evidence). Checks for cloud modules were already run by Hambe: report them,
  do not invent others.
- For one module (or with "via"):
  call `build_module` (module, via if given). If it is REFUSED, show the reason and stop;
  never work around it.
- Local build: work only in the returned worktree, inside the module's path.
- After each build: call `plan_checks`, run every relevant command in the worktree with Bash, AND call
  `run_check` for every item under "REQUIRED REAL CHECKS" in the build result (GNOME extensions load in a
  test GNOME Shell; install scripts run in a sandbox). Show each verdict and its evidence. Never say a check
  passed without running it. If a check fails, fix it once (locally), re-run, and report. Never merge a module
  whose required check FAILED.
- If a check found a mistake that could happen again, call `lesson_propose` and tell the user how to approve it.
- Then show `git -C <worktree> status --short` and ask the user before merging the branch hambe/<module>.
