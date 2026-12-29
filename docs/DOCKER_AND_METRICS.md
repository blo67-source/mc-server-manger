# Experimental Docker Compose and metrics

## Docker Compose
Set a long random `UI_TOKEN` in your shell environment, then run `docker compose up --build -d`. The dashboard binds to `127.0.0.1:8080` on the host. Use an authenticated HTTPS reverse proxy for remote access. Minecraft TCP port 25565 is exposed; configure your firewall. World and backup data use separate named volumes. The container runs as an unprivileged user.

This image uses Java 21. Some server versions/loaders need a different Java runtime. The image has not been validated against every supported loader and should be tested on a fresh instance. The `screen`-based process model is experimental inside Docker. `restart: unless-stopped` restarts the manager container, not necessarily a crashed Minecraft process. Do not assume the Minecraft server is automatically started or crash-recovered.

## TPS/MSPT metrics
`python3 scripts/mc-metrics.py --server-dir /path/to/server` prints JSON with the latest recognizable log samples. The parser does not request metrics from Minecraft; if the server does not log supported TPS/MSPT lines, values remain null. Player ping is intentionally null until a player-aware API is implemented. Do not treat these values as live telemetry.

Run `python3 -m unittest discover -s tests -p 'test_mc_metrics.py' -v` for offline parser tests.

## Outstanding
Dashboard integration, PWA, user accounts/RBAC, real-time player ping and end-to-end Docker tests remain unfinished.
