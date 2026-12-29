#!/usr/bin/env python3
"""Extract TPS/MSPT samples from known log patterns; never fabricate ping data."""
import argparse
import json
import re
from pathlib import Path

TPS_RE = re.compile(r"\bTPS(?:\s+from\s+last\s+1m)?\s*[:=]\s*\*?([0-9]+(?:\.[0-9]+)?)", re.I)
MSPT_RE = re.compile(r"\bMSPT\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)", re.I)


def parse_metrics(text):
    result = {"tps": None, "mspt": None, "ping": None, "source": "log", "note": "Metrics are available only if the server logs TPS/MSPT in a supported format. Ping requires a separate player-aware integration."}
    for line in text.splitlines()[-2000:]:
        for key, pattern, maximum in (("tps", TPS_RE, 20.0), ("mspt", MSPT_RE, 100000.0)):
            match = pattern.search(line)
            if match:
                value = float(match.group(1))
                if 0 <= value <= maximum:
                    result[key] = value
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-dir", default="/opt/minecraft/server")
    args = parser.parse_args()
    path = Path(args.server_dir) / "logs" / "latest.log"
    if not path.is_file() or path.is_symlink():
        print(json.dumps(parse_metrics("")))
        return
    with path.open("rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - 256 * 1024))
        text = fh.read().decode("utf-8", errors="replace")
    print(json.dumps(parse_metrics(text)))


if __name__ == "__main__":
    main()
