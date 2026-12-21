# Driver of the author's code for the robust preset "subramanyam".
#
#   julia --project=<env> solve.jl <cflp|srp> <instance> <budget> <subproblem> <time_limit> <opt_tol> <feas_tol> <out.json>
#   julia --project=<env> solve.jl dump-srp <scale_time:scale_demand:seed> <out.txt>
#
# Run from the root of the author's repository. <instance> is a data file of
# the repository (cflp) or scale_time:scale_demand:seed (srp). The case is
# solved by run_ccg after a warm-up solve of the same subproblem on the
# smallest instance, so that compilation is not measured; the author's code
# measures its own time. CPLEX runs with one thread and the author's settings.
using RobustOptLagrangianDual

function make_problem(problem, instance, budget)
    problem == "cflp" && return FacilityLocation(instance, budget)
    scale_time, scale_demand, seed = parse.(Int, split(instance, ":"))
    return Rostering(budget, scale_time, scale_demand, seed)
end

json_number(x) = (x === nothing || !isfinite(x)) ? "null" : repr(Float64(x))

function solve(args)
    problem, instance, budget, subproblem, time_limit, opt_tol, feas_tol, out = args
    sp = getfield(RobustOptLagrangianDual, Symbol(subproblem))
    warmup = problem == "cflp" ? ("cflp", "data/CFLP/Cap_F10_C10.txt", 1) : ("srp", "1:1:0", 1)
    run_ccg(make_problem(warmup...), sp, 60.0, parse(Float64, opt_tol), parse(Float64, feas_tol))
    println("=== end of warm-up ===")
    flush(stdout)
    result = run_ccg(make_problem(problem, instance, parse(Int, budget)), sp, parse(Float64, time_limit),
                     parse(Float64, opt_tol), parse(Float64, feas_tol))
    result === nothing && error("run_ccg does not support this configuration")
    iterations, lb, ub, elapsed, inner = result
    open(out * ".tmp", "w") do io
        print(io, "{\"iterations\": ", iterations, ", \"lb\": ", json_number(lb), ", \"ub\": ", json_number(ub),
              ", \"time_s\": ", json_number(elapsed), ", \"inner_iterations\": ",
              inner === nothing ? "null" : sum(inner), ", \"opt_tol\": ", opt_tol, ", \"feas_tol\": ", feas_tol,
              ", \"julia\": \"", VERSION, "\"}\n")
    end
    mv(out * ".tmp", out; force = true)
end

# Same format as robust/generate/srp_Subramanyam_2022/generate.jl of idol-instances.
function dump_srp(instance, out)
    scale_time, scale_demand, seed = parse.(Int, split(instance, ":"))
    r = Rostering(1, scale_time, scale_demand, seed)
    open(out, "w") do io
        println(io, "I $(r.I)")
        println(io, "J $(r.J)")
        println(io, "T $(r.T)")
        println(io, "N $(r.N)")
        println(io, "FIXED_COST_REGULAR")
        for i in 1:r.I
            println(io, join(Int.(r.FixedCostRegular[i, :]), " "))
        end
        println(io, "FIXED_COST_PART_TIME")
        for j in 1:r.J
            println(io, join(Int.(r.FixedCostPartTime[j, :]), " "))
        end
        println(io, "HOURLY_COST_PART_TIME")
        for j in 1:r.J
            println(io, join(Int.(r.HourlyCostPartTime[j, :]), " "))
        end
        println(io, "MIN_SHIFTS_REGULAR")
        println(io, join(r.MinShiftsRegular, " "))
        println(io, "MAX_SHIFTS_REGULAR")
        println(io, join(r.MaxShiftsRegular, " "))
        println(io, "MIN_SHIFTS_PART_TIME")
        println(io, join(r.MinShiftsPartTime, " "))
        println(io, "MAX_SHIFTS_PART_TIME")
        println(io, join(r.MaxShiftsPartTime, " "))
        println(io, "PENALTY_COST")
        println(io, join(Int.(r.PenaltyCost), " "))
        println(io, "DEMAND_AVG")
        println(io, join(Int.(r.DemandAvg), " "))
        println(io, "DEMAND_DEV")
        println(io, join(repr.(r.DemandDev), " "))
    end
end

if ARGS[1] == "dump-srp"
    dump_srp(ARGS[2], ARGS[3])
else
    set_solver_CPLEX()
    set_num_threads(1)
    # set_solver_CPLEX loads CPLEX with @eval: the solve must run in the newer world.
    Base.invokelatest(solve, ARGS)
end
