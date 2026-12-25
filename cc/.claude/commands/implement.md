---
description: Turn a plan.md into per-module builder choices (local / Claude / agy), asked to you module by module
argument-hint: "<plan.md> [project dir]"
---
The user wants to implement a plan: $ARGUMENTS

1. Call the `implement_analyze` tool with plan_path (and project_dir if given; default the current directory).
2. Show the user a compact table: module, path, suggested builder, reason. Mention if Laya was unavailable
   or the plan changed since the last assignment.
3. For each batch in `ask_user_question_batches`, call AskUserQuestion with those questions EXACTLY as given
   (same text, same options). Never pre-fill answers and never decide for the user.
4. After the answers, a hook saves them to hambe.yaml and tells you what was saved. Call
   `project_assignments` and show the final table.
5. If nothing was saved, tell the user to type `/assign <module>=<local|claude|agy> ...` (or `/assign accept`).
6. Stop. Do not start building until the user says so (e.g. `/build all` or `/build <module>`).
