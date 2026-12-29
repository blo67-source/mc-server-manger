# Additional operations (experimental)

These helpers are optional and are not yet connected to the Web UI.

## Player commands
`bash scripts/mc-players.sh list`, `bash scripts/mc-players.sh whitelist add Steve`, `bash scripts/mc-players.sh whitelist remove Steve`, `bash scripts/mc-players.sh whitelist on`, `bash scripts/mc-players.sh op Steve`, `bash scripts/mc-players.sh deop Steve`, `bash scripts/mc-players.sh kick Steve`.

The server must be running. Player names are restricted to 3-16 ASCII letters, digits and underscores. Only grant OP to trusted people. For a named server, export `CONFIG_FILE` to its private `.env` before invoking the helper.

## Crash watchdog
`CONFIG_FILE=/path/to/server.env bash scripts/mc-watchdog.sh --start` starts a server and monitors it. Without `--start`, the server must already be running. Default interval is 15 seconds, with a maximum of 5 restarts per 600-second window and 10-second backoff. Configure `WATCHDOG_INTERVAL`, `WATCHDOG_MAX_RESTARTS`, `WATCHDOG_WINDOW`, and `WATCHDOG_BACKOFF` using integer values.

**Important:** This detects an unexpected stop only while the watchdog itself is running. It cannot distinguish an intentional stop issued from another terminal. Do not use it alongside systemd restart supervision, and do not stop the server externally without stopping the watchdog first. Use a dedicated service manager for production supervision. Do not run multiple watchdog instances for the same server.

## Scheduled backups
`bash scripts/mc-backup-cron.sh alpha 4 0` prints a cron line for 04:00 daily. Review it and add it to the appropriate user's crontab yourself. The named server must have a distinct configuration in `servers/`. The generator does not modify system configuration.

## Tests
```bash
bash -n scripts/mc-players.sh scripts/mc-watchdog.sh scripts/mc-backup-cron.sh
bash tests/test_mc_players.sh
bash tests/test_mc_fleet.sh
```

These features are not yet a full player UI, automated backup scheduler UI, or robust crash recovery system.
