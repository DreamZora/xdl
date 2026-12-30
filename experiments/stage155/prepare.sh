#!/bin/sh
# Run from the repository root. Only source files, no binary or cached result.
set -eu
dir=${1:?expected a new output directory}
revision=$(git rev-parse --verify 'refs/tags/legacy_v1.0.1^{commit}')
mkdir "$dir"
mkdir -p "$dir/old/stdlib/std" "$dir/new"
for name in XExtend XNarrow XStored flow numeric; do
    git show "$revision:stdlib/std/$name.xdl" >"$dir/old/stdlib/std/$name.xdl"
done
git show "$revision:experiments/patchkit/examples/std/LimitStage.xdl" >"$dir/old/LimitStage.xdl"
git show "$revision:experiments/patchkit/examples/std/short.jsonl" >"$dir/old/short.jsonl"
cp "$dir/old/short.jsonl" "$dir/new/"
cp -R stdlib "$dir/new/"
cp experiments/stage103/delivery/examples/std/LimitStage.xdl "$dir/new/"
for root in old new; do
    cp experiments/stage155/xdl.toml "$dir/$root/"
done
