# Source this from bash with: xumi yosys iverilog vvp [ivl_directory].
# Only explicit runtime files, no host /usr tree. The Icarus compiler uses
# /bin/sh for its native preprocessing pipeline.
add_runtime() {
    local lib
    while read -r lib; do
        BWRAP+=(--ro-bind "$lib" "$lib")
    done < <(ldd "$@" | awk '/=> \// {print $3} /[[:space:]]\/.*ld-linux/ {print $1}' | sort -u)
}

native_tools() {
    local xumi=${1:?pass xumi} yosys=${2:?pass yosys} iverilog=${3:?pass iverilog} vvp=${4:?pass vvp}
    local ivl=${5:-"$(dirname "$iverilog")/../lib/x86_64-linux-gnu/ivl"}
    BWRAP=(bwrap --die-with-parent --unshare-all --clearenv --proc /proc --dev /dev --tmpfs /tmp
           --ro-bind "$xumi" /xumi --ro-bind "$yosys" /usr/bin/yosys --ro-bind /bin/sh /bin/sh
           --ro-bind "$iverilog" /usr/bin/iverilog --ro-bind "$vvp" /usr/bin/vvp
           --ro-bind "$ivl" /usr/lib/x86_64-linux-gnu/ivl
           --symlink lib/x86_64-linux-gnu /usr/x86_64-linux-gnu)
    add_runtime "$xumi" "$yosys" /bin/sh "$iverilog" "$vvp" "$ivl"/{ivl,ivlpp,vvp.tgt,system.vpi}
}
native_tools "$@"
