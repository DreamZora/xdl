#!/usr/bin/env bash
# Run from the Xumi checkout after both independent deliveries have finished.
set -euo pipefail
images=$1
work=$2
rev=c9f02d8576042325425824647ab5555b1bc77833
mkdir "$work"
source_tree="$work/.worktrees/upstream/prjxray-${rev:0:8}"
git init --quiet --object-format=sha1 "$source_tree"
git -C "$source_tree" fetch --quiet --no-tags --depth=1 https://github.com/f4pga/prjxray.git "$rev"
git -C "$source_tree" checkout --quiet --detach FETCH_HEAD
test "$(git -C "$source_tree" rev-parse HEAD)" = "$rev"
cmake -S "$(dirname "$0")" -B "$work/build" -G Ninja \
    -DPRJXRAY="$source_tree" -DCMAKE_BUILD_TYPE=Release
cmake --build "$work/build" --target bitread -j 4
python3 -B -m experiments.stage194.targets.xray "$images" "$work" "$rev"
