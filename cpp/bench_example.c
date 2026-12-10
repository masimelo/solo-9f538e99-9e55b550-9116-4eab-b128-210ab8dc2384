/*
 * bench_example.c - minimal native test-bench caller for libmirror_solver.
 *
 * Build (via the cpp/Makefile "bench_example" target):
 *   make -C cpp build/bench_example
 *
 * Run:
 *   cpp/build/bench_example samples/req_A_q1000.json \
 *                           samples/req_B_q300_stick_P1.json \
 *                           samples/req_C_q-200_stick_P1.json
 *
 * Each request file is passed verbatim to mirror_solve_json() and the
 * returned response JSON is printed on stdout. This demonstrates the stable
 * C ABI a external test bench can link against (the same ABI the Python
 * web backend uses through ctypes).
 */
#include "mirror_solver.h"

#include <stdio.h>
#include <stdlib.h>

static char *read_file(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) {
        fprintf(stderr, "bench_example: cannot open %s\n", path);
        return NULL;
    }
    if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return NULL; }
    long n = ftell(f);
    if (n < 0) { fclose(f); return NULL; }
    rewind(f);
    char *buf = (char *)malloc((size_t)n + 1);
    if (!buf) { fclose(f); return NULL; }
    size_t rd = fread(buf, 1, (size_t)n, f);
    buf[rd] = '\0';
    fclose(f);
    return buf;
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: %s request.json [request2.json ...]\n", argv[0]);
        return 2;
    }
    fprintf(stderr, "mirror_solver version: %s\n", mirror_version());
    int rc = 0;
    for (int i = 1; i < argc; ++i) {
        char *request = read_file(argv[i]);
        if (!request) { rc = 2; continue; }
        char *response = mirror_solve_json(request);
        if (response) {
            printf("%s\n", response);
            mirror_free_string(response);
        } else {
            fprintf(stderr, "bench_example: null response for %s\n", argv[i]);
            rc = 3;
        }
        free(request);
    }
    return rc;
}
