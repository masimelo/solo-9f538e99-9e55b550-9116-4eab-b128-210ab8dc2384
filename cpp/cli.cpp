// Command-line front end for libmirror_solver.
//
// Usage:
//   mirror_solver_cli request.json   # read request JSON from file
//   echo '{...}' | mirror_solver_cli # read from stdin (no file argument)
//   mirror_solver_cli --version
//
// Prints the response JSON to stdout. This binary is the test-bench friendly
// entry point; the shared library itself exposes mirror_solve_json().

#include "mirror_solver.h"

#include <cstdio>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>

int main(int argc, char **argv) {
    if (argc >= 2 && (std::string(argv[1]) == "--version" || std::string(argv[1]) == "-v")) {
        std::cout << "mirror_solver " << mirror_version() << "\n";
        return 0;
    }

    std::string input;
    if (argc >= 2 && std::string(argv[1]) != "-") {
        std::ifstream f(argv[1], std::ios::binary);
        if (!f) {
            std::cerr << "mirror_solver_cli: cannot open request file: " << argv[1] << "\n";
            return 2;
        }
        std::ostringstream ss;
        ss << f.rdbuf();
        input = ss.str();
    } else {
        std::ostringstream ss;
        ss << std::cin.rdbuf();
        input = ss.str();
    }

    char *out = mirror_solve_json(input.c_str());
    if (!out) {
        std::cerr << "mirror_solver_cli: null response from library\n";
        return 3;
    }
    std::cout << out << "\n";
    mirror_free_string(out);
    return 0;
}
