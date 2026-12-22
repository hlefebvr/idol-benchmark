# Driver of the CCG code of the robust preset "lefebvre" (the fork of
# RobustOptLagrangianDual.jl used in Section 5.1.2 of the paper).
#
#   julia --project=<env> solve.jl <instance.txt> <budget> <time_limit> <opt_tol> <feas_tol> <out.json>
#
# The case is solved by run_ccg with the LagrangianDual subproblem, as
# src/run_DisruptionFLP.jl of the code, after a warm-up solve on the same
# instance with budget 1 for at most 60 s, so that compilation is not
# measured; the code measures its own time. CPLEX runs with one thread and
# the code's settings. The code minimizes, as idol-instances; "gap" is its own
# gap, |ub - lb| / |ub + 1e-3| (src/utilities.jl), which stops it at opt_tol.
using RobustOptLagrangianDual

json_number(x) = (x === nothing || !isfinite(x)) ? "null" : repr(Float64(x))

function solve(args)
    file, budget, time_limit, opt_tol, feas_tol, out = args
    opt_tol, feas_tol = parse(Float64, opt_tol), parse(Float64, feas_tol)
    run_ccg(DisruptionFLP(file, 1), LagrangianDual, 60.0, opt_tol, feas_tol)
    println("=== end of warm-up ===")
    flush(stdout)
    result = run_ccg(DisruptionFLP(file, parse(Int, budget)), LagrangianDual, parse(Float64, time_limit),
                     opt_tol, feas_tol)
    result === nothing && error("run_ccg does not support this configuration")
    iterations, lb, ub, elapsed, inner = result
    gap = RobustOptLagrangianDual.gap(ub, lb)
    open(out * ".tmp", "w") do io
        print(io, "{\"iterations\": ", iterations, ", \"lb\": ", json_number(lb), ", \"ub\": ", json_number(ub),
              ", \"gap\": ", json_number(gap),
              ", \"time_s\": ", json_number(elapsed), ", \"inner_iterations\": ",
              inner === nothing ? "null" : sum(inner), ", \"opt_tol\": ", opt_tol, ", \"feas_tol\": ", feas_tol,
              ", \"julia\": \"", VERSION, "\"}\n")
    end
    mv(out * ".tmp", out; force = true)
end

set_solver_CPLEX()
set_num_threads(1)
# set_solver_CPLEX loads CPLEX with @eval: the solve must run in the newer world.
Base.invokelatest(solve, ARGS)
