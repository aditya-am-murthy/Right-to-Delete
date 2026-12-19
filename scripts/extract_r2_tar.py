#!/usr/bin/env python3
"""Stream a .tar.gz stored in Cloudflare R2 and upload its files back to R2.

Nothing is written to local disk. The archive is read as a stream, each regular
file inside it is uploaded as it is reached, and a manifest with per-file sizes
is written at the end.

Usage:
  scripts/extract_r2_tar.py --src-key kuairand/raw/KuaiRand-1K.tar.gz \
                            --dst-prefix kuairand/extracted/ [--list-only]

Credentials come from .env in the project root. Secrets are never printed.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tarfile
import time
from pathlib import Path
from typing import BinaryIO, Callable

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines from .env without touching os.environ."""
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


class CountingReader(io.RawIOBase):
    """Wraps a stream and counts compressed bytes consumed, for real progress."""

    def __init__(self, raw) -> None:
        self._raw = raw
        self.bytes_read = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        chunk = self._raw.read(len(buffer))
        if not chunk:
            return 0
        n = len(chunk)
        buffer[:n] = chunk
        self.bytes_read += n
        return n


def extract_stream(
    body,
    archive_size: int,
    upload: Callable[[str, BinaryIO, int], None],
    list_only: bool = False,
    log: Callable[[str], None] = print,
) -> list[dict]:
    """Walk a gzip'd tar stream and upload each regular file.

    upload(member_name, fileobj, size) is called once per regular file.
    Returns a manifest list of {name, size} entries.
    """
    counter = CountingReader(body)
    manifest: list[dict] = []
    started = time.time()
    last_report = 0.0

    with tarfile.open(fileobj=io.BufferedReader(counter), mode="r|gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            name = member.name.lstrip("./")
            if list_only:
                manifest.append({"name": name, "size": member.size})
                continue
            fileobj = tar.extractfile(member)
            upload(name, fileobj, member.size)
            manifest.append({"name": name, "size": member.size})

            now = time.time()
            if now - last_report > 2:
                last_report = now
                pct = 100.0 * counter.bytes_read / archive_size if archive_size else 0.0
                elapsed = now - started
                log(
                    f"[{pct:5.1f}%] {counter.bytes_read/2**20:,.0f} of "
                    f"{archive_size/2**20:,.0f} MiB read | {len(manifest)} files | "
                    f"{elapsed/60:.1f} min elapsed"
                )

    log(f"Done: {len(manifest)} files, {counter.bytes_read/2**20:,.0f} MiB read")
    return manifest


def make_r2_client(env: dict[str, str]):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=f"https://{env['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=env["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=env["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
        # Recent boto3 adds checksum headers by default; R2 rejects them.
        config=Config(
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--src-key", required=True, help="Object key of the .tar.gz in R2")
    parser.add_argument("--dst-prefix", required=True, help="Prefix for extracted files, e.g. kuairand/extracted/")
    parser.add_argument("--list-only", action="store_true", help="Read the archive and list files without uploading")
    args = parser.parse_args(argv)

    env = {**load_env(PROJECT_ROOT / ".env"), **os.environ}
    for key in ("R2_ACCOUNT_ID", "R2_BUCKET_RAW", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
        if not env.get(key):
            print(f"{key} is not set in .env", file=sys.stderr)
            return 1

    client = make_r2_client(env)
    bucket = env["R2_BUCKET_RAW"]
    head = client.head_object(Bucket=bucket, Key=args.src_key)
    archive_size = head["ContentLength"]
    print(f"Source: s3://{bucket}/{args.src_key} ({archive_size/2**20:,.0f} MiB)")

    obj = client.get_object(Bucket=bucket, Key=args.src_key)

    def upload(name: str, fileobj, size: int) -> None:
        key = f"{args.dst_prefix.rstrip('/')}/{name}"
        client.upload_fileobj(fileobj, bucket, key)
        # Verify the uploaded size matches the archive entry.
        remote_size = client.head_object(Bucket=bucket, Key=key)["ContentLength"]
        if remote_size != size:
            raise RuntimeError(f"Size mismatch for {key}: archive {size}, R2 {remote_size}")

    manifest = extract_stream(obj["Body"], archive_size, upload, list_only=args.list_only)

    if args.list_only:
        print(json.dumps(manifest, indent=2))
        return 0

    manifest_key = f"{args.dst_prefix.rstrip('/')}/_manifest.json"
    client.put_object(Bucket=bucket, Key=manifest_key, Body=json.dumps(manifest, indent=2).encode())
    print(f"Wrote manifest: s3://{bucket}/{manifest_key} ({len(manifest)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
