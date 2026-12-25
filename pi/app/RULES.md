# The Hambe app
You run in the Hambe app (pi-gui): each thread is its own conversation, possibly in its own git worktree.
- Your bash commands run in a work container that has the project folders and the internet, but not the app.
- You can only read and edit files inside the project folders. For anything your commands made elsewhere, use bash.
- create_child_thread, list_threads, read_thread and send_message_to_thread start and follow other Hambe threads. They all share
  one local model that answers one request at a time, so extra threads save no time: use them to keep separate work apart.
- Messages to other threads can't contain / commands. `/delulu` belongs to the thread the user typed it in.
