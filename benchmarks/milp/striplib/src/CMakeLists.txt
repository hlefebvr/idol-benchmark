cmake_minimum_required(VERSION 3.18)
project(striplib_adapters CXX)

# Each adapter subdirectory is an independent cmake project; include the ones
# that are ready. setup.sh calls cmake on this file with CPLEX_DIR, IDOL_DIR, etc.

# ── CPLEX direct runner (task 05) ─────────────────────────────────────────────
if(DEFINED CPLEX_DIR OR DEFINED ENV{CPLEX_DIR})
    add_subdirectory(cplex)
else()
    message(STATUS "CPLEX_DIR not set — skipping cplex_runner")
endif()

# ── GCG adapter (task 06) — not yet implemented ───────────────────────────────
# add_subdirectory(gcg)

# ── idol B&P adapter (task 08) ───────────────────────────────────────────────
if((DEFINED IDOL_SRC_DIR OR DEFINED ENV{IDOL_SRC_DIR}) AND
   (DEFINED IDOL_BUILD_DIR OR DEFINED ENV{IDOL_BUILD_DIR}))
    add_subdirectory(idol_bap)
else()
    message(STATUS "IDOL_SRC_DIR or IDOL_BUILD_DIR not set — skipping idol_bap_runner")
endif()
