#!/usr/bin/env bash
# Only needed on a new machine. The live panel serves prebuilt, local assets.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .runtime/tools
npm install --prefix .runtime/tools --ignore-scripts --no-audit --no-fund playwright-core@1.56.1
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.runtime/tools/browsers"
.runtime/tools/node_modules/.bin/playwright-core install chromium --only-shell
browser=$(find "$PLAYWRIGHT_BROWSERS_PATH" -type f \( -name headless_shell -o -name chrome-headless-shell \) | head -1)
test -x "$browser"
ln -sf "$browser" .runtime/tools/chromium
