#!/bin/sh
# Invoke once per draft from the repository root; never overwrite a submission.
set -eu
case "$1" in
    direct) extra= ;;
    reuse) extra='--library-root experiments/stage95/range/lib' ;;
    *) exit 2 ;;
esac
case "$2" in first|final) ;; *) exit 2 ;; esac
dir=target/stage95/hold/edit/$1
draft=$dir/$2.xum
set -C
{
    date -u '+%FT%TZ'
    for width in 5 17 67 128; do
        status=0
        target/release/xumi "$draft" $extra -P W=$width --emit ir -o /dev/null 2>&1 || status=$?
        echo "W=$width exit=$status"
    done
} > "$dir/$2.log"
cat "$dir/$2.log"
