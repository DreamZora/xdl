#!/bin/sh
set -eu
exec "$1" "$2" --events "$3"
