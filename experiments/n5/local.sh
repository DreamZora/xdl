#!/bin/sh
# Optional local setup for the tested Linux x86-64 environment.
set -eu
cd "$(dirname "$0")/../.."
base="$PWD/target/n5"
mkdir -p "$base/tmp" "$base/tools"
export TMPDIR="$base/tmp"

download_n5_file() {
    if [ ! -e "$base/$1" ]; then
        curl -fLSs "$2" -o "$base/tmp/$1"
        printf '%s  %s\n' "$3" "$base/tmp/$1" | sha256sum -c -
        mv "$base/tmp/$1" "$base/$1"
    fi
    printf '%s  %s\n' "$3" "$base/$1" | sha256sum -c -
}

revision=1a65f1f5b48268accaa47c95f95c2601918be095
download_n5_file hw.tgz "https://codeload.github.com/nvdla/hw/tar.gz/$revision" \
    aea2f7ebe2c8862be30ab214b94376547d354f019fb5449684b738e757d1bb13
download_n5_file verilator.deb \
    https://deb.debian.org/debian/pool/main/v/verilator/verilator_5.048-1_amd64.deb \
    e387099b34343ee76d3322e3cc86b3059d65c716e1d3fb2469fc366d52f9b596
pool=https://archive.ubuntu.com/ubuntu/pool
download_n5_file libxml-simple-perl.deb \
    "$pool/universe/libx/libxml-simple-perl/libxml-simple-perl_2.25-2_all.deb" \
    bb35ef6cea41956acbbbbb5c0c6b8d1be3304f0c07f737cf2fe6fa3d4232046b
download_n5_file libyaml-perl.deb \
    "$pool/universe/liby/libyaml-perl/libyaml-perl_1.31-1_all.deb" \
    15e2d113a4018b2aff2e9c629dca4750e50633fc297f7fa0fe5b50e99c61e383
download_n5_file libcapture-tiny-perl.deb \
    "$pool/main/libc/libcapture-tiny-perl/libcapture-tiny-perl_0.50-1_all.deb" \
    f63593fccb6f63d6ebdec4f71bf90b5d735ec3bbd91790e95731b076d7d4fa58
for name in verilator libxml-simple-perl libyaml-perl libcapture-tiny-perl; do
    dpkg-deb -x "$base/$name.deb" "$base/tools"
done
if [ ! -e "$base/tools/usr/bin/python" ]; then
    ln -s "$(command -v python3)" "$base/tools/usr/bin/python"
fi
