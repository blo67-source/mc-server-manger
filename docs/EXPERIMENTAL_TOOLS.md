# Experimental plugin and file tools

These are **CLI-only** utilities, not yet integrated with the dashboard. They do not require third-party Python packages.

## Plugins (Paper, Purpur, Folia)
```bash
python3 scripts/mc-plugins.py --server-dir /srv/mc/paper list
python3 scripts/mc-plugins.py --server-dir /srv/mc/paper install /tmp/example.jar
python3 scripts/mc-plugins.py --server-dir /srv/mc/paper disable example.jar
python3 scripts/mc-plugins.py --server-dir /srv/mc/paper enable example.jar.disabled
python3 scripts/mc-plugins.py --server-dir /srv/mc/paper remove example.jar
```

Only local plugin JARs with `plugin.yml` or `paper-plugin.yml` are accepted. No dependency resolution or compatibility guarantees. Plugins are executable third-party code; verify provenance and restart the server after changes. Back up before deleting plugins. Symlinked plugin files/directories are rejected.

## Restricted read-only file browsing
```bash
python3 scripts/mc-files.py --server-dir /srv/mc/paper list
python3 scripts/mc-files.py --server-dir /srv/mc/paper list logs
python3 scripts/mc-files.py --server-dir /srv/mc/paper read logs/latest.log
```

The tool rejects absolute paths, parent traversal, symlinks and some known sensitive filenames. **It is not a security boundary against a malicious local OS user** and is not a complete secret scanner. Only run it under a restricted service account.

## Offline tests
```bash
python3 -m unittest discover -s tests -p 'test_mc_utilities.py' -v
```
