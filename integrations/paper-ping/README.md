# Optional Paper player ping command

Target: Paper 1.21.4. Other server versions and loaders have not been verified. This is separate from the web dashboard. It reads the estimated latency of a connected player from Paper, not the latency of the dashboard or the game server's public port.

1. Install JDK 21 and Maven using your Linux distribution's packages or vendor instructions.
2. From the repository root run `mvn -B -f integrations/paper-ping/pom.xml package`.
3. Copy `integrations/paper-ping/target/mc-fleet-ping-0.1.0.jar` into the test server's `plugins/` folder and restart that server.
4. With a player connected, run `mcfleetping PlayerName` in the local server console, or send it with `bash scripts/mc-fleet.sh alpha cmd mcfleetping PlayerName` and read the server log. Replace `alpha` with the configured fleet name and `PlayerName` with the actual name.

Check that a connected player returns a value in milliseconds, an offline player returns a message, and a player executing the command in-game receives no latency data. The plugin does not expose a network endpoint, and the dashboard does not read these values yet.

API reference: https://<scrubbed-url-domain>/paper/1.21.4/org/bukkit/entity/Player.html#getPing()
