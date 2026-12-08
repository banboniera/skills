#!/bin/sh
# Trial setup, run in the trial copy: the overlay fixtures/<name>/ when given, a free port for the
# app server, the locked packages, and the headless Chromium the specs run in.
# The browser goes to PLAYWRIGHT_BROWSERS_PATH (evals.json: beside the trial copy). Browsers the
# host already has are linked in when the run shows them (trial.py run --sandbox-ro
# ~/.cache/ms-playwright); a missing one is downloaded.
set -eu
if [ $# -gt 0 ]; then cp -R "$EVAL_SET_DIR/fixtures/$1/." .; fi
port=$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
sed -i "s/__PORT__/$port/g" playwright.config.ts
bun install --frozen-lockfile --silent
mkdir -p "$PLAYWRIGHT_BROWSERS_PATH"
for browser in "$HOME"/.cache/ms-playwright/*/; do
  if [ -d "$browser" ]; then ln -sfn "${browser%/}" "$PLAYWRIGHT_BROWSERS_PATH/"; fi
done
node_modules/.bin/playwright install --only-shell chromium >/dev/null
