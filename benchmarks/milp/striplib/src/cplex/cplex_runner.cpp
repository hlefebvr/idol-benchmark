/**
 * Direct CPLEX adapter for the MILP/Striplib benchmark.
 *
 * Reads an LP file, solves it with CPLEX Concert, and writes a JSON result
 * object to stdout (or --output <file>).  All resource parameters default to
 * the benchmark protocol values and can be overridden for local smoke runs.
 *
 * Exit code: 0 on clean termination (including timeouts and infeasible),
 *            1 on parse or solver error,
 *            2 on bad usage.
 *
 * JSON fields emitted map directly to the ResultRow schema (analysis/schema.py).
 * Fields that cannot be determined are written as null; never 0 for missing.
 */

#include <ilcplex/ilocplex.h>

#include <chrono>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <sys/resource.h>

ILOSTLBEGIN

// ── Benchmark protocol defaults ───────────────────────────────────────────────
static double TIME_LIMIT_S  = 3600.0;
static int    THREADS       = 1;
static int    SEED          = 0;
static double REL_GAP       = 1e-4;

// ── Helpers ───────────────────────────────────────────────────────────────────

static long peak_rss_bytes() {
    struct rusage ru;
    if (getrusage(RUSAGE_SELF, &ru) != 0) return -1;
#ifdef __linux__
    return ru.ru_maxrss * 1024L;   // Linux reports in KiB
#else
    return ru.ru_maxrss;           // macOS reports in bytes
#endif
}

static std::string json_string(const std::string& s) {
    std::string out = "\"";
    for (unsigned char c : s) {
        if      (c == '"')  out += "\\\"";
        else if (c == '\\') out += "\\\\";
        else if (c == '\n') out += "\\n";
        else if (c == '\r') out += "\\r";
        else if (c < 0x20)  { char buf[8]; snprintf(buf, sizeof(buf), "\\u%04x", c); out += buf; }
        else                out += c;
    }
    return out + "\"";
}

static std::string json_double(double v) {
    if (std::isinf(v)) return v > 0 ? "\"+inf\"" : "\"-inf\"";
    if (std::isnan(v)) return "null";
    std::ostringstream ss;
    ss.precision(17);
    ss << v;
    return ss.str();
}

// ── Result struct ─────────────────────────────────────────────────────────────

struct Result {
    std::string status       = "error";
    std::string termination  = "crash";
    std::string native_status;
    int         native_exit_code = -1;
    int         objective_sense  = 1;      // +1 min, -1 max
    bool        obj_valid        = false;
    bool        bound_valid      = false;
    double      obj_val          = 0.0;
    double      best_bound       = 0.0;
    double      wall_time_s      = 0.0;
    double      solver_time_s    = 0.0;
    long        nodes            = -1;
    long        lp_iterations    = -1;
    long        peak_memory      = -1;
    std::string notes;

    std::string to_json(const std::string& lp_file) const {
        std::ostringstream o;
        o << "{\n"
          << "  \"method_id\": \"cplex\",\n"
          << "  \"lp_file\": "            << json_string(lp_file)                   << ",\n"
          << "  \"objective_sense\": "    << objective_sense                         << ",\n"
          << "  \"native_status\": "      << json_string(native_status)              << ",\n"
          << "  \"native_exit_code\": "   << native_exit_code                        << ",\n"
          << "  \"status\": "             << json_string(status)                     << ",\n"
          << "  \"termination\": "        << json_string(termination)                << ",\n"
          << "  \"objective_value\": "    << (obj_valid   ? json_double(obj_val)    : "null") << ",\n"
          << "  \"objective_value_valid\":"<< (obj_valid   ? "true" : "false")       << ",\n"
          << "  \"best_bound\": "         << (bound_valid ? json_double(best_bound) : "null") << ",\n"
          << "  \"best_bound_valid\": "   << (bound_valid ? "true" : "false")        << ",\n"
          << "  \"wall_time_s\": "        << json_double(wall_time_s)                << ",\n"
          << "  \"solver_time_s\": "      << (solver_time_s > 0 ? json_double(solver_time_s) : "null") << ",\n"
          << "  \"nodes\": "              << (nodes       >= 0 ? std::to_string(nodes)        : "null") << ",\n"
          << "  \"lp_iterations\": "      << (lp_iterations >= 0 ? std::to_string(lp_iterations) : "null") << ",\n"
          << "  \"peak_memory_bytes\": "  << (peak_memory >= 0 ? std::to_string(peak_memory)  : "null") << ",\n"
          << "  \"notes\": "              << json_string(notes)                      << "\n"
          << "}\n";
        return o.str();
    }
};

// ── Solver core ───────────────────────────────────────────────────────────────

static Result run_cplex(const std::string& lp_file) {
    Result r;
    auto t0 = std::chrono::steady_clock::now();

    IloEnv env;
    try {
        IloModel      model(env);
        IloObjective  obj(env);
        IloNumVarArray vars(env);
        IloRangeArray  cons(env);
        IloCplex cplex(env);

        cplex.setOut(env.getNullStream());
        cplex.setWarning(env.getNullStream());

        cplex.setParam(IloCplex::Param::TimeLimit,                   TIME_LIMIT_S);
        cplex.setParam(IloCplex::Param::Threads,                     THREADS);
        cplex.setParam(IloCplex::Param::RandomSeed,                  SEED);
        cplex.setParam(IloCplex::Param::MIP::Tolerances::MIPGap,     REL_GAP);
        cplex.setParam(IloCplex::Param::MIP::Tolerances::AbsMIPGap,  0.0);

        try {
            cplex.importModel(model, lp_file.c_str(), obj, vars, cons);
        } catch (IloException& e) {
            r.notes       = std::string("parse error: ") + e.getMessage();
            r.status      = "error";
            r.termination = "parse_error";
            env.end();
            auto t1 = std::chrono::steady_clock::now();
            r.wall_time_s = std::chrono::duration<double>(t1 - t0).count();
            r.peak_memory = peak_rss_bytes();
            return r;
        }

        r.objective_sense = (obj.getSense() == IloObjective::Minimize) ? 1 : -1;

        cplex.extract(model);
        double cplex_t0 = cplex.getCplexTime();
        bool solved = cplex.solve();
        (void)solved;
        double cplex_t1 = cplex.getCplexTime();

        auto t1 = std::chrono::steady_clock::now();
        r.wall_time_s   = std::chrono::duration<double>(t1 - t0).count();
        r.solver_time_s = cplex_t1 - cplex_t0;
        r.nodes         = (long)cplex.getNnodes();
        r.lp_iterations = (long)cplex.getNiterations();
        r.peak_memory   = peak_rss_bytes();
        r.native_status = std::to_string(cplex.getCplexStatus());
        r.native_exit_code = 0;

        bool near_time_limit = r.wall_time_s >= TIME_LIMIT_S * 0.98;

        switch (cplex.getStatus()) {
        case IloAlgorithm::Optimal:
            r.status      = "optimal";
            r.termination = "normal";
            r.obj_val     = cplex.getObjValue();
            r.best_bound  = cplex.getBestObjValue();
            r.obj_valid   = r.bound_valid = true;
            break;

        case IloAlgorithm::Infeasible:
            r.status      = "infeasible";
            r.termination = "normal";
            break;

        case IloAlgorithm::Feasible:
            // Feasible but not proven optimal — hit time/node limit.
            r.status      = "feasible";
            r.termination = near_time_limit ? "time_limit" : "normal";
            r.obj_val     = cplex.getObjValue();
            r.obj_valid   = true;
            try { r.best_bound = cplex.getBestObjValue(); r.bound_valid = true; }
            catch (...) {}
            break;

        case IloAlgorithm::InfeasibleOrUnbounded:
            r.status      = "unknown";
            r.termination = "normal";
            r.notes       = "infeasible_or_unbounded";
            break;

        case IloAlgorithm::Unbounded:
            r.status      = "unknown";
            r.termination = "normal";
            r.notes       = "unbounded";
            break;

        default:
            // IloAlgorithm::Unknown — no solution, limit reached.
            r.status      = "unknown";
            r.termination = near_time_limit ? "time_limit" : "normal";
            try { r.best_bound = cplex.getBestObjValue(); r.bound_valid = true; }
            catch (...) {}
            break;
        }

    } catch (IloException& e) {
        r.notes            = std::string("IloException: ") + e.getMessage();
        r.status           = "error";
        r.termination      = "crash";
        r.native_exit_code = -1;
        auto t1 = std::chrono::steady_clock::now();
        r.wall_time_s = std::chrono::duration<double>(t1 - t0).count();
    } catch (std::exception& e) {
        r.notes            = std::string("std::exception: ") + e.what();
        r.status           = "error";
        r.termination      = "crash";
        auto t1 = std::chrono::steady_clock::now();
        r.wall_time_s = std::chrono::duration<double>(t1 - t0).count();
    }

    env.end();
    if (r.peak_memory < 0) r.peak_memory = peak_rss_bytes();
    return r;
}

// ── main ──────────────────────────────────────────────────────────────────────

static void usage(const char* prog) {
    std::cerr << "Usage: " << prog
              << " <lp_file> [--output <file>]"
              << " [--time-limit <s>] [--threads <n>]"
              << " [--seed <n>] [--rel-gap <f>]\n";
}

int main(int argc, char* argv[]) {
    if (argc < 2) { usage(argv[0]); return 2; }

    std::string lp_file;
    std::string out_path = "-";

    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if (a == "--output"     && i+1 < argc) { out_path    = argv[++i]; }
        else if (a == "--time-limit" && i+1 < argc) { TIME_LIMIT_S = std::stod(argv[++i]); }
        else if (a == "--threads"    && i+1 < argc) { THREADS     = std::stoi(argv[++i]); }
        else if (a == "--seed"       && i+1 < argc) { SEED        = std::stoi(argv[++i]); }
        else if (a == "--rel-gap"    && i+1 < argc) { REL_GAP     = std::stod(argv[++i]); }
        else if (a[0] != '-') { lp_file = a; }
        else { std::cerr << "Unknown option: " << a << "\n"; usage(argv[0]); return 2; }
    }
    if (lp_file.empty()) { std::cerr << "No LP file specified.\n"; usage(argv[0]); return 2; }

    Result r = run_cplex(lp_file);
    std::string json = r.to_json(lp_file);

    if (out_path == "-") {
        std::cout << json;
    } else {
        std::ofstream f(out_path);
        if (!f) { std::cerr << "Cannot write to " << out_path << "\n"; return 1; }
        f << json;
    }

    return (r.status == "error") ? 1 : 0;
}
