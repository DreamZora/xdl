#!/bin/sh
# From the repository root, use the pinned release scripts in fresh clones.
set -eu
if [ "$#" -ne 3 ]; then
    echo "usage: sh $0 REVISION STAGE72_DIST NEW_DIRECTORY" >&2
    exit 2
fi
rev=$(git rev-parse --verify --end-of-options "$1^{commit}")
dist=$(cd "$2" && pwd)
mkdir "$3"
base=$(cd "$3" && pwd)
for name in rc-src installed; do
    git clone --local --no-hardlinks --quiet --no-checkout . "$base/$name"
    git -C "$base/$name" checkout --quiet --detach "$rev"
    test -z "$(git -C "$base/$name" status --porcelain)"
done
(
    cd "$base/rc-src"
    export CARGO_TARGET_DIR="$base/rc-cache"
    sh experiments/stage51/rebuild.sh > "$base/rc.log" 2>&1
)
work=$(head -1 "$base/rc.log")
cmp "$work/xdl-linux-x86_64.tar.gz" "$dist/trial.tar.gz"
(
    cd "$base/installed"
    unset CARGO_TARGET_DIR
    mkdir -p target/release
    cp "$dist/kit/xdl" target/release/xdl
    python3 -m experiments.stage34 --compiler "$dist/kit/xdl" --jobs 6 > "$base/installed.log" 2>&1
    cmp "$dist/kit/xdl" target/release/xdl
    test -z "$(git status --porcelain)"
)
python3 -m experiments.stage77matrix --repo "$base/rc-src" --cache "$base/rc-cache" \
    --log "$base/rc.log" --installed-log "$base/installed.log" --dist "$dist" > "$base/results.json"
echo "Verified $rev. Report in $base/results.json"
