#!/usr/bin/env bash
# Ubuntu 26.04 x86-64, in an ephemeral GitHub Actions runner.
set -euo pipefail
family=$1
scope=${SCOPE:-tools}
packages=(build-essential cmake ninja-build bubblewrap tcl8.6 time jq iverilog=12.0-3
          yosys=0.52-2 yosys-abc=0.52-2)
if [[ $scope != native ]]; then
    packages+=(libeigen3-dev libboost-iostreams-dev)
fi
case $family in
    ice40)
        if [[ $scope != native ]]; then
            packages+=(libboost-filesystem-dev libboost-program-options-dev libboost-thread-dev nextpnr-ice40-chipdb=0.9-3)
        fi
        packages+=(fpga-icestorm=0~20250207git7fbf8c0+dfsg1-1build1
                   fpga-icestorm-chipdb=0~20250207git7fbf8c0+dfsg1-1build1)
        ;;
    gatemate) packages+=(nlohmann-json3-dev libboost-program-options-dev) ;;
    *) echo "Unknown target family: $family" >&2; exit 2 ;;
esac
if [[ $scope != native && $scope != 183 ]]; then
    sudo apt-get update -q
fi
sudo apt-get install -y --no-install-recommends "${packages[@]}"
dpkg-query -W "${packages[@]%%=*}" > "$RUNNER_TEMP/evidence/packages.tsv"

# Icarus 12 looks up this relative path in the isolated stage 154 harness
# when the installed /usr/lib/... path is not visible inside the sandbox.
ivl=/usr/lib/x86_64-linux-gnu/ivl
test -x "$ivl/ivl"
if [[ ! -e /usr/x86_64-linux-gnu/ivl ]]; then
    sudo mkdir -p /usr/x86_64-linux-gnu
    sudo ln -s "$ivl" /usr/x86_64-linux-gnu/ivl
fi
test "$ivl" -ef /usr/x86_64-linux-gnu/ivl
if [[ $family == ice40 && $scope != native ]]; then
    python3 -B - <<'PY'
from extensions.ice40.product.nextpnr import library

library.pinned("/usr/share/nextpnr/ice40/chipdb-5k.bin", library.CHIP)
library.pinned("/usr/share/fpga-icestorm/chipdb/timings_up5k.txt", library.TIMING)
PY
    for part in 1k 5k 8k; do
        test -s "/usr/share/nextpnr/ice40/chipdb-$part.bin"
    done
fi
test -s "/usr/share/yosys/$family/cells_sim.v"
