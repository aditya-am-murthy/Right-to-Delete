#!/usr/bin/env python3
"""Map KuaiRand-1K interaction logs to user_event records (schemas/user_event.avsc).

Each log row is one impression. It yields:
  IMPRESSION  always
  VIEW_END    when play_time_ms > 0 (dwell_ms = play_time_ms)
  LIKE        when is_like = 1
  FOLLOW      when is_follow = 1
  COMMENT     when is_comment = 1
  SHARE       when is_forward = 1
  REPORT      when is_hate = 1 (KuaiRand's "hate" flag, mapped to our closest type)

Source data is read from R2 as a stream. Output is written locally under data/,
which git ignores. Platform is EXTERNAL because the events come from a real app.
Random-exposure rows are flagged with is_random_exposure = true.

Usage:
  scripts/kuairand_to_events.py --source random --out data/events/kuairand
  scripts/kuairand_to_events.py --source standard_4_22 --limit-rows 1000000 --out data/events/kuairand
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_PREFIX = "kuairand/extracted/KuaiRand-1K/data/"
SOURCES = {
    "random": "log_random_4_22_to_5_08_1k.csv",
    "standard_4_08": "log_standard_4_08_to_4_21_1k.csv",
    "standard_4_22": "log_standard_4_22_to_5_08_1k.csv",
}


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


def make_r2_client(env: dict[str, str]):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=f"https://{env['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=env["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=env["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
        config=Config(
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )


def _event_id(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


def rows_to_events(rows, is_random: bool):
    """Yield user_event dicts from KuaiRand log rows (dicts from csv.DictReader)."""
    for r in rows:
        user_id = r["user_id"]
        item_id = r["video_id"]
        occurred_at = int(r["time_ms"])
        session_id = f"{user_id}|{r['date']}"
        base = {
            "occurred_at": occurred_at,
            "ingested_at": occurred_at,
            "user_id": user_id,
            "session_id": session_id,
            "item_id": item_id,
            "creator_id": None,
            "dwell_ms": None,
            "position_in_feed": None,
            "platform": "EXTERNAL",
            "app_version": "unknown",
            "country": None,
            "schema_version": 1,
            "is_random_exposure": is_random,
        }
        # Include the source row number: two rows can share user, video and timestamp.
        key_base = f"{user_id}|{item_id}|{r['date']}|{r['hourmin']}|{occurred_at}|{r.get('_row', '')}"

        yield {**base, "event_id": _event_id(key_base, "IMPRESSION"), "event_type": "IMPRESSION"}

        play = int(r["play_time_ms"] or 0)
        if play > 0:
            yield {**base, "event_id": _event_id(key_base, "VIEW_END"), "event_type": "VIEW_END", "dwell_ms": play}

        flag_map = [
            ("is_like", "LIKE"),
            ("is_follow", "FOLLOW"),
            ("is_comment", "COMMENT"),
            ("is_forward", "SHARE"),
            ("is_hate", "REPORT"),
        ]
        for flag, event_type in flag_map:
            if int(r[flag] or 0) == 1:
                yield {**base, "event_id": _event_id(key_base, event_type), "event_type": event_type}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", choices=sorted(SOURCES), required=True)
    parser.add_argument("--limit-rows", type=int, default=None, help="Stop after this many log rows")
    parser.add_argument("--out", default=str(PROJECT_ROOT / "data" / "events" / "kuairand"))
    args = parser.parse_args(argv)

    env = {**load_env(PROJECT_ROOT / ".env"), **os.environ}
    for key in ("R2_ACCOUNT_ID", "R2_BUCKET_RAW", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
        if not env.get(key):
            print(f"{key} is not set in .env", file=sys.stderr)
            return 1

    client = make_r2_client(env)
    bucket = env["R2_BUCKET_RAW"]
    key = DATA_PREFIX + SOURCES[args.source]
    body = client.get_object(Bucket=bucket, Key=key)["Body"]
    lines = (line.decode("utf-8") for line in body.iter_lines(chunk_size=1 << 20))
    reader = csv.DictReader(lines)

    is_random = args.source == "random"
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"kuairand_{args.source}_events.ndjson.gz"

    rows_in = 0
    events_out = 0
    with gzip.open(out_path, "wt", encoding="utf-8") as out:
        for row in reader:
            rows_in += 1
            row["_row"] = str(rows_in)
            for event in rows_to_events([row], is_random):
                out.write(json.dumps(event, separators=(",", ":")) + "\n")
                events_out += 1
            if args.limit_rows and rows_in >= args.limit_rows:
                break
            if rows_in % 250_000 == 0:
                print(f"{rows_in:,} rows -> {events_out:,} events", flush=True)

    print(f"Done: {rows_in:,} rows -> {events_out:,} events -> {out_path} "
          f"({out_path.stat().st_size / 2**20:.1f} MiB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
