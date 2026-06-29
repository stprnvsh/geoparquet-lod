#!/usr/bin/env bash
# Build the native simplification extension in-place → geoparquet_lod/_simplify<suffix>.so
# Reproducible standalone build (a pyproject/setup build backend can wrap this for packaging).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PKG="$(dirname "$HERE")"
SUFFIX="$(python3-config --extension-suffix)"
EXTRA=""
case "$(uname -s)" in Darwin) EXTRA="-undefined dynamic_lookup" ;; esac

set -x
c++ -O3 -Wall -shared -std=c++14 -fPIC $EXTRA \
  $(python3 -m pybind11 --includes) \
  "$HERE/gplod_simplify.cpp" \
  -o "$PKG/_simplify${SUFFIX}"
