FROM eclipse-temurin:21-jre-jammy
RUN apt-get update && apt-get install -y --no-install-recommends bash python3 screen curl ca-certificates tar procps util-linux coreutils findutils && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY scripts/ /app/scripts/
RUN chmod +x /app/scripts/mc-manager.sh /app/scripts/mc-ui.py && useradd -m -u 10001 minecraft && mkdir -p /data/server /data/backups && chown -R minecraft:minecraft /data
USER minecraft
ENV MC_DIR=/data/server BACKUP_DIR=/data/backups UI_HOST=0.0.0.0 UI_PORT=8080
EXPOSE 8080 25565/tcp
CMD ["bash", "/app/scripts/mc-manager.sh", "ui"]
