#!/usr/bin/env bash
# The external codec never writes the inputs of an Xumi implementation.
set -euo pipefail
xumi=$1
out=$2
work=$3
revision=665cb3c249458018d34f9edac6fdccd43fe797c4
mkdir "$work"
src="$work/.worktrees/upstream/mistral-${revision:0:8}"
git init --quiet --object-format=sha1 "$src"
git -C "$src" fetch --quiet --no-tags --depth=1 https://github.com/Ravenslofty/mistral.git "$revision"
git -C "$src" checkout --quiet --detach FETCH_HEAD
test "$(git -C "$src" rev-parse HEAD)" = "$revision"
cmake -S "$src" -B "$work/build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DMISTRAL_DONT_INSTALL=ON
# Each database generator reserves 1 GiB before expansion.
cmake --build "$work/build" --target mistral-cv -j 2
python3 -B -m experiments.stage194.targets.cv_options "$xumi" "$out" "$src" "$work/build/mistral-cv/mistral-cv"
