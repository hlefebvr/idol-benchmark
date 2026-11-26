cmake_minimum_required(VERSION 3.18)
project(cplex_runner CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type")

# ── Locate CPLEX Studio ───────────────────────────────────────────────────────
# Pass -DCPLEX_DIR=/path/to/CPLEX_Studio  or set env var CPLEX_DIR.
# setup.sh detects the exact path and passes it here.

if(NOT DEFINED CPLEX_DIR)
    if(DEFINED ENV{CPLEX_DIR})
        set(CPLEX_DIR "$ENV{CPLEX_DIR}")
    else()
        message(FATAL_ERROR
            "CPLEX_DIR not set.\n"
            "Pass -DCPLEX_DIR=/path/to/CPLEX_Studio to cmake,\n"
            "or set the CPLEX_DIR environment variable.")
    endif()
endif()

# Detect CPLEX architecture directory (platform-specific subdirectory name).
if(CMAKE_SYSTEM_NAME STREQUAL "Darwin")
    if(CMAKE_SYSTEM_PROCESSOR STREQUAL "arm64")
        set(CPLEX_ARCH "arm64_osx")
    else()
        set(CPLEX_ARCH "x86-64_osx")
    endif()
elseif(CMAKE_SYSTEM_PROCESSOR MATCHES "aarch64")
    set(CPLEX_ARCH "aarch64_linux")
else()
    set(CPLEX_ARCH "x86-64_linux")
endif()
message(STATUS "CPLEX platform arch: ${CPLEX_ARCH}")

set(CPLEX_INC       "${CPLEX_DIR}/cplex/include")
set(CONCERT_INC     "${CPLEX_DIR}/concert/include")
set(CPLEX_LIB_DIR   "${CPLEX_DIR}/cplex/lib/${CPLEX_ARCH}/static_pic")
set(CONCERT_LIB_DIR "${CPLEX_DIR}/concert/lib/${CPLEX_ARCH}/static_pic")

foreach(p "${CPLEX_INC}" "${CONCERT_INC}" "${CPLEX_LIB_DIR}" "${CONCERT_LIB_DIR}")
    if(NOT EXISTS "${p}")
        message(FATAL_ERROR "CPLEX path not found: ${p}\nCheck CPLEX_DIR=${CPLEX_DIR}")
    endif()
endforeach()

# ── Target ────────────────────────────────────────────────────────────────────

add_executable(cplex_runner cplex_runner.cpp)

target_include_directories(cplex_runner PRIVATE
    "${CPLEX_INC}"
    "${CONCERT_INC}"
)

# IL_STD is required by CPLEX Concert on all platforms.
target_compile_definitions(cplex_runner PRIVATE IL_STD)

target_compile_options(cplex_runner PRIVATE -O2 -Wall)

# Correct link order: ilocplex (Concert/CPLEX C++ wrapper) → cplex (core C) → concert (base)
target_link_libraries(cplex_runner PRIVATE
    "${CPLEX_LIB_DIR}/libilocplex.a"
    "${CPLEX_LIB_DIR}/libcplex.a"
    "${CONCERT_LIB_DIR}/libconcert.a"
    pthread
    dl
    m
)
