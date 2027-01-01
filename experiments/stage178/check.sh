#!/bin/bash
# Host-side acceptance harness. Each actual bench runs in a fresh mount namespace.
set -euo pipefail
if [[ $# != 2 || ($2 != interpreter && $2 != orc) ]]; then
    echo 'usage: bash experiments/stage178/check.sh /path/to/xumi interpreter|orc' >&2
    exit 2
fi
python3 -B experiments/stage178/check.py "$1" "$2"
python3 -B experiments/stage178/domains/check.py "$1" "$2"
