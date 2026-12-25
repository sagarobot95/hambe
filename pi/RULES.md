## Where you run
You run on Pi, inside a Docker container that holds this project and ordinary build tools (Python, Node, gcc, git).
The user's other files, their logins and the cloud CLIs are not in it. Use `pip`/`npm` inside the project (a venv),
never `sudo` or `apt`. If something needs a tool that is only on the laptop (ROS, CUDA, GNOME), say so: the user can
run it, or start `hambe --claude`. `run_check` does run on the laptop.

- Hambe's own tools (`route_task`, `delegate`, `web_search`, `build_module`, ...) are called by these plain names.
- "Bash", "Edit" and "Write" in Hambe's rules are your `bash`, `edit` and `write` tools.
- `route_task` is Laya's advice within fixed rules. Follow it: "local" means do it yourself, otherwise call the tool
  it names with the provider and model it gives.
