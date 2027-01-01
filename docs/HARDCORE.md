# Create a Minecraft Java Edition Hardcore world

This is an opt-in command-line helper for a fresh world. It does not convert an existing world or change any existing world files. The server must already have generated `server.properties`.

1. Stop the server and back up its world and `server.properties` while it is stopped. The helper does not stop the server or check whether it is running.
2. From the repository root, run the command below, replacing `/path/to/server` with the server directory. Choose a world name that does not already exist.

   ```bash
   python3 scripts/mc-hardcore.py --server-dir /path/to/server --server-stopped hardcore_world
   ```

3. Start the server to generate the new world. Join it and check for the Hardcore heart icons before opening it to players.

The helper sets `hardcore=true` and `level-name=hardcore_world` for this example. It refuses to reuse an existing world name or its `_nether` and `_the_end` folders. To return to the previous world, stop the server and restore the backed-up `server.properties`. Restart only after restoring it. No world is deleted by this command.

See [Minecraft Wiki: server.properties](https://<scrubbed-url-domain>/w/Server.properties) for details on Java Edition server settings.
