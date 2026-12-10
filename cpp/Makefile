# Builds the mirror solver shared library, its JSON CLI and a native C bench
# caller. Produces:
#   build/libmirror_solver.so        (C ABI: mirror_solve_json)
#   build/mirror_solver_cli          (reads request JSON, prints response JSON)
#   build/bench_example              (C test-bench caller linking the library)

CXX ?= g++
CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -Wno-unused-parameter -fPIC -D_GNU_SOURCE
# The bench caller is conservative C that also compiles as C++; building it with
# $(CXX) keeps the build working even where a bare `cc` is a wrapper shim.
BENCH_CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra

BUILD_DIR := build
LIB_SO    := $(BUILD_DIR)/libmirror_solver.so
CLI_BIN   := $(BUILD_DIR)/mirror_solver_cli
BENCH_BIN := $(BUILD_DIR)/bench_example
CORE_SRC  := mirror_solver.cpp
CLI_SRC   := cli.cpp
BENCH_SRC := bench_example.c
HEADERS   := mirror_solver.h json_min.h

.PHONY: all clean check bench

all: $(LIB_SO) $(CLI_BIN) $(BENCH_BIN)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

$(LIB_SO): $(CORE_SRC) $(HEADERS) | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -shared -o $@ $(CORE_SRC)

$(CLI_BIN): $(CLI_SRC) $(LIB_SO) $(HEADERS) | $(BUILD_DIR)
	$(CXX) $(CXXFLAGS) -o $@ $(CLI_SRC) -L$(BUILD_DIR) -lmirror_solver \
		-Wl,-rpath,'$$ORIGIN'

$(BENCH_BIN): $(BENCH_SRC) $(LIB_SO) $(HEADERS) | $(BUILD_DIR)
	$(CXX) $(BENCH_CXXFLAGS) -o $@ $(BENCH_SRC) -I. -L$(BUILD_DIR) -lmirror_solver \
		-Wl,-rpath,'$$ORIGIN'

bench: $(BENCH_BIN)

clean:
	rm -rf $(BUILD_DIR)

# Smoke test: the canonical acceptance scenario via the CLI.
check: $(CLI_BIN)
	python3 ../tests/selfcheck.py --cli $(CLI_BIN) --out-dir /tmp/mirror-cpp-check
