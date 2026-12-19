#!/usr/bin/env python3
"""Stream a .tar.gz stored in Cloudflare R2 and upload its files back to R2.

Nothing is written to local disk. The archive is read as a stream, each regular
file inside it is uploaded as it is reached, and a manifest with per-file sizes
is written at the end.

Progress is logged to Weights & Biases so it can be checked from a phone.
Set WANDB_API_KEY in .env (from https://wandb.ai/authorize). The script prints
the run URL at start.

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
DEFAULT_WANDB_PROJECT = "simfeed-extract"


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


class ForwardOnlyReader(io.RawIOBase):
    """Exposes a forward-only stream (such as a tar member read from a gzip stream)
    as a readable, non-seekable object. boto3 then uses its streaming upload path
    instead of trying to seek on the stream."""

    def __init__(self, raw) -> None:
        self._raw = raw

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def readinto(self, buffer) -> int:
        chunk = self._raw.read(len(buffer))
        if not chunk:
            return 0
        n = len(chunk)
        buffer[:n] = chunk
        return n


class WandbProgress:
    """Logs extract progress to a W&B run that can be opened on a phone."""

    def __init__(self, env: dict[str, str], config: dict) -> None:
        api_key = env.get("WANDB_API_KEY", "").strip()
        if api_key:
            os.environ["WANDB_API_KEY"] = api_key

        try:
            import wandb
        except ImportError as exc:
            raise RuntimeError(
                "wandb is not installed. Install it with: pip install wandb"
            ) from exc

        if not os.environ.get("WANDB_API_KEY") and not getattr(wandb.api, "api_key", None):
            raise RuntimeError(
                "WANDB_API_KEY is not set. Add it to .env from https://wandb.ai/authorize"
            )

        self._wandb = wandb
        project = env.get("WANDB_PROJECT", "").strip() or DEFAULT_WANDB_PROJECT
        entity = env.get("WANDB_ENTITY", "").strip() or None
        src_name = Path(str(config.get("src_key", "archive"))).name
        self.run = wandb.init(
            project=project,
            entity=entity,
            name=f"extract-{src_name}",
            job_type="extract",
            config=config,
            settings=wandb.Settings(quiet=True),
        )
        self.url = self.run.url
        if self.url:
            print(f"W&B run: {self.url}")
        else:
            print("W&B run started, but no URL is available (offline mode).")

    def log(self, metrics: dict) -> None:
        current_file = metrics.get("current_file")
        payload = {
            "progress_pct": metrics["progress_pct"],
            "bytes_read_mib": metrics["bytes_read"] / 2**20,
            "archive_size_mib": metrics["archive_size"] / 2**20,
            "files_done": metrics["files_done"],
            "elapsed_min": metrics["elapsed_sec"] / 60.0,
            "eta_min": metrics["eta_sec"] / 60.0 if metrics["eta_sec"] is not None else None,
        }
        self.run.log(payload)
        self.run.summary["progress_pct"] = metrics["progress_pct"]
        self.run.summary["files_done"] = metrics["files_done"]
        self.run.summary["elapsed_min"] = payload["elapsed_min"]
        if payload["eta_min"] is not None:
            self.run.summary["eta_min"] = payload["eta_min"]
        if current_file:
            self.run.summary["current_file"] = current_file

    def finish(self, exit_code: int = 0) -> None:
        self.run.finish(exit_code=exit_code)


def extract_stream(
    body,
    archive_size: int,
    upload: Callable[[str, BinaryIO, int], None],
    list_only: bool = False,
    log: Callable[[str], None] = print,
    progress: Callable[[dict], None] | None = None,
) -> list[dict]:
    """Walk a gzip'd tar stream and upload each regular file.

    upload(member_name, fileobj, size) is called once per regular file.
    Returns a manifest list of {name, size} entries.
    """
    counter = CountingReader(body)
    manifest: list[dict] = []
    started = time.time()
    last_report = 0.0
    current_file = ""

    def report(force: bool = False) -> None:
        nonlocal last_report
        now = time.time()
        if not force and now - last_report <= 2:
            return
        last_report = now
        pct = 100.0 * counter.bytes_read / archive_size if archive_size else 0.0
        elapsed = now - started
        eta = None
        if counter.bytes_read > 0 and archive_size > counter.bytes_read and elapsed > 0:
            rate = counter.bytes_read / elapsed
            eta = (archive_size - counter.bytes_read) / rate
        log(
            f"[{pct:5.1f}%] {counter.bytes_read/2**20:,.0f} of "
            f"{archive_size/2**20:,.0f} MiB read | {len(manifest)} files | "
            f"{elapsed/60:.1f} min elapsed"
        )
        if progress is not None:
            progress(
                {
                    "progress_pct": pct,
                    "bytes_read": counter.bytes_read,
                    "archive_size": archive_size,
                    "files_done": len(manifest),
                    "elapsed_sec": elapsed,
                    "eta_sec": eta,
                    "current_file": current_file,
                }
            )

    with tarfile.open(fileobj=io.BufferedReader(counter), mode="r|gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            name = member.name.lstrip("./")
            current_file = name
            if list_only:
                manifest.append({"name": name, "size": member.size})
                report()
                continue
            fileobj = tar.extractfile(member)
            upload(name, fileobj, member.size)
            manifest.append({"name": name, "size": member.size})
            report()

    report(force=True)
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
    parser.add_argument("--no-wandb", action="store_true", help="Disable Weights & Biases progress logging")
    args = parser.parse_args(argv)

    env = {**load_env(PROJECT_ROOT / ".env"), **os.environ}
    for key in ("R2_ACCOUNT_ID", "R2_BUCKET_RAW", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
        if not env.get(key):
            print(f"{key} is not set in .env", file=sys.stderr)
            return 1
    if not args.no_wandb and not env.get("WANDB_API_KEY", "").strip():
        print(
            "WANDB_API_KEY is not set. Add it to .env from https://wandb.ai/authorize",
            file=sys.stderr,
        )
        return 1

    tracker: WandbProgress | None = None
    exit_code = 1
    try:
        client = make_r2_client(env)
        bucket = env["R2_BUCKET_RAW"]
        head = client.head_object(Bucket=bucket, Key=args.src_key)
        archive_size = head["ContentLength"]
        print(f"Source: s3://{bucket}/{args.src_key} ({archive_size/2**20:,.0f} MiB)")

        if not args.no_wandb:
            tracker = WandbProgress(
                env,
                config={
                    "src_key": args.src_key,
                    "dst_prefix": args.dst_prefix,
                    "bucket": bucket,
                    "archive_size": archive_size,
                    "list_only": args.list_only,
                },
            )

        obj = client.get_object(Bucket=bucket, Key=args.src_key)

        def upload(name: str, fileobj, size: int) -> None:
            key = f"{args.dst_prefix.rstrip('/')}/{name}"
            # Tar members come from a forward-only gzip stream, so wrap them as non-seekable.
            stream = io.BufferedReader(ForwardOnlyReader(fileobj))
            client.upload_fileobj(stream, bucket, key)
            # Verify the uploaded size matches the archive entry.
            remote_size = client.head_object(Bucket=bucket, Key=key)["ContentLength"]
            if remote_size != size:
                raise RuntimeError(f"Size mismatch for {key}: archive {size}, R2 {remote_size}")

        manifest = extract_stream(
            obj["Body"],
            archive_size,
            upload,
            list_only=args.list_only,
            progress=None if tracker is None else tracker.log,
        )

        if args.list_only:
            print(json.dumps(manifest, indent=2))
            exit_code = 0
            return 0

        manifest_key = f"{args.dst_prefix.rstrip('/')}/_manifest.json"
        client.put_object(Bucket=bucket, Key=manifest_key, Body=json.dumps(manifest, indent=2).encode())
        print(f"Wrote manifest: s3://{bucket}/{manifest_key} ({len(manifest)} files)")
        if tracker is not None:
            tracker.run.summary["manifest_key"] = manifest_key
            tracker.run.summary["files_done"] = len(manifest)
            tracker.run.summary["progress_pct"] = 100.0
        exit_code = 0
        return 0
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        if tracker is not None:
            tracker.finish(exit_code=exit_code)


if __name__ == "__main__":
    sys.exit(main())
