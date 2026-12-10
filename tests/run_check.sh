#!/usr/bin/env bash
# Build the C++ solver and run the acceptance self-check.
# Usage: tests/run_check.sh [extra selfcheck args...]
#   e.g. tests/run_check.sh --base-url http://127.0.0.1:8080
#        tests/run_check.sh --mode cli --keep-temp --out-dir /tmp/solo-manual
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> Building C++ solver library and CLI"
make -C "$ROOT/cpp"

echo "==> Running self-check"
exec python3 "$ROOT/tests/selfcheck.py" "$@"
