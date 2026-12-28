#!/bin/sh
# Select the checker by running this script in its own checkout, and the
# compiler by the first argument. A fresh local clone preserves Git history.
set -eu
if [ "$#" -ne 2 ]; then
    echo "usage: sh $0 REVISION NEW_DIRECTORY" >&2
    exit 2
fi
rev=$(git rev-parse --verify --end-of-options "$1^{commit}")
mkdir "$2"
d=$(cd "$2" && pwd)
git clone --local --quiet --no-checkout . "$d/src"
git -C "$d/src" checkout --quiet --detach "$rev"
test -z "$(git -C "$d/src" status --porcelain)"
echo "$rev" > "$d/revision"
(
    cd "$d/src"
    cargo build --release --locked --bin xdl -j4 --target-dir "$d/default"
    cargo build --release --locked --bin xdl -j4 --target-dir "$d/orc" --features llvm-orc
    test -z "$(git status --porcelain)"
)
python3 -m experiments.stage18 --revision "$rev" --out "$d/kit.tar.gz" > "$d/receipt.json"
python3 -m experiments.stage51 --revision "$rev" --kit "$d/kit.tar.gz" \
    --compiler "$d/default/release/xdl" --jit "$d/orc/release/xdl" \
    --receipt "$d/receipt.json" --json "$d/report.json" --compare
