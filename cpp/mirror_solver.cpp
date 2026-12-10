// Mirror deformation-plate balancing solver library.
//
// Physical model (all quantities normalized to the unit square [0,1]^2):
//   clamped square plate:  w = 0 and outward normal derivative dw/dn = 0 on
//   all four edges,
//   biharmonic equation:   grad^4 w = q + p.
//   q is the uniform elevation load; each of m in [1,9] axis-aligned square
//   pads of side PAD_SIDE = 0.125 carries a total output force f_k in [-F,F]
//   spread uniformly over the pad area (pressure f_k / PAD_SIDE^2, positive in
//   the same direction as q). Pads lie inside the mirror and do not overlap.
//
// Discretisation: standard 13-point biharmonic finite-difference stencil
//   (center 20; axial neighbours -8; diagonals +2; distance-2 axial +1),
//   h^4 * grad^4 w ~= S w, with clamped boundary conditions imposed by zero
//   boundary nodes and ghost reflection w_{-1}=w_1 (second order). The resulting
//   matrix is symmetric positive definite and is factorised once with a banded
//   Cholesky (bandwidth 2*(N-1)); all load cases are then cheap triangular
//   solves. Memory use is O(N^4?) no: unknowns M=(N-1)^2, band storage
//   O(M*2N) ~ 6 MB at the default N=72, and the hard cap N<=96 keeps the
//   library well under the 32 MiB budget.
//
// Optimisation: linear superposition gives w = q*z_q + sum f_k*z_k. The
//   un-stuck forces are the global solution of the box-constrained least
//   squares problem min ||c + Z f||^2, -F<=f_k<=F, with stuck pads fixed at
//   their locked output and folded into c. With <=9 free variables the global
//   active-set solution is found by enumerating each variable's status
//   (interior / lower bound / upper bound), solving the resulting small
//   equality system and taking the lowest feasible objective.
//
// The library exposes a stable JSON-in/JSON-out C ABI (see mirror_solver.h)
// plus mirror_version(); a small CLI and a Python/ctypes web backend use it.

#include "json_min.h"
#include "mirror_solver.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

namespace mirror {

static constexpr double PAD_SIDE = 0.125;
static constexpr int MAX_PADS = 9;
static constexpr int N_DEFAULT = 72;
static constexpr int N_MIN = 12;
static constexpr int N_MAX = 96;
static constexpr double GEOM_EPS = 1e-9;

struct PadIn {
    double x = 0.5;
    double y = 0.5;
    bool stuck = false;
    double locked = 0.0;
};

struct Request {
    double q = 0.0;
    double F = 100.0;
    double rms_limit = 0.035;
    int grid_N = N_DEFAULT;
    bool validate_only = false;
    bool include_field = true;
    std::vector<PadIn> pads;
};

struct Result {
    bool ok = false;
    std::string error_code;
    std::string error;
    bool accepted = false;
    bool valid = false;
    int grid_N = N_DEFAULT;
    int field_n = 0;
    double rms = 0.0;
    double elapsed_ms = 0.0;
    long long peak_rss_kb = 0;
    std::vector<double> forces;
    std::vector<PadIn> pads;
    std::vector<double> field;
};

static long long peak_rss_kb() {
    std::ifstream f("/proc/self/status");
    std::string line;
    while (std::getline(f, line)) {
        if (line.rfind("VmHWM:", 0) == 0) {
            long long v = 0;
            if (std::sscanf(line.c_str(), "VmHWM: %lld kB", &v) == 1) return v;
        }
    }
    return 0;
}

static mj::Value pad_to_json(const PadIn &p, double force, int idx) {
    mj::Value o = mj::Value::make_obj();
    o.set("index", mj::Value::make_num((double)idx));
    o.set("x", mj::Value::make_num(p.x));
    o.set("y", mj::Value::make_num(p.y));
    o.set("stuck", mj::Value::make_bool(p.stuck));
    o.set("locked_force", p.stuck ? mj::Value::make_num(p.locked) : mj::Value::make_null());
    o.set("force", mj::Value::make_num(force));
    return o;
}

static Result fail(const std::string &code, const std::string &msg, long long rss) {
    Result r;
    r.ok = false;
    r.error_code = code;
    r.error = msg;
    r.peak_rss_kb = rss;
    return r;
}

// ---- JSON request parsing -------------------------------------------------

static bool parse_request(const mj::Value &root, Request &req, Result &err) {
    if (root.type != mj::Value::Obj) {
        err = fail("bad_json", "request must be a JSON object", 0);
        return false;
    }
    if (const mj::Value *v = root.find("q")) req.q = v->as_num(0.0);
    if (const mj::Value *v = root.find("F")) req.F = v->as_num(0.0);
    if (const mj::Value *v = root.find("rms_limit")) req.rms_limit = v->as_num(0.0);
    if (const mj::Value *v = root.find("grid_N")) {
        if (v->type != mj::Value::Num || std::floor(v->num) != v->num) {
            err = fail("invalid_grid", "grid_N must be an integer", 0);
            return false;
        }
        req.grid_N = (int)v->num;
    }
    if (const mj::Value *v = root.find("validate_only")) req.validate_only = v->as_bool(false);
    if (const mj::Value *v = root.find("include_field")) req.include_field = v->as_bool(true);

    const mj::Value *pv = root.find("pads");
    if (!pv || pv->type != mj::Value::Arr) {
        err = fail("invalid_pad_count", "pads must be an array of 1..9 pads", 0);
        return false;
    }
    if (pv->arr.size() < 1 || pv->arr.size() > (size_t)MAX_PADS) {
        err = fail("invalid_pad_count",
                   "number of pads must be between 1 and 9 (got " + std::to_string(pv->arr.size()) + ")", 0);
        return false;
    }
    for (size_t k = 0; k < pv->arr.size(); ++k) {
        const mj::Value &po = pv->arr[k];
        if (po.type != mj::Value::Obj) {
            err = fail("invalid_pad", "pad " + std::to_string(k) + " must be an object", 0);
            return false;
        }
        PadIn p;
        if (const mj::Value *v = po.find("x")) p.x = v->as_num(0.0);
        if (const mj::Value *v = po.find("y")) p.y = v->as_num(0.0);
        if (const mj::Value *v = po.find("stuck")) p.stuck = v->as_bool(false);
        if (const mj::Value *v = po.find("locked")) {
            if (v->type == mj::Value::Num) p.locked = v->num;
            else if (v->type == mj::Value::Null) p.locked = 0.0;
        }
        if (const mj::Value *v = po.find("locked_force")) {
            if (v->type == mj::Value::Num) p.locked = v->num;
        }
        req.pads.push_back(p);
    }
    return true;
}

// ---- Domain validation (single source of truth for CLI / HTTP / ABI) -----

static Result validate(const Request &req) {
    long long rss = peak_rss_kb();
    if (!std::isfinite(req.q)) return fail("invalid_q", "q must be a finite number", rss);
    if (!std::isfinite(req.F) || req.F <= 0.0)
        return fail("invalid_limit", "positive force limit F must be > 0", rss);
    if (!std::isfinite(req.rms_limit) || req.rms_limit <= 0.0)
        return fail("invalid_limit", "RMS upper limit must be > 0", rss);
    if (req.grid_N < N_MIN || req.grid_N > N_MAX)
        return fail("invalid_grid", "grid_N must be in [" + std::to_string(N_MIN) + "," +
                                        std::to_string(N_MAX) + "]", rss);

    const double half = PAD_SIDE / 2.0;
    for (size_t k = 0; k < req.pads.size(); ++k) {
        const PadIn &p = req.pads[k];
        if (!std::isfinite(p.x) || !std::isfinite(p.y))
            return fail("pad_invalid", "pad " + std::to_string(k) + " center must be finite", rss);
        if (p.x < half - GEOM_EPS || p.x > 1.0 - half + GEOM_EPS ||
            p.y < half - GEOM_EPS || p.y > 1.0 - half + GEOM_EPS) {
            return fail("pad_out_of_bounds",
                        "pad " + std::to_string(k) + " center (" + mj::Value::fmt_num(p.x) + "," +
                            mj::Value::fmt_num(p.y) + ") puts the 0.125 square outside [0,1]^2",
                        rss);
        }
        if (p.stuck && (!std::isfinite(p.locked) || std::fabs(p.locked) > req.F + 1e-9)) {
            return fail("invalid_locked_force",
                        "stuck pad " + std::to_string(k) + " locked force must be within [-F,F]", rss);
        }
    }
    for (size_t i = 0; i < req.pads.size(); ++i) {
        for (size_t j = i + 1; j < req.pads.size(); ++j) {
            double dx = std::fabs(req.pads[i].x - req.pads[j].x);
            double dy = std::fabs(req.pads[i].y - req.pads[j].y);
            // Axis-aligned equal squares have positive-area overlap iff both
            // centre separations are strictly smaller than the side length.
            // Edge-touching (equality) is allowed.
            if (dx < PAD_SIDE - GEOM_EPS && dy < PAD_SIDE - GEOM_EPS) {
                return fail("pad_overlap",
                            "pads " + std::to_string(i) + " and " + std::to_string(j) +
                                " overlap (dx=" + mj::Value::fmt_num(dx) + ", dy=" + mj::Value::fmt_num(dy) + ")",
                            rss);
            }
        }
    }
    Result ok;
    ok.ok = true;
    ok.valid = true;
    ok.grid_N = req.grid_N;
    ok.peak_rss_kb = rss;
    return ok;
}

// ---- Tiny dense linear solver for the <=9 variable QP equality systems ----

static bool dense_solve(std::vector<std::vector<double>> A, std::vector<double> b,
                        std::vector<double> &x) {
    int n = (int)A.size();
    for (int col = 0; col < n; ++col) {
        int piv = col;
        for (int r = col + 1; r < n; ++r)
            if (std::fabs(A[r][col]) > std::fabs(A[piv][col])) piv = r;
        if (std::fabs(A[piv][col]) < 1e-14) return false;
        std::swap(A[piv], A[col]);
        std::swap(b[piv], b[col]);
        double d = A[col][col];
        for (int j = col; j < n; ++j) A[col][j] /= d;
        b[col] /= d;
        for (int r = 0; r < n; ++r) {
            if (r == col) continue;
            double factor = A[r][col];
            if (factor == 0.0) continue;
            for (int j = col; j < n; ++j) A[r][j] -= factor * A[col][j];
            b[r] -= factor * b[col];
        }
    }
    x = b;
    return true;
}

// ---- Main solve -----------------------------------------------------------

static Result solve(const Request &req) {
    auto t0 = std::chrono::steady_clock::now();
    Result res = validate(req);
    if (!res.ok) return res;
    res.pads = req.pads;
    if (req.validate_only) {
        res.ok = true;
        res.peak_rss_kb = peak_rss_kb();
        return res;
    }

    const int N = req.grid_N;
    const int n = N - 1;            // interior nodes per axis
    const int M = n * n;
    const double h = 1.0 / (double)N;
    const double h4 = h * h * h * h;
    const int bwidth = 2 * n;       // matrix lower bandwidth (distance-2 axial)
    const int stride = bwidth + 1;

    // Symmetric band storage: band[row*(b+1)+d] = A(row, row-d), d in [0,b].
    std::vector<double> band((size_t)M * stride, 0.0);

    auto ridx = [n](int i, int j) { return (i - 1) * n + (j - 1); };

    static const int ST_DI[13] = {0, 1, -1, 0, 0, 1, 1, -1, -1, 2, -2, 0, 0};
    static const int ST_DJ[13] = {0, 0, 0, 1, -1, 1, -1, 1, -1, 0, 0, 2, -2};
    static const double ST_C[13] = {20.0, -8.0, -8.0, -8.0, -8.0,
                                     2.0, 2.0, 2.0, 2.0,
                                     1.0, 1.0, 1.0, 1.0};

    for (int i = 1; i <= N - 1; ++i) {
        for (int j = 1; j <= N - 1; ++j) {
            int r = ridx(i, j);
            for (int s = 0; s < 13; ++s) {
                int gi = i + ST_DI[s];
                int gj = j + ST_DJ[s];
                double c = ST_C[s];
                if (gi == 0 || gi == N || gj == 0 || gj == N) continue; // w=0 boundary
                int t;
                if (gi == -1 || gi == N + 1 || gj == -1 || gj == N + 1) {
                    t = r; // ghost reflection w_ghost = w_own (clamped derivative)
                } else {
                    t = ridx(gi, gj);
                }
                // Store the symmetric lower-triangle entry once: a
                // contribution from row r to column t stores A(max,min); the
                // reverse stencil direction is processed from the other centre
                // and must not add into the same band slot again.
                if (r < t) continue;
                int a = r; // r >= t here
                int col = t;
                int d = a - col;
                band[(size_t)a * stride + d] += c;
            }
        }
    }

    // Banded Cholesky A = L L^T, in place (SPD verified by successful sqrt).
    for (int i = 0; i < M; ++i) {
        int jstart = std::max(0, i - bwidth);
        for (int j = jstart; j <= i; ++j) {
            int d = i - j;
            double s = band[(size_t)i * stride + d];
            int kmin = std::max(0, i - bwidth);
            for (int k = kmin; k < j; ++k) {
                double lik = band[(size_t)i * stride + (i - k)];
                double ljk = band[(size_t)j * stride + (j - k)];
                s -= lik * ljk;
            }
            if (j == i) {
                if (s <= 0.0 || !std::isfinite(s)) {
                    return fail("solver_error", "discrete plate matrix is not positive definite",
                                peak_rss_kb());
                }
                band[(size_t)i * stride] = std::sqrt(s);
            } else {
                band[(size_t)i * stride + d] = s / band[(size_t)j * stride];
            }
        }
    }

    auto band_solve = [&](const std::vector<double> &rhs, std::vector<double> &x) {
        std::vector<double> y(M);
        for (int i = 0; i < M; ++i) {
            double s = rhs[i];
            int k0 = std::max(0, i - bwidth);
            for (int k = k0; k < i; ++k)
                s -= band[(size_t)i * stride + (i - k)] * y[k];
            y[i] = s / band[(size_t)i * stride];
        }
        x.assign(M, 0.0);
        for (int i = M - 1; i >= 0; --i) {
            double s = y[i];
            int k1 = std::min(M - 1, i + bwidth);
            for (int k = i + 1; k <= k1; ++k)
                s -= band[(size_t)k * stride + (k - i)] * x[k];
            x[i] = s / band[(size_t)i * stride];
        }
    };

    // Unit uniform elevation load basis z_q : A z_q = h^4 * 1.
    std::vector<double> rhsQ(M, h4);
    std::vector<double> zq;
    band_solve(rhsQ, zq);

    // Per-pad unit total-force basis z_k : pressure amplitude 1/PAD_SIDE^2.
    const int m = (int)req.pads.size();
    std::vector<std::vector<double>> zs(m);
    const double amp = 1.0 / (PAD_SIDE * PAD_SIDE);
    const double ph = PAD_SIDE / 2.0;
    for (int k = 0; k < m; ++k) {
        std::vector<double> rhs(M, 0.0);
        const PadIn &p = req.pads[k];
        for (int i = 1; i <= N - 1; ++i) {
            double xg = i * h;
            for (int j = 1; j <= N - 1; ++j) {
                double yg = j * h;
                if (std::fabs(xg - p.x) <= ph + 1e-12 &&
                    std::fabs(yg - p.y) <= ph + 1e-12) {
                    rhs[ridx(i, j)] += h4 * amp;
                }
            }
        }
        band_solve(rhs, zs[k]);
    }

    // Constant deflection c = q*z_q + sum of stuck locked contributions.
    std::vector<double> c(M, 0.0);
    for (int r = 0; r < M; ++r) c[r] = req.q * zq[r];
    std::vector<int> freeIdx;
    for (int k = 0; k < m; ++k) {
        if (req.pads[k].stuck) {
            double lock = req.pads[k].locked;
            for (int r = 0; r < M; ++r) c[r] += lock * zs[k][r];
        } else {
            freeIdx.push_back(k);
        }
    }
    const int nf = (int)freeIdx.size();

    // Gram G and cross vector g for the free columns (uniform RMS weight h^2 is
    // a common positive factor and does not change the argmin).
    std::vector<std::vector<double>> G(nf, std::vector<double>(nf, 0.0));
    std::vector<double> g(nf, 0.0);
    double cc = 0.0;
    for (int r = 0; r < M; ++r) cc += c[r] * c[r];
    for (int a = 0; a < nf; ++a) {
        const std::vector<double> &za = zs[freeIdx[a]];
        for (int r = 0; r < M; ++r) g[a] += za[r] * c[r];
        for (int b = 0; b < nf; ++b) {
            const std::vector<double> &zb = zs[freeIdx[b]];
            double dot = 0.0;
            for (int r = 0; r < M; ++r) dot += za[r] * zb[r];
            G[a][b] = dot;
        }
    }

    // Enumerate statuses {interior, lower bound, upper bound} per free var.
    std::vector<double> bestF(nf, 0.0);
    double bestVal = std::numeric_limits<double>::infinity();
    int pow3 = 1;
    for (int a = 0; a < nf; ++a) pow3 *= 3; // nf<=9 -> <=19683

    const double F = req.F;
    for (int code = 0; code < pow3; ++code) {
        std::vector<double> f(nf, 0.0);
        std::vector<int> isFree;
        int tmp = code;
        for (int a = 0; a < nf; ++a) {
            int digit = tmp % 3;
            tmp /= 3;
            if (digit == 1) f[a] = -F;
            else if (digit == 2) f[a] = +F;
            else isFree.push_back(a);
        }
        bool feasible = true;
        if (!isFree.empty()) {
            int kk = (int)isFree.size();
            std::vector<std::vector<double>> K(kk, std::vector<double>(kk, 0.0));
            std::vector<double> rhsK(kk, 0.0);
            for (int ia = 0; ia < kk; ++ia) {
                int a = isFree[ia];
                rhsK[ia] = -g[a];
                for (int b = 0; b < nf; ++b) {
                    if (std::find(isFree.begin(), isFree.end(), b) == isFree.end())
                        rhsK[ia] -= G[a][b] * f[b]; // fixed bound contribution
                }
                for (int ib = 0; ib < kk; ++ib) K[ia][ib] = G[a][isFree[ib]];
            }
            std::vector<double> fx;
            if (!dense_solve(K, rhsK, fx)) { feasible = false; }
            if (feasible) {
                double tol = 1e-8 * std::max(1.0, F) + 1e-12;
                for (int ia = 0; ia < kk; ++ia) {
                    double x = fx[ia];
                    if (x < -F - tol || x > F + tol) { feasible = false; break; }
                    if (x < -F) x = -F;
                    if (x > F) x = F;
                    f[isFree[ia]] = x;
                }
            }
        }
        if (!feasible) continue;
        double val = cc;
        for (int a = 0; a < nf; ++a) val += 2.0 * g[a] * f[a];
        for (int a = 0; a < nf; ++a)
            for (int b = 0; b < nf; ++b)
                val += f[a] * G[a][b] * f[b];
        if (val < bestVal) {
            bestVal = val;
            bestF = f;
        }
    }
    if (!std::isfinite(bestVal)) {
        return fail("solver_error", "bound-constrained optimisation failed", peak_rss_kb());
    }

    // Assemble final pad forces (stuck pads keep their locked output).
    res.forces.resize(m);
    for (int k = 0; k < m; ++k) {
        if (req.pads[k].stuck) res.forces[k] = req.pads[k].locked;
        else {
            auto it = std::find(freeIdx.begin(), freeIdx.end(), k);
            res.forces[k] = bestF[(int)(it - freeIdx.begin())];
        }
    }

    // Final deflection and whole-mirror RMS = sqrt( integral w^2 dxdy ),
    // node quadrature h^2 * sum over interior nodes (boundary w=0).
    res.field.assign(M, 0.0);
    double sumsq = 0.0;
    for (int r = 0; r < M; ++r) {
        double w = c[r];
        for (int a = 0; a < nf; ++a) w += bestF[a] * zs[freeIdx[a]][r];
        res.field[r] = w;
        sumsq += w * w;
    }
    res.rms = std::sqrt(h * h * sumsq);
    res.field_n = n;
    res.accepted = res.rms <= req.rms_limit + 1e-12;
    res.ok = true;
    res.grid_N = N;
    res.peak_rss_kb = peak_rss_kb();
    auto t1 = std::chrono::steady_clock::now();
    res.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
    return res;
}

static mj::Value result_to_json(const Request &req, const Result &r) {
    mj::Value root = mj::Value::make_obj();
    root.set("ok", mj::Value::make_bool(r.ok));
    if (!r.ok) {
        root.set("error_code", mj::Value::make_str(r.error_code));
        root.set("error", mj::Value::make_str(r.error));
        root.set("accepted", mj::Value::make_bool(false));
        root.set("memory_peak_kb", mj::Value::make_num((double)r.peak_rss_kb));
        return root;
    }
    root.set("error_code", mj::Value::make_null());
    root.set("accepted", mj::Value::make_bool(r.accepted));
    root.set("valid", mj::Value::make_bool(r.valid));
    root.set("validate_only", mj::Value::make_bool(req.validate_only));
    root.set("grid_N", mj::Value::make_num((double)r.grid_N));
    root.set("field_n", mj::Value::make_num((double)r.field_n));
    root.set("q", mj::Value::make_num(req.q));
    root.set("F", mj::Value::make_num(req.F));
    root.set("rms_limit", mj::Value::make_num(req.rms_limit));
    root.set("rms", mj::Value::make_num(r.rms));
    root.set("rms_min", mj::Value::make_num(r.rms));
    root.set("elapsed_ms", mj::Value::make_num(r.elapsed_ms));
    root.set("memory_peak_kb", mj::Value::make_num((double)r.peak_rss_kb));
    root.set("version", mj::Value::make_str(mirror_version()));

    mj::Value pads = mj::Value::make_arr();
    for (size_t k = 0; k < r.pads.size(); ++k)
        pads.push(pad_to_json(r.pads[k], r.forces[k], (int)k));
    root.set("pads", std::move(pads));

    mj::Value forces = mj::Value::make_arr();
    for (double f : r.forces) forces.push(mj::Value::make_num(f));
    root.set("forces", std::move(forces));

    if (req.include_field && !req.validate_only) {
        mj::Value field = mj::Value::make_arr();
        for (double w : r.field) field.push(mj::Value::make_num(w));
        root.set("field", std::move(field));
    }
    return root;
}

} // namespace mirror

// ---- Public C ABI ----------------------------------------------------------

extern "C" const char *mirror_version(void) { return "1.0.0"; }

extern "C" char *mirror_solve_json(const char *request_json) {
    try {
        if (request_json == nullptr) {
            mj::Value root = mj::Value::make_obj();
            root.set("ok", mj::Value::make_bool(false));
            root.set("error_code", mj::Value::make_str("bad_json"));
            root.set("error", mj::Value::make_str("null request"));
            std::string s = root.dump();
            char *out = (char *)std::malloc(s.size() + 1);
            std::memcpy(out, s.c_str(), s.size() + 1);
            return out;
        }
        mj::Value root;
        std::string err;
        if (!mj::Parser::parse(std::string(request_json), root, err)) {
            mj::Value e = mj::Value::make_obj();
            e.set("ok", mj::Value::make_bool(false));
            e.set("error_code", mj::Value::make_str("bad_json"));
            e.set("error", mj::Value::make_str(err));
            std::string s = e.dump();
            char *out = (char *)std::malloc(s.size() + 1);
            std::memcpy(out, s.c_str(), s.size() + 1);
            return out;
        }
        mirror::Request req;
        mirror::Result perr;
        if (!mirror::parse_request(root, req, perr)) {
            mj::Value j = mirror::result_to_json(req, perr);
            std::string s = j.dump();
            char *out = (char *)std::malloc(s.size() + 1);
            std::memcpy(out, s.c_str(), s.size() + 1);
            return out;
        }
        mirror::Result res = mirror::solve(req);
        mj::Value j = mirror::result_to_json(req, res);
        std::string s = j.dump();
        char *out = (char *)std::malloc(s.size() + 1);
        std::memcpy(out, s.c_str(), s.size() + 1);
        return out;
    } catch (const std::exception &ex) {
        mj::Value e = mj::Value::make_obj();
        e.set("ok", mj::Value::make_bool(false));
        e.set("error_code", mj::Value::make_str("internal_error"));
        e.set("error", mj::Value::make_str(ex.what()));
        std::string s = e.dump();
        char *out = (char *)std::malloc(s.size() + 1);
        std::memcpy(out, s.c_str(), s.size() + 1);
        return out;
    } catch (...) {
        const char *msg = "{\"ok\":false,\"error_code\":\"internal_error\",\"error\":\"unknown exception\"}";
        char *out = (char *)std::malloc(std::strlen(msg) + 1);
        std::memcpy(out, msg, std::strlen(msg) + 1);
        return out;
    }
}

extern "C" void mirror_free_string(char *p) { std::free(p); }
