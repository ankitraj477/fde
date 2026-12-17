"""Replay events.jsonl against the running API in file order.

Each line wraps {"feed": "...", "event": {...}}.
Only the inner "event" object is sent to POST /events, authenticated with
the Bearer token matching the feed label. Expected HTTP 409 conflicts are
logged and replay continues.
"""

import argparse
import json
import os
from pathlib import Path
import sys

import httpx


def load_env_file(env_path: Path) -> None:
    """Load key=value pairs from .env if not already set in the process environment."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        cleaned_val = value.strip()
        if len(cleaned_val) >= 2 and cleaned_val[0] == cleaned_val[-1] and cleaned_val[0] in ('"', "'"):
            cleaned_val = cleaned_val[1:-1]
        os.environ.setdefault(key.strip(), cleaned_val)


def replay(events_file: Path, base_url: str) -> int:
    feed_tokens = {
        "alder_feed": os.environ.get("ALDER_FEED_TOKEN", ""),
        "birch_feed": os.environ.get("BIRCH_FEED_TOKEN", ""),
    }

    missing = [name for name, tok in feed_tokens.items() if not tok]
    if missing:
        print(f"Missing feed token environment variables for: {', '.join(missing)}", file=sys.stderr)
        return 1

    lines = events_file.read_text(encoding="utf-8").splitlines()
    unexpected_errors = 0

    with httpx.Client(base_url=base_url, timeout=15.0) as client:
        for line_number, raw_line in enumerate(lines, start=1):
            if not raw_line.strip():
                continue

            record = json.loads(raw_line)
            feed_label = record["feed"]
            event_payload = record["event"]

            token = feed_tokens.get(feed_label)
            if not token:
                print(f"Line {line_number}: unknown feed '{feed_label}'", file=sys.stderr)
                unexpected_errors += 1
                continue

            response = client.post(
                "/events",
                json=event_payload,
                headers={"Authorization": f"Bearer {token}"},
            )

            event_id = event_payload.get("event_id")
            if response.status_code == 409:
                detail = response.json().get("detail", "Conflict")
                print(f"Line {line_number} [{feed_label} {event_id}] -> HTTP 409 (expected conflict): {detail}")
            elif 200 <= response.status_code < 300:
                body = response.json()
                print(f"Line {line_number} [{feed_label} {event_id}] -> HTTP {response.status_code} ({body['status']})")
            else:
                print(
                    f"Line {line_number} [{feed_label} {event_id}] -> UNEXPECTED HTTP {response.status_code}: {response.text}",
                    file=sys.stderr,
                )
                unexpected_errors += 1

    return 1 if unexpected_errors else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay events.jsonl into POST /events.")
    parser.add_argument("--file", type=Path, default=Path("events.jsonl"))
    parser.add_argument("--base-url", type=str, default=None)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    args = parser.parse_args()

    load_env_file(args.env_file)
    base_url = args.base_url or os.environ.get("API_BASE_URL", "http://localhost:8000")
    raise SystemExit(replay(args.file, base_url))


if __name__ == "__main__":
    main()
