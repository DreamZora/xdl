set -eu
cp Trial.veryl Veryl.toml "$1"
cd "$1"
RAYON_NUM_THREADS=2 "$TOOLS/veryl/bin/veryl" build
