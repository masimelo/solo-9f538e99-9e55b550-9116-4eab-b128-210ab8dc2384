/*
 * mirror_solver.h - C ABI for the telescope deformable-mirror balance solver.
 *
 * The implementation is C++17 (mirror_solver.cpp) and is built as a shared
 * library libmirror_solver.so. The JSON entry point is the stable interface
 * used by the Python web backend (via ctypes), the command-line tool and
 * external test benches.
 *
 * Request JSON (all fields except pads are optional):
 * {
 *   "q": 1000.0,                 // elevation uniform load (any finite real)
 *   "F": 100.0,                  // positive force limit per pad (> 0)
 *   "rms_limit": 0.035,          // RMS acceptance ceiling (> 0)
 *   "grid_N": 72,                // FD intervals per axis, 12..96 (default 72)
 *   "validate_only": false,      // only run geometry/limit validation
 *   "include_field": true,       // include the n*n deflection grid
 *   "pads": [
 *     {"x": 0.5, "y": 0.5, "stuck": false, "locked_force": null},
 *     {"x": 0.25, "y": 0.5, "stuck": true, "locked_force": -100.0}
 *   ]
 * }
 *
 * Success response:
 * {"ok":true,"accepted":true,"rms":0.02757,...,"forces":[...],"pads":[...],
 *  "field":[w00,w01,... row-major, field_n=grid_N-1],
 *  "memory_peak_kb":..., "elapsed_ms":...}
 *
 * Validation / solve failure:
 * {"ok":false,"error_code":"pad_overlap","error":"...","accepted":false}
 *
 * The returned string is allocated with malloc and must be released with
 * mirror_free_string().
 */
#ifndef MIRROR_SOLVER_H
#define MIRROR_SOLVER_H

#ifdef __cplusplus
extern "C" {
#endif

const char *mirror_version(void);

/* Solve one JSON request. Always returns a NUL-terminated JSON string. */
char *mirror_solve_json(const char *request_json);

/* Release a string returned by mirror_solve_json(). */
void mirror_free_string(char *p);

#ifdef __cplusplus
}
#endif

#endif /* MIRROR_SOLVER_H */
