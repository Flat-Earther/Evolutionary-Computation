cmake_minimum_required(VERSION 3.16)
project(lab08_global_convexity LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# Running times are reported, so never fall back to an unoptimised build: without a build type,
# single-configuration generators compile without -O flags.
if(NOT CMAKE_CONFIGURATION_TYPES AND NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

# Instruction-set level passed to -march (GCC/Clang), the same as in assignments 6 and 7. x86-64-v2
# (SSE4.2) runs on practically every x86-64 CPU of the last decade. An empty value keeps the compiler
# default.
set(LAB08_ARCH "x86-64-v2" CACHE STRING "Value passed to -march; empty keeps the compiler default")

add_executable(lab08
    src/main.cpp
    src/distance_matrix.cpp
    src/instance.cpp
    src/solution_space.cpp
    src/tsp_solver.cpp
    src/greedy_search.cpp
    src/similarity.cpp
)

if(MSVC)
    target_compile_options(lab08 PRIVATE /W4)
else()
    target_compile_options(lab08 PRIVATE -Wall -Wextra -Wpedantic)
    if(LAB08_ARCH)
        include(CheckCXXCompilerFlag)
        string(MAKE_C_IDENTIFIER "LAB08_HAS_MARCH_${LAB08_ARCH}" arch_check)
        check_cxx_compiler_flag("-march=${LAB08_ARCH}" ${arch_check})
        if(${arch_check})
            target_compile_options(lab08 PRIVATE "-march=${LAB08_ARCH}")
        else()
            message(WARNING "The compiler does not accept -march=${LAB08_ARCH}; building without it")
        endif()
    endif()
endif()
