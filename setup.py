"""Build the native simplification extensions (project metadata lives in pyproject.toml).

Two optional native engines, each registered only if it builds & imports (§8.4):
  * `geoparquet_lod._simplify`    — C++ (pybind11): psimpl reference + Zhao–Saalfeld sleeve.
  * `geoparquet_lod._simplify_rs` — Rust (pyo3): the `geo` crate (RDP, Visvalingam–Whyatt).

Either may be skipped if its toolchain (a C++ compiler / a Rust toolchain) or its build helper
(pybind11 / setuptools-rust) is absent; the pure-Python package still installs and reports those
engines as unavailable.
"""
from setuptools import setup

ext_modules, cmdclass, rust_extensions = [], {}, []

try:
    from pybind11.setup_helpers import Pybind11Extension, build_ext

    ext_modules = [
        Pybind11Extension(
            "geoparquet_lod._simplify",
            ["geoparquet_lod/_csrc/gplod_simplify.cpp"],
            include_dirs=["geoparquet_lod/_csrc"],
            cxx_std=14,
        )
    ]
    cmdclass = {"build_ext": build_ext}
except ImportError:  # pybind11 unavailable — skip the C++ engine
    pass

try:
    from setuptools_rust import Binding, RustExtension

    rust_extensions = [
        RustExtension(
            "geoparquet_lod._simplify_rs",
            "geoparquet_lod/_rs/Cargo.toml",
            binding=Binding.PyO3,
            optional=True,  # a missing Rust toolchain must not fail the whole install
        )
    ]
except ImportError:  # setuptools-rust unavailable — skip the Rust engine
    pass

setup(ext_modules=ext_modules, cmdclass=cmdclass, rust_extensions=rust_extensions)
