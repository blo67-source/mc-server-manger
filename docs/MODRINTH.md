# Experimental Modrinth installer

Install a compatible release from the official Modrinth v2 API:

```bash
python3 scripts/mc-modrinth.py sodium --loader fabric --game-version 1.21.1 --server-dir /srv/minecraft
python3 -m unittest discover -s tests -p 'test_mc_modrinth.py' -v
```

This CLI-only helper filters for the selected loader and game version, rejects client-only releases and unresolved required dependencies, restricts downloads to the Modrinth CDN, limits file size, verifies SHA-512, and refuses to overwrite existing files. It does not automatically install dependencies or guarantee that a mod works on a particular server. Use only server-compatible mods, review their licences, back up before installation, and restart the server afterwards. The user must explicitly provide the server version; it is not autodetected.

API documentation: https://<scrubbed-url-domain>/api/operations/getprojectversions/
