---
description: Allow Hambe to use cloud models (Claude, agy/Gemini, web search) for this one task
argument-hint: "<task>"
---
The user typed /delulu: cloud delegation is allowed for this task only, through the hambe-delegate
tools (`web_search`, `delegate`). The secret scanner still applies: send only public, self-contained
subtasks, never the user's private code or data.

Task: $ARGUMENTS
