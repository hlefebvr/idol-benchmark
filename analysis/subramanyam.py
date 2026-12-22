"""
Protocol of the robust preset "subramanyam": comparison of idol with the code
of A. Subramanyam (2022), "A Lagrangian dual method for two-stage robust
optimization with binary uncertainties", Optimization and Engineering,
code https://github.com/Subramanyam-Lab/RobustOptLagrangianDual.jl at
commit cd5bfcb.

This module is the single definition of the cases, of the methods and of
their exact commands, and of how their outputs are normalized. It is used by
the task runner on the HPC (Python 3.9, standard library only), by the
collection step and by the website.

Cases: the idol-instances collections cflp_Subramanyam_2022 (facility
location with disruptions, continuous recourse) and srp_Subramanyam_2022
(staff rostering, mixed-integer recourse), every budgeted uncertainty set.
idol_cl solves the idol-instances files; the author's code builds the same
instances from its own data (CFLP) or generator (rostering).
"""

import csv
import json
import math
import re
from pathlib import Path

# ── Protocol constants ────────────────────────────────────────────────────────

TIME_LIMIT_S = 3600
THREADS = 1
# Tolerances of this experiment (maintainer decision): the defaults of the
# author's code, run_ccg(..., opt_tol = 1e-4, feas_tol = 1e-5), passed to idol_cl.
REL_GAP = 1e-4
FEASIBILITY_TOL = 1e-5
# Extra wall time granted to a task over TIME_LIMIT_S before the runner kills
# it: Julia start-up and the warm-up solve are outside the measured time.
WALL_GRACE_S = 900

# Both codes stop at a relative gap of 1e-4, so two "optimal" values may
# differ by up to about 1e-4 relative; a lower bound above an upper bound is a
# contradiction beyond the solvers' feasibility tolerances only.
OBJECTIVE_AGREE_REL = 2e-4
BOUND_AGREE_ABS = 1e-3
BOUND_AGREE_REL = 1e-6

AUTHOR_REPO = "https://github.com/Subramanyam-Lab/RobustOptLagrangianDual.jl"
AUTHOR_COMMIT = "cd5bfcb228799deee3b24aae869a8a0521953a63"

COLLECTIONS = {
    "cflp": "robust/collection/cflp_Subramanyam_2022",
    "srp": "robust/collection/srp_Subramanyam_2022",
}
# The author's CFLP subproblems write the disruptions in the technology matrix.
MODEL_DIR = {"cflp": "models/uncertain_technology_matrix", "srp": "models/uncertain_rhs"}
# Comparisons use the big-M values of the author's code (see idol-instances).
BOUND_FILE = "dual_bounds_Subramanyam_2022.txt"
SET_PATTERN = re.compile(r"^budgeted-(\d+)\.mps$")
SRP_PATTERN = re.compile(r"^srp_I(\d+)_J(\d+)_T(\d+)_(\d+)$")
SMOKE_CASES = ("cflp/Cap_F10_C10/k2", "srp/srp_I12_J3_T21_0/k1")
PROBLEMS = ("cflp", "srp")

# ── Methods ───────────────────────────────────────────────────────────────────
# "kind" is the code that runs a method, "pair" its counterpart (None when
# idol has no comparable method), "problems" the problems it is run on.

METHODS = {
    "idol-kkt": {
        "kind": "idol", "pair": "author-kkt", "label": "idol KKT-BigM", "problems": ("cflp",),
        "separation": {"cflp": "KKT-BigM"},
    },
    "idol-dual": {
        "kind": "idol", "pair": "author-dual", "label": "idol D-MILP", "problems": ("cflp",),
        "separation": {"cflp": "D-MILP"},
    },
    "idol-ald": {
        "kind": "idol", "pair": "author-lagrangian", "label": "idol ALD", "problems": ("cflp", "srp"),
        # Deferred penalty verification, as the author's code, which checks the
        # Lagrangian coefficient once the gap is closed; direct dualization of
        # the continuous recourse of CFLP, as the author's dual subproblem.
        "separation": {"cflp": "ALD/D-D", "srp": "ALD/D"},
    },
    "author-kkt": {
        "kind": "author", "pair": "idol-kkt", "label": "Subramanyam LinearizedKKT",
        "problems": ("cflp",), "subproblem": "LinearizedKKT",
    },
    "author-dual": {
        "kind": "author", "pair": "idol-dual", "label": "Subramanyam LinearizedDual",
        "problems": ("cflp",), "subproblem": "LinearizedDual",
    },
    "author-lagrangian": {
        "kind": "author", "pair": "idol-ald", "label": "Subramanyam LagrangianDual",
        "problems": ("cflp", "srp"), "subproblem": "LagrangianDual",
    },
}
IDOL_METHODS = [m for m, d in METHODS.items() if d["kind"] == "idol"]
AUTHOR_METHODS = [m for m, d in METHODS.items() if d["kind"] == "author"]
NOT_COMPARED = {
    "srp": "On rostering, only the author's LagrangianDual is compared, with idol ALD: the author's LinearizedKKT "
           "and LinearizedDual reformulate the continuous part of the mixed-integer recourse in the inner master "
           "problem of a nested CCG, which idol has no equivalent for (KKT-BigM and D-MILP require a continuous "
           "recourse), so they are not run.",
}


def applies(method, case):
    return case["problem"] in METHODS[method]["problems"]


def idol_command(method, case, inputs_root, idol_cl="idol_cl", json_output="result.json",
                 time_limit=TIME_LIMIT_S):
    """The exact idol_cl command for a method and a case (list of arguments)."""
    problem = case["problem"]
    instance_dir = Path(inputs_root) / COLLECTIONS[problem] / case["instance"]
    model_dir = instance_dir / MODEL_DIR[problem]
    separation = METHODS[method]["separation"][problem]
    command = [
        str(idol_cl), "robust", "solve", str(model_dir / "model.mps"),
        "--aux", str(model_dir / "stages.aux"),
        "--par", str(model_dir / "uncertainty.par"),
        "--unc", str(instance_dir / "uncertainty_sets" / case["uncertainty_set"]),
        "--solver", "Cplex",
        "--algorithm", "CCG",
        "--separation", separation,
        "--complete-recourse",
    ]
    if problem == "cflp":
        # Budgeted sets with an integer budget are totally unimodular polytopes.
        command += ["--zero-one-polytope"]
    if separation in ("KKT-BigM", "D-MILP"):
        command += ["--bound-provider", str(model_dir / BOUND_FILE)]
    command += [
        "--time-limit", str(time_limit),
        "--thread-limit", str(THREADS),
        "--tol-mip-relative-gap", repr(REL_GAP),
        "--tol-feasibility", repr(FEASIBILITY_TOL),
        "--json-output", str(json_output),
    ]
    return command


def author_command(method, case, julia="julia", env=".", json_output="result.json",
                   time_limit=TIME_LIMIT_S):
    """The exact command of the author's code, through the driver solve.jl of
    author_code/, run from the author's repository root."""
    return [
        str(julia), "--project=%s" % env, str(Path(env) / "solve.jl"),
        case["problem"], case["author_instance"], str(case["budget"]),
        METHODS[method]["subproblem"], "%.1f" % time_limit, repr(REL_GAP), repr(FEASIBILITY_TOL),
        str(json_output),
    ]


def command_template(method, problem):
    """The command with placeholders, as shown on the website. For idol_cl,
    $I is the instance folder of idol-instances and $M its model folder."""
    case = {"problem": problem, "instance": "<instance>", "uncertainty_set": "budgeted-<k>.mps",
            "budget": "<k>", "author_instance": "<data>" if problem == "cflp" else "<scale_time:scale_demand:seed>"}
    if METHODS[method]["kind"] == "idol":
        instance_dir = "<idol-instances>/%s/<instance>" % COLLECTIONS[problem]
        command = " ".join(idol_command(method, case, "<idol-instances>"))
        command = command.replace(instance_dir + "/" + MODEL_DIR[problem], "$M").replace(instance_dir, "$I")
        return "I=%s; M=$I/%s\n%s" % (instance_dir, MODEL_DIR[problem], command)
    return " ".join(author_command(method, case, env="<author_env>"))


METRIC_DEFINITIONS = {
    "master_solves": ("Master problem solves", True,
                      "Outer CCG master solves (idol: master_solves; author: iterations of run_ccg, one master "
                      "solve each)."),
    "scenarios_added": ("Scenarios added (idol)", False, "Scenarios added to the master problem."),
    "inner_iterations": ("Inner iterations (author, rostering)", False,
                         "Total iterations of the author's inner CCG over the second-stage integer decisions."),
}

# ── Cases ─────────────────────────────────────────────────────────────────────


def author_instance_for(problem, instance):
    """The author's identification of an idol-instances instance: the data file
    of the repository (CFLP) or the Rostering(budget, scale_time, scale_demand,
    seed) arguments (rostering)."""
    if problem == "cflp":
        return "data/CFLP/%s.txt" % instance
    n_i, n_j, n_t, seed = (int(v) for v in SRP_PATTERN.match(instance).groups())
    scale_demand, scale_time = n_i // 12, n_t // 21
    assert (12 * scale_demand, 3 * scale_demand, 21 * scale_time) == (n_i, n_j, n_t), instance
    return "%d:%d:%d" % (scale_time, scale_demand, seed)


def discover_cases(idol_instances_root):
    cases = []
    for problem in PROBLEMS:
        collection = Path(idol_instances_root) / COLLECTIONS[problem]
        for instance_dir in sorted(p for p in collection.iterdir() if p.is_dir()):
            for unc in sorted((instance_dir / "uncertainty_sets").glob("*.mps")):
                match = SET_PATTERN.match(unc.name)
                if not match:
                    continue
                budget = int(match.group(1))
                cases.append({
                    "case_id": "%s/%s/k%d" % (problem, instance_dir.name, budget),
                    "problem": problem,
                    "instance": instance_dir.name,
                    "uncertainty_set": unc.name,
                    "budget": budget,
                    "author_instance": author_instance_for(problem, instance_dir.name),
                })
    cases.sort(key=lambda c: (c["problem"], natural_key(c["instance"]), c["budget"]))
    return cases


def natural_key(text):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text)]


def input_files(case, idol_instances_root):
    """The idol-instances files a case reads, by manifest checksum column."""
    problem = case["problem"]
    instance_dir = Path(idol_instances_root) / COLLECTIONS[problem] / case["instance"]
    model_dir = instance_dir / MODEL_DIR[problem]
    files = {
        "sha256_model": model_dir / "model.mps",
        "sha256_stages": model_dir / "stages.aux",
        "sha256_par": model_dir / "uncertainty.par",
        "sha256_unc": instance_dir / "uncertainty_sets" / case["uncertainty_set"],
    }
    if problem == "cflp":
        files["sha256_bounds"] = model_dir / BOUND_FILE
    return files


MANIFEST_COLUMNS = ["case_id", "problem", "instance", "uncertainty_set", "budget", "author_instance", "smoke",
                    "sha256_model", "sha256_stages", "sha256_par", "sha256_unc", "sha256_bounds",
                    "sha256_author_data"]


def read_manifest(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


# ── Normalization ─────────────────────────────────────────────────────────────
# Canonical fields (same vocabulary as analysis/schema.py):
#   status       optimal | infeasible | feasible | unknown | error
#   termination  normal | time_limit | memory_limit | crash | other
#   objective    upper bound of the minimization, or None
#   bound        valid lower bound, or None
#   time_s       solve time measured by the code itself, or None

def finite_or_none(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def normalize_idol(json_path):
    """Canonical result from idol_cl --json-output."""
    data = json.loads(Path(json_path).read_text())
    result = data.get("result", {})
    native_status = result.get("status", "")
    reason = result.get("reason", "")
    status, termination = {
        ("Optimal", "Proved"): ("optimal", "normal"),
        ("Infeasible", "Proved"): ("infeasible", "normal"),
    }.get((native_status, reason), (None, None))
    if status is None:
        if reason == "TimeLimit":
            termination = "time_limit"
        elif reason == "MemoryLimit":
            termination = "memory_limit"
        else:
            termination = "crash" if native_status == "Fail" else "other"
        status = "feasible" if finite_or_none(result.get("best_objective")) is not None else "unknown"
    metrics = data.get("metrics", {})
    scenarios = [metrics.get(n) for n in ("feasibility_scenarios_added", "optimality_scenarios_added",
                                          "unified_scenarios_added")]
    return {
        "status": status,
        "termination": termination,
        "native_status": "%s (%s)" % (native_status, reason),
        "objective": finite_or_none(result.get("best_objective")),
        "bound": finite_or_none(result.get("best_bound")),
        "time_s": finite_or_none(result.get("time_seconds")),
        "metrics": {
            "master_solves": metrics.get("master_solves"),
            "scenarios_added": sum(scenarios) if all(v is not None for v in scenarios) else None,
            "inner_iterations": None,
        },
        "code_version": data.get("idol_version"),
    }


def author_gap(ub, lb):
    """The gap of the author's code (utilities.jl): (ub - lb) / ub."""
    return math.inf if not math.isfinite(ub) else (ub - lb) / ub


def normalize_author(json_path, time_limit=TIME_LIMIT_S):
    """Canonical result from the JSON written by author_code/solve.jl. run_ccg
    stops when the gap is at most opt_tol, when the time is exhausted, or when
    a master or subproblem solve terminates abnormally."""
    data = json.loads(Path(json_path).read_text())
    lb, ub = finite_or_none(data.get("lb")), finite_or_none(data.get("ub"))
    elapsed = finite_or_none(data.get("time_s"))
    if lb is not None and ub is not None and author_gap(ub, lb) <= data["opt_tol"]:
        status, termination = "optimal", "normal"
    else:
        termination = "time_limit" if elapsed is not None and elapsed >= time_limit else "other"
        status = "feasible" if ub is not None else "unknown"
    return {
        "status": status,
        "termination": termination,
        "native_status": "iterations %s, gap %s" % (data.get("iterations"),
                                                    "%.3g" % author_gap(ub, lb) if lb is not None and ub is not None
                                                    else "-"),
        "objective": ub,
        "bound": lb,
        "time_s": elapsed,
        "metrics": {
            "master_solves": data.get("iterations"),
            "scenarios_added": None,
            "inner_iterations": data.get("inner_iterations"),
        },
        "code_version": data.get("code_version"),
    }


def is_solved(result):
    return result.get("status") in ("optimal", "infeasible")


def relative_gap(result):
    """(objective - bound) / max(|objective|, 1), or None without both bounds."""
    if result.get("objective") is None or result.get("bound") is None:
        return None
    return max(0.0, result["objective"] - result["bound"]) / max(abs(result["objective"]), 1.0)


# ── Contradictions between methods ────────────────────────────────────────────
# Every problem is a minimization; a contradiction is reported without
# deciding which code is wrong.

def contradictions(results):
    """Contradictions among {method: canonical result} for one case."""
    found = []
    methods = sorted(results)
    for i, a in enumerate(methods):
        for b in methods[i + 1:]:
            ra, rb = results[a], results[b]
            if ra["status"] == "optimal" and rb["status"] == "optimal" \
                    and ra["objective"] is not None and rb["objective"] is not None \
                    and abs(ra["objective"] - rb["objective"]) \
                    > OBJECTIVE_AGREE_REL * max(abs(ra["objective"]), abs(rb["objective"]), 1.0):
                found.append(("objective_mismatch", a, b,
                              "optimal values %.10g and %.10g" % (ra["objective"], rb["objective"])))
            for x, y in ((a, b), (b, a)):
                rx, ry = results[x], results[y]
                if rx["status"] == "infeasible" and ry["objective"] is not None:
                    found.append(("feasibility", x, y,
                                  "%s proves infeasibility, %s has a solution of value %.10g"
                                  % (x, y, ry["objective"])))
                if rx["bound"] is not None and ry["objective"] is not None \
                        and rx["bound"] - ry["objective"] \
                        > BOUND_AGREE_ABS + BOUND_AGREE_REL * max(abs(rx["bound"]), abs(ry["objective"])):
                    found.append(("bound_violation", x, y,
                                  "lower bound %.10g of %s above the solution value %.10g of %s"
                                  % (rx["bound"], x, ry["objective"], y)))
    return found
