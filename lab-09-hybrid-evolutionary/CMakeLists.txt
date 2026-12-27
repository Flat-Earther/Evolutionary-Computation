cmake_minimum_required(VERSION 3.16)
project(lab09_hybrid_evolutionary LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# The methods get a time limit, so never fall back to an unoptimised build: without a build type,
# single-configuration generators compile without -O flags.
if(NOT CMAKE_CONFIGURATION_TYPES AND NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

# Instruction-set level passed to -march (GCC/Clang), the same as in assignments 6 and 7: x86-64-v2
# (SSE4.2) runs on practically every x86-64 CPU of the last decade. The time limit is the running time of
# MSLS in assignment 6, measured with this level. An empty value keeps the compiler default.
set(LAB09_ARCH "x86-64-v2" CACHE STRING "Value passed to -march; empty keeps the compiler default")

add_executable(lab09
    src/main.cpp
    src/distance_matrix.cpp
    src/instance.cpp
    src/solution_space.cpp
    src/tsp_solver.cpp
    src/lm_search.cpp
    src/regret_repair.cpp
    src/hea.cpp
)

if(MSVC)
    target_compile_options(lab09 PRIVATE /W4)
else()
    target_compile_options(lab09 PRIVATE -Wall -Wextra -Wpedantic)
    if(LAB09_ARCH)
        include(CheckCXXCompilerFlag)
        string(MAKE_C_IDENTIFIER "LAB09_HAS_MARCH_${LAB09_ARCH}" arch_check)
        check_cxx_compiler_flag("-march=${LAB09_ARCH}" ${arch_check})
        if(${arch_check})
            target_compile_options(lab09 PRIVATE "-march=${LAB09_ARCH}")
        else()
            message(WARNING "The compiler does not accept -march=${LAB09_ARCH}; building without it")
        endif()
    endif()
endif()
