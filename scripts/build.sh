#!/bin/sh
# Build the browser client. Set MAGNOLIA to the interpreter if it is not on PATH.
set -e
cd "$(dirname "$0")/.."
"${MAGNOLIA:-magnolia}" build --web --entry src/client/main.oak --output web/app.js </dev/null
