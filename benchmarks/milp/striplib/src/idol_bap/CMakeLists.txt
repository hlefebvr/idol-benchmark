cmake_minimum_required(VERSION 3.18)
project(idol_bap_runner CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type")

# ── Locate pre-built idol ─────────────────────────────────────────────────────
# setup.sh builds idol first with:
#   cmake -S $IDOL_SRC_DIR -B $IDOL_BUILD_DIR -DUSE_CPLEX=ON -DCPLEX_DIR=$CPLEX_DIR
#   cmake --build $IDOL_BUILD_DIR --target idol
#
# IDOL_SRC_DIR : path to idol source tree (for headers)
# IDOL_BUILD_DIR: path to idol build directory (for libidol.a)

foreach(var IDOL_SRC_DIR IDOL_BUILD_DIR)
    if(NOT DEFINED ${var})
        if(DEFINED ENV{${var}})
            set(${var} "$ENV{${var}}")
        else()
            message(FATAL_ERROR
                "${var} is not set.\n"
                "Pass -D${var}=... to cmake, or set the environment variable.")
        endif()
    endif()
endforeach()

set(IDOL_INC "${IDOL_SRC_DIR}/lib/include")
set(IDOL_LIB "${IDOL_BUILD_DIR}/lib/libidol.a")

foreach(p "${IDOL_INC}" "${IDOL_LIB}")
    if(NOT EXISTS "${p}")
        message(FATAL_ERROR
            "idol path not found: ${p}\n"
            "Build idol first (setup.sh) and pass the correct IDOL_SRC_DIR / IDOL_BUILD_DIR.")
    endif()
endforeach()

message(STATUS "idol include : ${IDOL_INC}")
message(STATUS "idol library : ${IDOL_LIB}")

# ── Target ────────────────────────────────────────────────────────────────────

add_executable(idol_bap_runner idol_bap_runner.cpp)

target_include_directories(idol_bap_runner PRIVATE "${IDOL_INC}")

target_compile_options(idol_bap_runner PRIVATE -O2 -Wall)

# idol uses dynamic loading of CPLEX (dlopen/dlsym) — no CPLEX static link.
# On Linux, idol links PUBLIC OpenMP::OpenMP_CXX; we must link it here too.
if(NOT APPLE)
    find_package(OpenMP)
    if(OpenMP_CXX_FOUND)
        target_link_libraries(idol_bap_runner PRIVATE "${IDOL_LIB}" OpenMP::OpenMP_CXX ${CMAKE_DL_LIBS} pthread m)
    else()
        message(WARNING "OpenMP not found; linking without it (may cause undefined symbols if idol was built with OpenMP)")
        target_link_libraries(idol_bap_runner PRIVATE "${IDOL_LIB}" ${CMAKE_DL_LIBS} pthread m)
    endif()
else()
    target_link_libraries(idol_bap_runner PRIVATE "${IDOL_LIB}" ${CMAKE_DL_LIBS} m)
endif()
