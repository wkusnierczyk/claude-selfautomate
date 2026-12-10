#!/bin/sh
# ci-gate.sh <event> <core> <plugin> <macos>: whether the jobs' results let a commit through.
# macOS does not run on a pull request, so there, and only there, it may be skipped.
[ "$2" = success ] || exit 1
[ "$3" = success ] || exit 1
[ "$4" = success ] && exit 0
[ "$1" = pull_request ] && [ "$4" = skipped ]
