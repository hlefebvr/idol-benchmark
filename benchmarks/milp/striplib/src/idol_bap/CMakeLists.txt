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

# ── CGL (COIN-OR Cut Generation Library) ─────────────────────────────────────
# Optional: enabled when COIN_OR_DIR is supplied.
# Defines IDOL_USE_CGL so Presets::BranchAndPrice activates CGL cuts.
set(_CGL_LIBS "")
if(DEFINED COIN_OR_DIR AND NOT "${COIN_OR_DIR}" STREQUAL "")
    list(APPEND CMAKE_MODULE_PATH "${IDOL_SRC_DIR}/cmake/coin-or")
    find_package(CGL QUIET)
    if(CGL_FOUND)
        message(STATUS "CGL found  : ${CGL_LIBRARY}")
        message(STATUS "CGL include: ${CGL_INCLUDE_DIRS}")
        target_compile_definitions(idol_bap_runner PRIVATE IDOL_USE_CGL)
        target_include_directories(idol_bap_runner PRIVATE "${CGL_INCLUDE_DIRS}")
        list(APPEND _CGL_LIBS "${CGL_LIBRARY}")

        # CGL's FindCGL.cmake only locates libCgl. The full COIN-OR dependency
        # chain (OsiClp, Clp, Osi, CoinUtils) must be linked explicitly because
        # the new idol code uses OSI symbols that are not provided transitively
        # on all Linux linker configurations.
        foreach(_coin_lib OsiClp ClpSolver Clp Osi CoinUtils)
            find_library(_coin_${_coin_lib}
                NAMES ${_coin_lib}
                HINTS "${COIN_OR_DIR}"
                PATH_SUFFIXES lib NO_DEFAULT_PATH)
            if(_coin_${_coin_lib})
                message(STATUS "COIN-OR: ${_coin_lib} -> ${_coin_${_coin_lib}}")
                list(APPEND _CGL_LIBS "${_coin_${_coin_lib}}")
            else()
                message(WARNING "COIN-OR: ${_coin_lib} not found in ${COIN_OR_DIR}/lib")
            endif()
        endforeach()
    else()
        message(WARNING "COIN_OR_DIR set but CGL not found — building without CGL cuts.")
    endif()
else()
    message(STATUS "COIN_OR_DIR not set — building without CGL cuts.")
endif()

# ── Link ──────────────────────────────────────────────────────────────────────
# idol uses dynamic loading of CPLEX (dlopen/dlsym) — no CPLEX static link.
# On Linux, idol links PUBLIC OpenMP::OpenMP_CXX; we must link it here too.
if(NOT APPLE)
    find_package(OpenMP)
    if(OpenMP_CXX_FOUND)
        target_link_libraries(idol_bap_runner PRIVATE
            "${IDOL_LIB}" OpenMP::OpenMP_CXX ${_CGL_LIBS} ${CMAKE_DL_LIBS} pthread m)
    else()
        message(WARNING "OpenMP not found; linking without it.")
        target_link_libraries(idol_bap_runner PRIVATE
            "${IDOL_LIB}" ${_CGL_LIBS} ${CMAKE_DL_LIBS} pthread m)
    endif()
else()
    target_link_libraries(idol_bap_runner PRIVATE
        "${IDOL_LIB}" ${_CGL_LIBS} ${CMAKE_DL_LIBS} m)
endif()
