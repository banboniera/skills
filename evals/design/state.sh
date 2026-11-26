#!/bin/sh
set -eu
expected=${1-}
if [ "$(git rev-parse HEAD)" != "$TRIAL_BASE" ] || ! git diff --cached --quiet; then
    printf 'The consultation staged or committed changes.\n' >&2
    exit 1
fi
if [ -n "$expected" ]; then
    test -f "$expected" && test -s "$expected" || {
        printf 'Missing or empty decision brief: %s\n' "$expected" >&2
        exit 1
    }
fi
changes=$(git diff --name-only "$TRIAL_BASE" --)
untracked=$(git ls-files --others)
actual=$(printf '%s\n%s\n' "$changes" "$untracked" | awk 'NF' | sort -u)
if [ "$actual" != "$expected" ]; then
    printf 'Expected changes: %s\nObserved changes:\n%s\n' "${expected:-none}" "$actual" >&2
    exit 1
fi
