#!/usr/bin/env python3
"""
The only changes made to the private reference codes of the preset
"lefebvre", applied to a copy of their sources:

    python3 cplex_switch.py <repository> <directory>

Each edit replaces one exact text that must occur exactly once; otherwise
nothing is written and the exit status is nonzero. They are written as edits
rather than patches so that no content of these private repositories is
published here.
"""

import sys
from pathlib import Path

CPLEX_JL = 'CPLEX = "a076750e-1247-5638-91d2-ce28b192dca0"\n'
EDITS = {
    # MOSEK is not used (the MKP code solves every problem with CPLEX), nor
    # are the tests and examples.
    "state_opt_cpp": [
        ("parameters.cfg", "USE_MOSEK = YES", "USE_MOSEK = NO"),
        ("parameters.cfg", "COMPILE_TESTS = YES", "COMPILE_TESTS = NO"),
        ("parameters.cfg", "COMPILE_EXAMPLES = YES", "COMPILE_EXAMPLES = NO"),
        ("cmake/state_opt_cpp-config.cmake.in", "# Finds mosek\nfind_dependency(MOSEK REQUIRED)\n", ""),
        # Every CPLEX solve of the MKP code runs with two threads; in a job
        # limited to one CPU, they share it.
        ("state_opt_cpp/src/solver-interfaces/cplex/cplex_Cplex.cpp",
         "m_cplex.setParam(IloCplex::Param::Threads, 2);",
         "m_cplex.setParam(IloCplex::Param::Threads, 1);"),
    ],
    # The FLP branch-and-cut uses CPLEX instead of Gurobi.
    "AC_AdjustableRobustOptimizationWithBinaryUncertainty": [
        ("CMakeLists.txt", "set(USE_GUROBI ON)", "set(USE_CPLEX ON)"),
        ("Solver.h", "set_master_solution_strategy<Solvers::Gurobi>()",
         "set_master_solution_strategy<Solvers::Cplex>()"),
        ("Solver.h", "set_exact_solution_strategy<Solvers::Gurobi>()",
         "set_exact_solution_strategy<Solvers::Cplex>()"),
        # The solver computing an IIS at each node takes the thread count of
        # Benders, which defaults to every core of the machine: on a job
        # limited to one CPU, these threads share it and stall the search.
        ("Solver.h", "    sp_solver.set(Param::Algorithm::MaxThreads, 1);\n",
         "    sp_solver.set(Param::Algorithm::MaxThreads, 1);\n"
         "    benders.set(Param::Algorithm::MaxThreads, 1);\n"),
    ],
    # The CCG code depends on CPLEX instead of Gurobi (its set_solver_CPLEX
    # loads it), and declares Statistics, which it loads: Julia >= 1.9
    # requires the declaration.
    "compare_RobustOptLagrangianDual.jl": [
        ("Project.toml", 'Gurobi = "2e9cd046-0924-5485-92f1-d5272153d98b"\n',
         CPLEX_JL + 'Statistics = "10745b16-79ce-11e8-11f9-7d13ad32a3b2"\n'),
        ("Project.toml", CPLEX_JL + 'JLD2 = ', 'JLD2 = '),
    ],
}


def main():
    repository, directory = sys.argv[1], Path(sys.argv[2])
    contents = {}
    for name, old, new in EDITS[repository]:
        text = contents.get(name)
        if text is None:
            text = (directory / name).read_text()
        if text.count(old) != 1:
            sys.exit("ERROR: %s/%s: %r occurs %d times" % (repository, name, old, text.count(old)))
        contents[name] = text.replace(old, new)
    for name, text in contents.items():
        (directory / name).write_text(text)


if __name__ == "__main__":
    main()
