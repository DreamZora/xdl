#!/usr/bin/env bash
# Run separately after build.sh. These are optional tools, not compiler inputs.
set -euo pipefail
src=experiments/stage95/signed
dest=target/stage95signed/probe
git archive cedfa971 xdl_tools experiments/range_checks experiments/stage47b experiments/stage50tools |
    tar -x -C "$dest"
patch --batch --fuzz=0 -d "$dest" -p1 <"$src/tools.patch"
(
    cd "$dest"
    python3 -m unittest experiments.range_checks.test_ranges experiments.stage50tools.test_products \
        experiments.stage47b.test_records experiments.stage47b.test_connect
)
PYTHONPATH="$dest" python3 "$src/tools.py"
