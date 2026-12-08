#!/bin/sh
set -eu
# Compare the two command bodies with only the session model; no council fan-out.
mkdir -p .omp
printf 'task:\n  maxRecursionDepth: 0\n' > .omp/config.yml
