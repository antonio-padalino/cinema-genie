#!/bin/bash
# Generates the digest and atomically publishes it to a directory served by nginx.
#
# Uses flock so the daily timer and a manual trigger (via trigger_server.py)
# can never run concurrently, regardless of which one starts it.
set -e
cd "$(dirname "$0")"

if [ -f .env ]; then
  set -a
  source .env
  set +a
fi

# --- Configuration ---
# Override by setting CINEMA_GENIE_DEPLOY_PATH in .env or the environment.
DEST="${CINEMA_GENIE_DEPLOY_PATH:-/var/www/html/cinema-genie/now_screening.html}"
DEST_DIR="$(dirname "$DEST")"

exec 200>.deploy.lock
if ! flock -n 200; then
  echo "Deploy already in progress — skipping this run."
  exit 0
fi

if [ ! -d "$DEST_DIR" ]; then
  echo "Error: deploy directory '$DEST_DIR' does not exist." >&2
  echo "Create it (and make sure $(whoami) can write to it), or set CINEMA_GENIE_DEPLOY_PATH to a valid location." >&2
  exit 1
fi
if [ ! -w "$DEST_DIR" ]; then
  echo "Error: no write permission on '$DEST_DIR' for $(whoami)." >&2
  echo "chown/chmod it for this user, or set CINEMA_GENIE_DEPLOY_PATH to a writable location." >&2
  exit 1
fi

venv/bin/python cinema_digest.py

tmp_file="$(mktemp "$DEST_DIR/.now_screening.XXXXXX")"
cp digest_preview.html "$tmp_file"
chmod 644 "$tmp_file"
mv -f "$tmp_file" "$DEST"
echo "Deployed to $DEST"

# Favicon files rarely change — a plain, non-atomic copy is fine here.
cp favicon/*.png favicon/*.ico "$DEST_DIR/"
chmod 644 "$DEST_DIR"/favicon-*.png "$DEST_DIR"/apple-touch-icon.png "$DEST_DIR"/favicon.ico
