/**
 * idol branch-and-price adapter for the MILP/Striplib benchmark.
 *
 * Two configurations selected via --config:
 *
 *   bare:
 *     idol::Presets::BranchAndPriceBare — MostInfeasible / BestBound, no stabilisation.
 *     master LP: Cplex::ContinuousRelaxation, 1 thread, no logs
 *     pricing:   Cplex (MIP), 1 thread, no logs
 *     Frozen; never change without documentation and a new config_digest.
 *
 *   recommended:
 *     idol::Presets::BranchAndPrice — same base + Wentges(.4) stabilisation.
 *     Effective configuration recorded per revision in campaign_meta.json.
 *
 * File reading uses idol::Cplex::read_from_file (CPLEX C API, loaded dynamically
 * via dlopen) + DantzigWolfe::read_decomposition.  No Gurobi/GLPK/HiGHS needed.
 *
 * Unsupported settings (documented, not silently dropped):
 *   seed: not exposed by idol's optimizer API; CPLEX uses its internal default.
 *
 * JSON fields emitted map directly to ResultRow schema (analysis/schema.py).
 * Null means genuinely unavailable, never 0 for missing data.
 *
 * Exit code: 0 clean (including time limit, infeasible), 1 error, 2 bad usage.
 */

#include <idol/modeling.h>
#include <idol/mixed-integer/modeling/read_from_striplib.h>
#include <idol/mixed-integer/optimizers/wrappers/Cplex/Cplex.h>
#include <idol/mixed-integer/optimizers/branch-and-bound/Optimizers_BranchAndBound.h>
#include <idol/mixed-integer/optimizers/branch-and-bound/nodes/NodeWithCGInfo.h>
#include <idol/mixed-integer/optimizers/dantzig-wolfe/Optimizers_DantzigWolfeDecomposition.h>
#include <idol/mixed-integer/optimizers/presets/BranchAndPrice.h>
#include <idol/mixed-integer/optimizers/presets/BranchAndPriceBare.h>

#include <chrono>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iostream>
#include <limits>
#include <sstream>
#include <string>
#include <sys/resource.h>

using namespace idol;

// ── Benchmark protocol defaults ───────────────────────────────────────────────
static double TIME_LIMIT_S = 3600.0;
static int    THREADS       = 1;
static double REL_GAP       = 1e-4;

// ── Helpers ───────────────────────────────────────────────────────────────────

static long peak_rss_bytes() {
    struct rusage ru;
    if (getrusage(RUSAGE_SELF, &ru) != 0) return -1;
#ifdef __linux__
    return ru.ru_maxrss * 1024L;
#else
    return ru.ru_maxrss;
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

// Scan the first non-blank, non-comment lines of an LP file for "Maximize".
// LP format: first section header is "Minimize" or "Maximize" (case-insensitive).
// Returns +1 for minimization (default), -1 for maximization.
static int detect_obj_sense_lp(const std::string& lp_file) {
    std::ifstream f(lp_file);
    std::string line;
    int checked = 0;
    while (std::getline(f, line) && checked < 40) {
        // Skip blank lines and LP comments
        size_t i = 0;
        while (i < line.size() && std::isspace((unsigned char)line[i])) ++i;
        if (i == line.size() || line[i] == '\\' || line[i] == '*') continue;
        ++checked;
        // Case-insensitive check for "maximize" / "minimize"
        std::string lo;
        for (size_t j = i; j < line.size(); ++j)
            lo += (char)std::tolower((unsigned char)line[j]);
        if (lo.find("maximize") != std::string::npos) return -1;
        if (lo.find("minimize") != std::string::npos) return  1;
    }
    return 1; // LP default is minimization
}

// ── Normalized status/termination mapping ────────────────────────────────────

static std::string norm_status(SolutionStatus s) {
    switch (s) {
        case Optimal:    return "optimal";
        case Infeasible: return "infeasible";
        case Feasible:   return "feasible";
        case Unknown:    return "unknown";   // time/iter limit, no primal found
        case InfOrUnbnd: return "unknown";
        case Unbounded:  return "unknown";
        default:         return "error";     // Loaded or unexpected
    }
}

static std::string norm_termination(SolutionStatus s, SolutionReason r) {
    switch (r) {
        case Proved:       return "normal";
        case TimeLimit:    return "time_limit";
        case IterLimit:    return "iteration_limit";
        case MemoryLimit:  return "memory_limit";
        case NodeLimit:    return "node_limit";
        case Numerical:
        case Cycling:      return "numerical";
        case SolutionLimit:return "time_limit";
        case Interrupted:  return "interrupted";
        case ObjLimit:     return "normal";
        case NotSpecified:
            if (s == Optimal || s == Infeasible) return "normal";
            return "time_limit";   // B&P most commonly hits time limit
        default:           return "normal";
    }
}

// ── Result struct ─────────────────────────────────────────────────────────────

struct Result {
    std::string method_id;        // "idol-bap-bare" or "idol-bap-recommended"
    std::string config_label;     // human-readable config summary
    std::string status       = "error";
    std::string termination  = "crash";
    std::string native_status;    // idol SolutionStatus::* as string
    std::string native_reason;    // idol SolutionReason::* as string
    int         objective_sense = 1;
    bool        obj_valid        = false;
    bool        bound_valid      = false;
    double      obj_val          = 0.0;
    double      best_bound       = 0.0;
    double      wall_time_s      = 0.0;
    double      solver_time_s    = 0.0;
    long        nodes            = -1;
    long        bp_iterations    = -1;
    long        peak_memory      = -1;
    std::string notes;

    std::string to_json(const std::string& lp_file, const std::string& dec_file) const {
        std::ostringstream o;
        o << "{\n"
          << "  \"method_id\": "             << json_string(method_id)             << ",\n"
          << "  \"lp_file\": "               << json_string(lp_file)               << ",\n"
          << "  \"dec_file\": "              << json_string(dec_file)              << ",\n"
          << "  \"config_label\": "          << json_string(config_label)          << ",\n"
          << "  \"objective_sense\": "       << objective_sense                    << ",\n"
          << "  \"native_status\": "         << json_string(native_status)         << ",\n"
          << "  \"native_reason\": "         << json_string(native_reason)         << ",\n"
          << "  \"native_exit_code\": "      << 0                                  << ",\n"
          << "  \"status\": "                << json_string(status)                << ",\n"
          << "  \"termination\": "           << json_string(termination)           << ",\n"
          << "  \"objective_value\": "       << (obj_valid   ? json_double(obj_val)    : "null") << ",\n"
          << "  \"objective_value_valid\": " << (obj_valid   ? "true" : "false")   << ",\n"
          << "  \"best_bound\": "            << (bound_valid ? json_double(best_bound) : "null") << ",\n"
          << "  \"best_bound_valid\": "      << (bound_valid ? "true" : "false")   << ",\n"
          << "  \"wall_time_s\": "           << json_double(wall_time_s)           << ",\n"
          << "  \"solver_time_s\": "         << (solver_time_s >= 0 ? json_double(solver_time_s) : "null") << ",\n"
          << "  \"nodes\": "                 << (nodes         >= 0 ? std::to_string(nodes)         : "null") << ",\n"
          << "  \"lp_iterations\": "         << "null"                             << ",\n"
          << "  \"bp_iterations\": "         << (bp_iterations >= 0 ? std::to_string(bp_iterations) : "null") << ",\n"
          << "  \"peak_memory_bytes\": "     << (peak_memory >= 0 ? std::to_string(peak_memory) : "null") << ",\n"
          << "  \"notes\": "                 << json_string(notes)                 << "\n"
          << "}\n";
        return o.str();
    }
};

// ── Solver core ───────────────────────────────────────────────────────────────

static Result run_idol_bap(const std::string& lp_file,
                           const std::string& dec_file,
                           bool use_wentges,
                           bool verbose = false) {
    Result r;
    r.method_id = use_wentges ? "idol-bap-recommended" : "idol-bap-bare";
#ifdef IDOL_USE_CGL
    const char* cut_label = ", CGL cuts (Cover+FlowCover+ZeroHalf+MIR+ResidualCap)";
#else
    const char* cut_label = "";
#endif
    r.config_label = use_wentges
        ? std::string("BranchAndPrice: MostInfeasible/BestBound + Wentges(.4) + IntegerMaster(freq=10,depth=30,tlim=30s)") + cut_label + ", Cplex LP/MIP, 1 thread"
        : std::string("BranchAndPrice: MostInfeasible/BestBound, no stabilization") + cut_label + ", Cplex LP/MIP, 1 thread";

    if (!Cplex::is_available()) {
        r.notes = "CPLEX dynamic library not found (set IDOL_CPLEX_PATH or CPLEX_STUDIO_DIR)";
        return r;
    }

    r.objective_sense = detect_obj_sense_lp(lp_file);
    // For maximization, idol internally negates the objective to minimize.
    // flip converts internal min-sense values back to original problem sense.
    const double flip = (r.objective_sense == 1) ? 1.0 : -1.0;

    auto t0 = std::chrono::steady_clock::now();

    try {
        Env env;

        // Read LP and decomposition using idol's CPLEX-based reader.
        // DantzigWolfe::read_from_striplib calls Model::read_from_file which
        // requires Gurobi/GLPK/HiGHS; use Cplex::read_from_file instead.
        Model model = Cplex::read_from_file(env, lp_file);
        Annotation<unsigned int> decomp = DantzigWolfe::read_decomposition(model, dec_file);

        // ── Build optimizer ───────────────────────────────────────────────────
        // verbose=true: idol logs to stdout (SLURM captures to .out).
        // JSON output must go to --output <file>, not stdout, when verbose is on.
        const auto master  = Cplex::ContinuousRelaxation()
                                 .with_logs(verbose)
                                 .with_thread_limit((unsigned int)THREADS);
        const auto pricing = Cplex()
                                 .with_logs(verbose)
                                 .with_thread_limit((unsigned int)THREADS);

        if (use_wentges) {
            auto alg = Presets::BranchAndPrice(decomp, master, pricing)
                           .with_logs(verbose)
                           .with_time_limit(TIME_LIMIT_S)
                           .with_tol_mip_relative_gap(REL_GAP)
                           .with_tol_mip_absolute_gap(0.0)
                           .with_thread_limit((unsigned int)THREADS);
            model.use(alg);
        } else {
            auto alg = Presets::BranchAndPriceBare(decomp, master, pricing)
                           .with_logs(verbose)
                           .with_time_limit(TIME_LIMIT_S)
                           .with_tol_mip_relative_gap(REL_GAP)
                           .with_tol_mip_absolute_gap(0.0)
                           .with_thread_limit((unsigned int)THREADS);
            model.use(alg);
        }

        model.optimize();

        auto t1 = std::chrono::steady_clock::now();
        r.wall_time_s   = std::chrono::duration<double>(t1 - t0).count();
        r.solver_time_s = model.optimizer().time().count();
        r.peak_memory   = peak_rss_bytes();

        const SolutionStatus s = model.get_status();
        const SolutionReason reason = model.get_reason();

        r.native_status = [&]() {
            std::ostringstream ss; ss << s; return ss.str();
        }();
        r.native_reason = [&]() {
            std::ostringstream ss; ss << reason; return ss.str();
        }();

        r.status      = norm_status(s);
        r.termination = norm_termination(s, reason);

        // Convert internal (always min) values to original problem sense.
        const double raw_obj   = model.get_best_obj();
        const double raw_bound = model.get_best_bound();

        // CPLEX uses ±1e30 / ±1e20 as internal "no bound" sentinels.
        // std::isfinite(1e20) == true, so guard explicitly.
        // Write to r immediately so the values survive any later exception.
        static constexpr double CPLEX_INF_SENTINEL = 1e19;
        r.obj_valid   = (s == Optimal || s == Feasible)
                        && std::isfinite(raw_obj)
                        && std::abs(raw_obj) < CPLEX_INF_SENTINEL;
        r.bound_valid = std::isfinite(raw_bound)
                        && std::abs(raw_bound) < CPLEX_INF_SENTINEL;

        if (r.obj_valid)   r.obj_val    = raw_obj   * flip;
        if (r.bound_valid) r.best_bound = raw_bound * flip;
        // (node count and peak_memory written further below)

        // Node and B&P iteration counts via the B&B and DW optimizer APIs.
        const auto* bab = dynamic_cast<
            const Optimizers::BranchAndBound<NodeWithCGInfo>*>(&model.optimizer());
        if (bab) {
            r.nodes = (long)bab->n_created_nodes();
            // CG iteration count lives on the DW optimizer, accessed via the
            // relaxation model (the node sub-problem) of the B&B.
            const auto* dw = dynamic_cast<
                const Optimizers::DantzigWolfeDecomposition*>(
                    &bab->relaxation().optimizer());
            if (dw) r.bp_iterations = (long)dw->n_cg_iterations();
        }

    } catch (const std::exception& e) {
        auto t1 = std::chrono::steady_clock::now();
        r.wall_time_s = std::chrono::duration<double>(t1 - t0).count();
        r.status      = "error";
        r.termination = "crash";
        r.notes       = std::string("exception: ") + e.what();
        if (r.peak_memory < 0) r.peak_memory = peak_rss_bytes();
        // r.bound_valid / r.obj_valid may already be set if the exception fired
        // after those fields were written (see incremental writes above).
        return r;
    }

    if (r.peak_memory < 0) r.peak_memory = peak_rss_bytes();
    return r;
}

// ── main ──────────────────────────────────────────────────────────────────────

static void usage(const char* prog) {
    std::cerr << "Usage: " << prog
              << " <lp_file> <dec_file> --config <bare|recommended>"
              << " [--output <file>]"
              << " [--time-limit <s>] [--threads <n>]"
              << " [--rel-gap <f>]\n"
              << "Note: --seed is not supported by idol's optimizer API.\n";
}

int main(int argc, char* argv[]) {
    if (argc < 2) { usage(argv[0]); return 2; }

    std::string lp_file, dec_file, config_str;
    std::string out_path = "-";
    bool verbose = false;

    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if      (a == "--output"     && i+1 < argc) { out_path    = argv[++i]; }
        else if (a == "--config"     && i+1 < argc) { config_str  = argv[++i]; }
        else if (a == "--time-limit" && i+1 < argc) { TIME_LIMIT_S = std::stod(argv[++i]); }
        else if (a == "--threads"    && i+1 < argc) { THREADS     = std::stoi(argv[++i]); }
        else if (a == "--rel-gap"    && i+1 < argc) { REL_GAP     = std::stod(argv[++i]); }
        else if (a == "--verbose")                  { verbose     = true; }
        else if (a == "--seed"       && i+1 < argc) {
            ++i; // consume the seed value
            std::cerr << "Warning: --seed is not supported by idol's optimizer API; ignoring.\n";
        }
        else if (a[0] != '-') {
            if (lp_file.empty())       lp_file  = a;
            else if (dec_file.empty()) dec_file = a;
            else { std::cerr << "Unexpected positional argument: " << a << "\n"; usage(argv[0]); return 2; }
        }
        else { std::cerr << "Unknown option: " << a << "\n"; usage(argv[0]); return 2; }
    }

    if (lp_file.empty())   { std::cerr << "No LP file specified.\n";  usage(argv[0]); return 2; }
    if (dec_file.empty())  { std::cerr << "No .dec file specified.\n"; usage(argv[0]); return 2; }
    if (config_str.empty()){ std::cerr << "No --config specified.\n";  usage(argv[0]); return 2; }
    if (config_str != "bare" && config_str != "recommended") {
        std::cerr << "Unknown config '" << config_str << "': use bare or recommended.\n";
        return 2;
    }

    const bool use_wentges = (config_str == "recommended");
    if (verbose && out_path == "-") {
        std::cerr << "Warning: --verbose with output to stdout mixes logs into JSON. "
                     "Use --output <file> when enabling verbose.\n";
    }
    Result r = run_idol_bap(lp_file, dec_file, use_wentges, verbose);

    std::string json = r.to_json(lp_file, dec_file);
    if (out_path == "-") {
        std::cout << json;
    } else {
        std::ofstream f(out_path);
        if (!f) { std::cerr << "Cannot write to " << out_path << "\n"; return 1; }
        f << json;
    }

    // Exit 1 only for genuine solver errors (crash path).
    // Resource-limit terminations (unknown/time_limit) are valid results, not errors.
    return (r.status == "error" && r.termination == "crash") ? 1 : 0;
}
