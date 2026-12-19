#!/usr/bin/env bash
# Stream a file from a URL into the private R2 bucket without saving it to disk.
# The MD5 is computed on the fly and checked against the expected value.
#
# Usage:
#   scripts/stream_url_to_r2.sh <url> <object_key> <expected_md5> <size_bytes>
#
# Example:
#   scripts/stream_url_to_r2.sh \
#     https://zenodo.org/records/10439422/files/KuaiRand-1K.tar.gz \
#     kuairand/raw/KuaiRand-1K.tar.gz \
#     6b0b9c8222d67fcd4c676218edca3f1f \
#     1135436720
#
# Reads credentials from .env in the project root. Never prints the secret.
set -euo pipefail

if [[ $# -ne 4 ]]; then
  echo "Usage: $0 <url> <object_key> <expected_md5> <size_bytes>" >&2
  exit 1
fi

URL="$1"
OBJECT_KEY="$2"
EXPECTED_MD5="$3"
SIZE_BYTES="$4"

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${PROJECT_ROOT}/.env"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Missing ${ENV_FILE}. Copy .env.example to .env and fill it in." >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

: "${R2_ACCOUNT_ID:?R2_ACCOUNT_ID is not set in .env}"
: "${R2_BUCKET_RAW:?R2_BUCKET_RAW is not set in .env}"
: "${R2_ACCESS_KEY_ID:?R2_ACCESS_KEY_ID is not set in .env}"
: "${R2_SECRET_ACCESS_KEY:?R2_SECRET_ACCESS_KEY is not set in .env}"

ENDPOINT="https://${R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
MD5_FILE="$(mktemp)"
trap 'rm -f "$MD5_FILE"' EXIT

# Stream: download -> hash (tee) -> upload to R2. Nothing is written to disk.
# Checksum headers are set to "when_required" because AWS CLI 2.23+ adds defaults that R2 rejects.
# Progress: uses pv (bar, speed, ETA) if installed; otherwise curl's own progress bar.
if command -v pv >/dev/null 2>&1; then
  PROGRESS_CMD=(pv -s "$SIZE_BYTES")
  CURL_PROGRESS=(--silent --show-error)
else
  PROGRESS_CMD=(cat)
  CURL_PROGRESS=(--progress-bar)
fi

curl -fL "${CURL_PROGRESS[@]}" --retry 3 --retry-delay 5 "$URL" \
  | "${PROGRESS_CMD[@]}" \
  | tee >(md5 -q > "$MD5_FILE") \
  | AWS_ACCESS_KEY_ID="$R2_ACCESS_KEY_ID" \
    AWS_SECRET_ACCESS_KEY="$R2_SECRET_ACCESS_KEY" \
    AWS_DEFAULT_REGION="auto" \
    AWS_REQUEST_CHECKSUM_CALCULATION="when_required" \
    AWS_RESPONSE_CHECKSUM_VALIDATION="when_required" \
    aws s3 cp - "s3://${R2_BUCKET_RAW}/${OBJECT_KEY}" \
      --endpoint-url "$ENDPOINT" \
      --expected-size "$SIZE_BYTES"

# Wait for the hashing process to finish writing the digest.
wait

ACTUAL_MD5="$(cat "$MD5_FILE")"
if [[ "$ACTUAL_MD5" != "$EXPECTED_MD5" ]]; then
  echo "MD5 mismatch: expected ${EXPECTED_MD5}, got ${ACTUAL_MD5}." >&2
  echo "The object was uploaded to s3://${R2_BUCKET_RAW}/${OBJECT_KEY}. Delete it and retry." >&2
  exit 2
fi

echo "Verified MD5 ${ACTUAL_MD5}"
echo "Uploaded to s3://${R2_BUCKET_RAW}/${OBJECT_KEY}"
