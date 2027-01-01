#!/usr/bin/env bash
# Run after the tree-only comparison. The new pack also excludes all designs.
set -euo pipefail
bash experiments/stage187/gm/package.sh "${2:?data root}" --sampled
python3 -B -m experiments.stage187.gm.counter "$@"
