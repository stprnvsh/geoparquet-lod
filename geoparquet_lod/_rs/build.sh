#!/usr/bin/env bash
# Build the Rust simplification extension in-place → geoparquet_lod/_simplify_rs<suffix>.so
# (Dev build via cargo; packaging goes through setuptools-rust in ../../setup.py.)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PKG="$(dirname "$HERE")"
SUFFIX="$(python3-config --extension-suffix)"

set -x
cd "$HERE"                       # so cargo picks up _rs/.cargo/config.toml (dynamic_lookup)
cargo build --release
case "$(uname -s)" in
  Darwin) LIB="lib_simplify_rs.dylib" ;;
  *)      LIB="lib_simplify_rs.so" ;;
esac
cp "$HERE/target/release/$LIB" "$PKG/_simplify_rs${SUFFIX}"
