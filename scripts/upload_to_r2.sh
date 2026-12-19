#!/usr/bin/env bash
# Upload a local file to the private Cloudflare R2 bucket.
#
# Usage:
#   scripts/upload_to_r2.sh <local_file> [key_prefix]
#
# Example:
#   scripts/upload_to_r2.sh data/raw/KuaiRand-1K.zip kuairand/raw
#
# Reads credentials from .env in the project root. Never prints the secret.
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <local_file> [key_prefix]" >&2
  exit 1
fi

LOCAL_FILE="$1"
KEY_PREFIX="${2:-}"

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${PROJECT_ROOT}/.env"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Missing ${ENV_FILE}. Copy .env.example to .env and fill it in." >&2
  exit 1
fi

if [[ ! -f "$LOCAL_FILE" ]]; then
  echo "File not found: ${LOCAL_FILE}" >&2
  exit 1
fi

# Load variables from .env without echoing them.
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

: "${R2_ACCOUNT_ID:?R2_ACCOUNT_ID is not set in .env}"
: "${R2_BUCKET_RAW:?R2_BUCKET_RAW is not set in .env}"
: "${R2_ACCESS_KEY_ID:?R2_ACCESS_KEY_ID is not set in .env}"
: "${R2_SECRET_ACCESS_KEY:?R2_SECRET_ACCESS_KEY is not set in .env}"

ENDPOINT="https://${R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
FILE_NAME="$(basename "$LOCAL_FILE")"
if [[ -n "$KEY_PREFIX" ]]; then
  OBJECT_KEY="${KEY_PREFIX%/}/${FILE_NAME}"
else
  OBJECT_KEY="${FILE_NAME}"
fi
DEST="s3://${R2_BUCKET_RAW}/${OBJECT_KEY}"

# R2 uses region "auto". The credentials are passed through the environment only.
# AWS CLI 2.23+ adds default PutObject checksum headers that R2 rejects as
# SignatureDoesNotMatch. Use the low-level put-object call and request checksums
# only when the service requires them. Single PutObject supports objects up to 5 GB.
AWS_ACCESS_KEY_ID="$R2_ACCESS_KEY_ID" \
AWS_SECRET_ACCESS_KEY="$R2_SECRET_ACCESS_KEY" \
AWS_DEFAULT_REGION="auto" \
AWS_REQUEST_CHECKSUM_CALCULATION="when_required" \
AWS_RESPONSE_CHECKSUM_VALIDATION="when_required" \
aws s3api put-object \
  --bucket "$R2_BUCKET_RAW" \
  --key "$OBJECT_KEY" \
  --body "$LOCAL_FILE" \
  --endpoint-url "$ENDPOINT" \
  >/dev/null

echo "Uploaded to ${DEST}"
