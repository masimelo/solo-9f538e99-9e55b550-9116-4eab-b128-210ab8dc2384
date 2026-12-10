cmake_minimum_required(VERSION 3.10)
project(mirror_solver LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()

add_library(mirror_solver SHARED mirror_solver.cpp)
target_include_directories(mirror_solver PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(mirror_solver PRIVATE -Wall -Wextra)
endif()

add_executable(mirror_solver_cli cli.cpp)
target_link_libraries(mirror_solver_cli PRIVATE mirror_solver)
set_target_properties(mirror_solver_cli PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}"
    BUILD_RPATH "$ORIGIN")
