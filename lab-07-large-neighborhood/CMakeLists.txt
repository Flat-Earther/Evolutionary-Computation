cmake_minimum_required(VERSION 3.16)
project(lab07_large_neighborhood LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# The methods get a time limit, so never fall back to an unoptimised build: without a build type,
# single-configuration generators compile without -O flags.
if(NOT CMAKE_CONFIGURATION_TYPES AND NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

# Instruction-set level passed to -march (GCC/Clang). x86-64-v2 (SSE4.2) runs on practically every
# x86-64 CPU of the last decade and is the level used in assignment 6, whose running time of MSLS is
# the time limit here; x86-64-v3 (AVX2) makes the repair operator about a third faster. An empty
# value keeps the compiler default.
set(LAB07_ARCH "x86-64-v2" CACHE STRING "Value passed to -march; empty keeps the compiler default")

add_executable(lab07
    src/main.cpp
    src/distance_matrix.cpp
    src/instance.cpp
    src/solution_space.cpp
    src/tsp_solver.cpp
    src/lm_search.cpp
    src/regret_repair.cpp
    src/lns.cpp
)

if(MSVC)
    target_compile_options(lab07 PRIVATE /W4)
else()
    target_compile_options(lab07 PRIVATE -Wall -Wextra -Wpedantic)
    if(LAB07_ARCH)
        include(CheckCXXCompilerFlag)
        string(MAKE_C_IDENTIFIER "LAB07_HAS_MARCH_${LAB07_ARCH}" arch_check)
        check_cxx_compiler_flag("-march=${LAB07_ARCH}" ${arch_check})
        if(${arch_check})
            target_compile_options(lab07 PRIVATE "-march=${LAB07_ARCH}")
        else()
            message(WARNING "The compiler does not accept -march=${LAB07_ARCH}; building without it")
        endif()
    endif()
endif()
