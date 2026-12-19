#!/usr/bin/env python3
"""Capture public Bluesky likes and follows from Jetstream into user_event records.

Only likes and follows are kept. Post text and other record content are dropped
at ingestion. Every DID is pseudonymized with HMAC-SHA256 keyed by BSKY_HMAC_KEY
(from .env) before it is written.

Usage:
  scripts/bluesky_capture.py --seconds 3600 [--out data/raw/bluesky]

Output: one gzip'd NDJSON file per run, each line a user_event record
(schemas/user_event.avsc). Output stays local under data/, which git ignores.
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import hmac
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
JETSTREAM = "wss://jetstream2.us-east.bsky.network/subscribe"
COLLECTIONS = ("app.bsky.feed.like", "app.bsky.graph.follow")
RESUME_MARGIN_US = 5_000_000  # re-read 5 s on reconnect; duplicates are dropped by event_id


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


class Pseudonymizer:
    def __init__(self, key: str) -> None:
        if not key:
            raise RuntimeError("BSKY_HMAC_KEY is not set in .env")
        self._key = key.encode()

    def __call__(self, value: str) -> str:
        return hmac.new(self._key, value.encode(), hashlib.sha256).hexdigest()


def _ms(time_us: int) -> int:
    return time_us // 1000


def to_event(ev: dict, pseudo: Pseudonymizer, ingested_ms: int) -> dict | None:
    """Map one Jetstream commit to a user_event record, or None if not used."""
    if ev.get("kind") != "commit":
        return None
    commit = ev["commit"]
    collection = commit.get("collection")
    operation = commit.get("operation")
    if collection not in COLLECTIONS or operation not in ("create", "delete"):
        return None

    did = ev["did"]
    time_us = ev["time_us"]
    rkey = commit.get("rkey", "")
    user_id = pseudo(did)
    hour = datetime.fromtimestamp(time_us / 1e6, tz=timezone.utc).strftime("%Y-%m-%dT%H")

    if collection == "app.bsky.feed.like":
        event_type = "LIKE" if operation == "create" else "UNLIKE"
        subject = (commit.get("record") or {}).get("subject", {}).get("uri") if operation == "create" else None
        item_id = pseudo(subject) if subject else None
        creator_id = None
    else:
        event_type = "FOLLOW" if operation == "create" else "UNFOLLOW"
        subject_did = (commit.get("record") or {}).get("subject") if operation == "create" else None
        item_id = None
        creator_id = pseudo(subject_did) if subject_did else None

    # Deterministic ID: a replayed message yields the same event_id, so consumers can dedupe.
    event_id = hashlib.sha256(f"{did}|{time_us}|{collection}|{rkey}|{operation}".encode()).hexdigest()[:32]

    return {
        "event_id": event_id,
        "event_type": event_type,
        "occurred_at": _ms(time_us),
        "ingested_at": ingested_ms,
        "user_id": user_id,
        "session_id": pseudo(f"{user_id}|{hour}"),
        "item_id": item_id,
        "creator_id": creator_id,
        "dwell_ms": None,
        "position_in_feed": None,
        "platform": "EXTERNAL",
        "app_version": "jetstream",
        "country": None,
        "schema_version": 1,
    }


async def capture(seconds: int, out_path: Path, pseudo: Pseudonymizer) -> dict:
    import websockets

    stats = {"events": 0, "skipped": 0, "reconnects": 0}
    seen: set[str] = set()
    cursor: int | None = None
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    out_path.parent.mkdir(parents=True, exist_ok=True)

    query = "&".join(f"wantedCollections={c}" for c in COLLECTIONS)
    with gzip.open(out_path, "wt", encoding="utf-8") as out:
        while loop.time() < deadline:
            url = f"{JETSTREAM}?{query}"
            if cursor is not None:
                url += f"&cursor={max(cursor - RESUME_MARGIN_US, 0)}"
            try:
                async with websockets.connect(url, max_size=2**20) as ws:
                    while loop.time() < deadline:
                        try:
                            msg = await asyncio.wait_for(ws.recv(), timeout=deadline - loop.time())
                        except asyncio.TimeoutError:
                            break
                        ev = json.loads(msg)
                        if "time_us" in ev:
                            cursor = ev["time_us"]
                        event = to_event(ev, pseudo, ingested_ms=int(time.time() * 1000))
                        if event is None:
                            stats["skipped"] += 1
                            continue
                        if event["event_id"] in seen:
                            continue
                        seen.add(event["event_id"])
                        out.write(json.dumps(event, separators=(",", ":")) + "\n")
                        stats["events"] += 1
                        if stats["events"] % 50_000 == 0:
                            print(f"{stats['events']:,} events | {int(deadline - loop.time())}s left", flush=True)
            except (websockets.ConnectionClosed, OSError) as exc:
                if loop.time() >= deadline:
                    break
                stats["reconnects"] += 1
                print(f"connection lost ({type(exc).__name__}); reconnecting", flush=True)
                await asyncio.sleep(2)
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seconds", type=int, required=True, help="How long to capture")
    parser.add_argument("--out", default=str(PROJECT_ROOT / "data" / "raw" / "bluesky"))
    args = parser.parse_args(argv)

    env = load_env(PROJECT_ROOT / ".env")
    pseudo = Pseudonymizer(env.get("BSKY_HMAC_KEY", ""))

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = Path(args.out) / f"bluesky_likes_follows_{stamp}_{args.seconds}s.ndjson.gz"
    print(f"Capturing for {args.seconds}s -> {out_path}", flush=True)
    stats = asyncio.run(capture(args.seconds, out_path, pseudo))
    size_mib = out_path.stat().st_size / 2**20
    print(f"Done: {stats['events']:,} events kept, {stats['skipped']:,} other commits skipped, "
          f"{stats['reconnects']} reconnects, {size_mib:.1f} MiB on disk")
    return 0


if __name__ == "__main__":
    sys.exit(main())
