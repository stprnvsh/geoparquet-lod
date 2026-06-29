// Native polyline-simplification backends for GeoParquet-LOD.
//
// Reumann–Witkam, Opheim, Lang and Douglas–Peucker are taken verbatim from psimpl (the
// canonical C++ reference, MPL-1.1, vendored in ./vendor/psimpl.h) — we do not re-port them.
// Zhao–Saalfeld has no permissive, tested implementation in any ecosystem, so it is a
// clean-room sleeve-fitting implementation per Zhao & Saalfeld (AutoCarto 13, 1997); its
// defining corridor property (every dropped vertex within `tol` of the kept chord) is asserted
// in the test suite.
//
// Every function takes an (n,2) float64 array and returns the *kept vertex indices* (int64,
// always including endpoints).  Returning indices — not coordinates — lets the Python caller
// preserve any Z dimension and rebuild the exact shapely geometry.  psimpl copies kept vertices
// verbatim, so indices are recovered by an in-order exact match against the input.

#include <pybind11/pybind11.h>
#include <pybind11/numpy.h>

#include <algorithm>
#include <cmath>
#include <iterator>
#include <vector>

#include "vendor/psimpl.h"

namespace py = pybind11;
using Arr = py::array_t<double, py::array::c_style | py::array::forcecast>;

static const double* xy(Arr& a, size_t& n) {
    auto b = a.request();
    if (b.ndim != 2 || b.shape[1] != 2)
        throw std::runtime_error("simplify backend expects an (n,2) float64 array");
    n = static_cast<size_t>(b.shape[0]);
    return static_cast<const double*>(b.ptr);
}

static py::array_t<int64_t> to_np(const std::vector<int64_t>& v) {
    py::array_t<int64_t> out(static_cast<py::ssize_t>(v.size()));
    std::copy(v.begin(), v.end(), out.mutable_data());
    return out;
}

static py::array_t<int64_t> all_indices(size_t n) {
    std::vector<int64_t> v(n);
    for (size_t i = 0; i < n; ++i) v[i] = static_cast<int64_t>(i);
    return to_np(v);
}

// psimpl writes a flat subsequence of kept vertices; map it back to original indices.
static py::array_t<int64_t> recover(const double* in, size_t n, const std::vector<double>& out) {
    std::vector<int64_t> idx;
    idx.reserve(out.size() / 2);
    size_t i = 0;
    for (size_t k = 0; k + 1 < out.size(); k += 2) {
        while (i < n && !(in[2 * i] == out[k] && in[2 * i + 1] == out[k + 1])) ++i;
        if (i < n) { idx.push_back(static_cast<int64_t>(i)); ++i; }
    }
    return to_np(idx);
}

static py::array_t<int64_t> reumann_witkam(Arr a, double tol) {
    size_t n; const double* in = xy(a, n);
    if (n < 3) return all_indices(n);
    std::vector<double> out; out.reserve(2 * n);
    psimpl::simplify_reumann_witkam<2>(in, in + 2 * n, tol, std::back_inserter(out));
    return recover(in, n, out);
}

static py::array_t<int64_t> opheim(Arr a, double min_tol, double max_tol) {
    size_t n; const double* in = xy(a, n);
    if (n < 3) return all_indices(n);
    std::vector<double> out; out.reserve(2 * n);
    psimpl::simplify_opheim<2>(in, in + 2 * n, min_tol, max_tol, std::back_inserter(out));
    return recover(in, n, out);
}

static py::array_t<int64_t> lang(Arr a, double tol, unsigned look_ahead) {
    size_t n; const double* in = xy(a, n);
    if (n < 3) return all_indices(n);
    std::vector<double> out; out.reserve(2 * n);
    psimpl::simplify_lang<2>(in, in + 2 * n, tol, look_ahead, std::back_inserter(out));
    return recover(in, n, out);
}

static py::array_t<int64_t> douglas_peucker(Arr a, double tol) {
    size_t n; const double* in = xy(a, n);
    if (n < 3) return all_indices(n);
    std::vector<double> out; out.reserve(2 * n);
    psimpl::simplify_douglas_peucker<2>(in, in + 2 * n, tol, std::back_inserter(out));
    return recover(in, n, out);
}

// --- Zhao–Saalfeld sleeve-fitting (clean-room, AutoCarto 13, 1997) --------------------------
// Greedily extend a run from anchor A while a single ray from A keeps every visited vertex
// within `tol` perpendicular distance.  Each vertex p (offset v, |v|=d) admits the wedge of
// ray directions within angle asin(tol/d) of v; the feasible cone is their running intersection.
// A vertex may become the chord endpoint only if its own direction is still inside that cone —
// then the chord A→endpoint is within `tol` of every dropped vertex (the sleeve property).
// The cone is tracked by its two boundary unit vectors and updated with CROSS-PRODUCT orientation
// tests (no angles), so it is robust across the ±π discontinuity that breaks an interval cone.
static inline double cross2(double ax, double ay, double bx, double by) { return ax * by - ay * bx; }

static py::array_t<int64_t> zhao_saalfeld(Arr a, double tol) {
    size_t n; const double* in = xy(a, n);
    if (n < 3) return all_indices(n);
    std::vector<int64_t> keep{0};
    size_t A = 0;
    while (A < n - 1) {
        const double ax = in[2 * A], ay = in[2 * A + 1];
        double cwx = 0, cwy = 0, ccwx = 0, ccwy = 0;   // cone boundary unit vectors (cw, ccw)
        bool constrained = false;
        size_t last = A + 1;
        for (size_t j = A + 1; j < n; ++j) {
            const double vx = in[2 * j] - ax, vy = in[2 * j + 1] - ay;
            const double d = std::hypot(vx, vy);
            if (d <= tol) {
                // Within tol of the anchor: it passes through any chord from A, so it never cuts
                // the run and never narrows the cone — but it may only be the endpoint while no
                // real (far) vertex has been admitted, else it would strand that far vertex.
                if (!constrained) last = j;
                continue;
            }
            const double ux = vx / d, uy = vy / d;
            const double al = std::asin(std::min(1.0, tol / d)), ca = std::cos(al), sa = std::sin(al);
            const double wcwx = ux * ca + uy * sa, wcwy = -ux * sa + uy * ca;   // rotate u by -al
            const double wccwx = ux * ca - uy * sa, wccwy = ux * sa + uy * ca;  // rotate u by +al
            if (!constrained) {
                cwx = wcwx; cwy = wcwy; ccwx = wccwx; ccwy = wccwy;
                constrained = true; last = j;
            } else if (cross2(cwx, cwy, ux, uy) >= 0 && cross2(ux, uy, ccwx, ccwy) >= 0) {
                last = j;                                    // chord A→j feasible for all priors
                if (cross2(cwx, cwy, wcwx, wcwy) > 0) { cwx = wcwx; cwy = wcwy; }   // tighten cw
                if (cross2(wccwx, wccwy, ccwx, ccwy) > 0) { ccwx = wccwx; ccwy = wccwy; }  // tighten ccw
            } else {
                break;                                       // chord would leave the sleeve → cut
            }
        }
        keep.push_back(static_cast<int64_t>(last));
        A = last;
    }
    if (keep.back() != static_cast<int64_t>(n - 1)) keep.push_back(static_cast<int64_t>(n - 1));
    return to_np(keep);
}

PYBIND11_MODULE(_simplify, m) {
    m.doc() = "Native line-simplification backends (psimpl C++ reference + Zhao–Saalfeld sleeve). "
              "Each returns kept vertex indices for an (n,2) float64 array.";
    m.def("reumann_witkam", &reumann_witkam, py::arg("xy"), py::arg("tol"));
    m.def("opheim", &opheim, py::arg("xy"), py::arg("min_tol"), py::arg("max_tol"));
    m.def("lang", &lang, py::arg("xy"), py::arg("tol"), py::arg("look_ahead"));
    m.def("douglas_peucker", &douglas_peucker, py::arg("xy"), py::arg("tol"));
    m.def("zhao_saalfeld", &zhao_saalfeld, py::arg("xy"), py::arg("tol"));
    m.attr("psimpl_license") = "MPL-1.1 (vendored psimpl.h)";
}
