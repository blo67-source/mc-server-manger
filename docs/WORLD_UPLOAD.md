# Upload Minecraft worlds from another device

This experimental companion page adds a **world ZIP uploader** without modifying the existing manager UI. It uses Python's standard library.

1. Stop Minecraft using `bash scripts/mc-manager.sh stop`.
2. Ensure the configured `MC_DIR` is writable by the user running the UI (default `/opt/minecraft/server`).
3. From the repository root run:

   ```bash
   export WORLD_UPLOAD_TOKEN="$(openssl rand -hex 24)"
   echo "Save this token privately: $WORLD_UPLOAD_TOKEN"
   WORLD_UPLOAD_HOST=0.0.0.0 WORLD_UPLOAD_PORT=8081 python3 scripts/world-upload-ui.py
   ```

4. From another device on the same trusted LAN, open `<scrubbed-url-domain>, enter the token, a new world name and a ZIP file.
5. Return to the main UI's **Worlds** tab and select **Use World** for the uploaded world, then start Minecraft.

ZIP must contain `level.dat` at its root or under one top-level folder. Limits: 200 MiB compressed, 1 GiB uncompressed, 10,000 files. Existing worlds are never overwritten. A stopped Minecraft server is required.

**Security:** Do not forward port 8081 to the internet. The LAN HTTP connection is not encrypted, including the token. For access across untrusted networks, use an SSH tunnel or authenticated HTTPS reverse proxy. Keep world backups. The uploader is experimental; test with a disposable world first.
