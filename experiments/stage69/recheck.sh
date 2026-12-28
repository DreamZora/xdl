#!/bin/sh
# Independent rebuild of the old and new SG13G2 packages. No physical hardware needed.
set -eu
: "${XDL_LIBERTY:?set XDL_LIBERTY to the pinned SG13G2 Liberty directory}"
compiler=${1:-target/release/xdl}
test -x "$compiler"
mkdir -p target
work=${2:-$(mktemp -d "$PWD/target/check69-XXXXXXXX")}
mkdir -p "$work"
echo "$work"
for suite in stage69 stage69multi; do
    python3 -m unittest discover -s "experiments/$suite" -t .
    python3 -m "experiments.$suite" --compiler "$compiler" --liberty "$XDL_LIBERTY" \
        --out "$work/$suite" --compare
done
echo "69 verified. Reports in $work"
