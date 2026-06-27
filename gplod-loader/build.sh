#!/usr/bin/env bash
# Build both WASM targets (browser + node).  Requires Rust + wasm-pack + wasm32 target.
set -euo pipefail
cd "$(dirname "$0")/crate"
echo "▶ building web target (pkg-web)…"
wasm-pack build --target web --out-dir pkg-web --release
echo "▶ building nodejs target (pkg-node)…"
wasm-pack build --target nodejs --out-dir pkg-node --release
echo "✅ built crate/pkg-web and crate/pkg-node"
