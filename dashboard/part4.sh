#!/usr/bin/env bash
set -euo pipefail

if (( $# > 1 )) || [[ -n "${S001_LOG:-}" ]]; then
    exec bash "$(dirname "$0")/pilot.sh" "$@"
fi
exec python3 "$(dirname "$0")/december_report.py" "${1:-part4.md}"
