# Vendored third-party sources

## psimpl.h
- **Project:** psimpl — generic n-dimensional polyline simplification
- **Author:** Elmar de Koning
- **Upstream:** https://psimpl.sourceforge.net/  (mirror used: github.com/CentroEPiaggio/footstep_planner)
- **License:** Mozilla Public License 1.1 (MPL-1.1) — see the license header inside `psimpl.h`.
- **Used for:** the `reumann_witkam`, `opheim`, `lang` and `douglas_peucker` backends — the
  canonical reference implementations, called unmodified from `../gplod_simplify.cpp`.

psimpl is the de-facto reference for the Reumann–Witkam / Opheim / Lang family; it carries no
automated test suite, so `tests/test_simplify.py` pins regression vectors and invariants we own.

The `zhao_saalfeld` backend is **not** from psimpl (psimpl has no Visvalingam–Whyatt or
Zhao–Saalfeld). No permissive, tested implementation of Zhao–Saalfeld exists in any ecosystem,
so it is a clean-room implementation of the sleeve-fitting algorithm (Zhao & Saalfeld,
AutoCarto 13, 1997) in `../gplod_simplify.cpp`, validated against its defining sleeve property.
