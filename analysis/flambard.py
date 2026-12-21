"""
Protocol of the robust preset "flambard": validation of idol against
Flambard, Arslan and Detienne (2026), "A semi-infinite constraint generation
algorithm for two-stage robust optimization problems", INFORMS Journal on
Computing, code https://github.com/INFORMSJoC/2025.1491 at commit a2fba17.

This module is the single definition of the cases, of the four methods and
of their exact commands, and of how their outputs are normalized. It is used
by the task runner on the HPC (Python 3.9, standard library only), by the
collection step and by the website.

Cases: every integer-budget uncertainty set (Gamma, Delta integers) of the
idol-instances collections fltp_Flambard_et_al_2026 (facility location,
complete recourse) and ndp_Flambard_et_al_2026 (network design, feasibility
only). idol_cl solves the idol-instances files; the authors' code solves the
same cases from its own data files.
"""

import csv
import json
import math
import re
from pathlib import Path

# ── Protocol constants ────────────────────────────────────────────────────────

TIME_LIMIT_S = 3600
THREADS = 1
SEED = 0
# Tolerances of this experiment only (maintainer decision): those of the
# authors' code, passed explicitly to both codes.
MIP_REL_GAP = 0.0
MIP_ABS_GAP = 1e-4
# Extra wall time granted to a task over TIME_LIMIT_S before the runner kills
# it: Julia start-up and the authors' warm-up run are outside their measured time.
WALL_GRACE_S = 900

# Two optimal values agree when they differ by at most
# AGREE_ABS + AGREE_REL * max(|a|, |b|). The solvers stop at an absolute gap
# of 1e-4, and CPLEX solves each subproblem up to its own feasibility
# tolerance (1e-6), which, on objectives of order 1e6, is not below 1e-4.
AGREE_ABS = 1e-3
AGREE_REL = 1e-6

AUTHOR_REPO = "https://github.com/INFORMSJoC/2025.1491.git"
AUTHOR_COMMIT = "a2fba17"

COLLECTIONS = {
    "fltp": "robust/collection/fltp_Flambard_et_al_2026",
    "ndp": "robust/collection/ndp_Flambard_et_al_2026",
}
MODEL_DIR = "models/uncertain_rhs_and_technology_matrix"
SET_PATTERN = re.compile(r"^disruption_demand-G(\d+)-D(\d+)\.mps$")
SMOKE_CASES = (
    "fltp/RCLP_10_10_1/G2-D3",
    "fltp/RCLP_10_10_2/G0-D3",
    "ndp/giul39_5_K1/G1-D1",
)

# ── Methods ───────────────────────────────────────────────────────────────────
# Each method compares an algorithm of the authors with the closest idol_cl
# configuration. "kind" is the code that runs it; "pair" names its counterpart.

METHODS = {
    "idol-ccg": {
        "kind": "idol", "pair": "flambard-ccg", "label": "idol CCG (D-MILP)",
        "algorithm": "CCG",
    },
    "idol-sicg": {
        "kind": "idol", "pair": "flambard-sicg", "label": "idol SICG PE+CS (D-MILP)",
        "algorithm": "SICG",
    },
    "flambard-ccg": {
        "kind": "flambard", "pair": "idol-ccg", "label": "Flambard et al. CCG",
        "algorithm": "CCG",
    },
    "flambard-sicg": {
        "kind": "flambard", "pair": "idol-sicg", "label": "Flambard et al. SICG (PE+CS)",
        "algorithm": "SICG",
    },
}
IDOL_METHODS = [m for m, d in METHODS.items() if d["kind"] == "idol"]
FLAMBARD_METHODS = [m for m, d in METHODS.items() if d["kind"] == "flambard"]

# Separation of the authors' code: the dual formulation of each problem;
# P_* for feasibility-only network design, Q_* for facility location.
FLAMBARD_FORMULATION = {"fltp": "Q_Dual", "ndp": "P_Dual"}
FLAMBARD_PROBLEM = {"fltp": "Facility", "ndp": "Network"}


def idol_command(method, case, inputs_root, idol_cl="idol_cl", json_output="result.json",
                 time_limit=TIME_LIMIT_S):
    """The exact idol_cl command for a method and a case (list of arguments)."""
    instance_dir = Path(inputs_root) / COLLECTIONS[case["problem"]] / case["instance"]
    model_dir = instance_dir / MODEL_DIR
    command = [
        str(idol_cl), "robust", "solve", str(model_dir / "model.mps"),
        "--aux", str(model_dir / "stages.aux"),
        "--par", str(model_dir / "uncertainty.par"),
        "--unc", str(instance_dir / "uncertainty_sets" / case["uncertainty_set"]),
        "--solver", "Cplex",
        "--algorithm", METHODS[method]["algorithm"],
        "--separation", "D-MILP",
        # The integer-budget sets are totally unimodular polytopes.
        "--zero-one-polytope",
    ]
    if case["problem"] == "fltp":
        command += ["--complete-recourse", "--bound-provider", str(model_dir / "dual_bounds.txt")]
    else:
        # As P_Dual: the largest violation of the capacity rows only (the rows with first-stage variables), so
        # that the arc duals sum to at most one. The potentials of the flow-conservation rows then lie in [-1, 1]
        # (shortest-path distances from the source under the arc duals), the big-M of P_Dual.
        command += ["--separation-type", "feasibility", "--violation-norm", "linf",
                    "--elastic-rows", "linking", "--bound-provider", "1"]
    if METHODS[method]["algorithm"] == "SICG":
        command += ["--pooled-separation", "on", "--cut-selection", "on",
                    "--pool-expansion", "on", "--mountain-climbing", "off"]
    command += [
        "--time-limit", str(time_limit),
        "--thread-limit", str(THREADS),
        "--tol-mip-relative-gap", repr(MIP_REL_GAP),
        "--tol-mip-absolute-gap", repr(MIP_ABS_GAP),
        "--json-output", str(json_output),
    ]
    return command


def flambard_command(method, case, julia="julia", time_limit=TIME_LIMIT_S):
    """The exact command of the authors' code; it runs from their repository root."""
    problem = case["problem"]
    command = [
        str(julia), "--project=.", "src/main.jl",
        "--problem_type", FLAMBARD_PROBLEM[problem],
        "--filename", "data/" + case["author_data"],
    ]
    if problem == "ndp":
        command += ["--K", str(case["author_K"])]
    command += [
        "--G", "%.1f" % float(case["gamma"]),
        "--D", "%.1f" % float(case["delta"]),
        "--solution_method", METHODS[method]["algorithm"],
        "--subproblem_formulation", FLAMBARD_FORMULATION[problem],
        "--solver", "CPLEX",
        "--seed", str(SEED),
        "--time_limit_meth", "%.1f" % time_limit,
        # No time beyond the budget to re-evaluate the incumbent at the time limit.
        "--time_limit_post", "0.0",
        "--relative_tolerance", repr(MIP_REL_GAP),
        "--absolute_tolerance", repr(MIP_ABS_GAP),
        "--verbose_print", "0",
    ]
    return command


def flambard_result_file(case, method):
    """Name of the file the authors' code writes in its results/ folder (see save_result)."""
    gamma, delta = "%.1f" % float(case["gamma"]), "%.1f" % float(case["delta"])
    suffix = "%s_%s_%s_%s_%d.txt" % (gamma, delta, METHODS[method]["algorithm"],
                                     FLAMBARD_FORMULATION[case["problem"]], SEED)
    if case["problem"] == "fltp":
        ident = case["instance"][len("RCLP_"):]
        n_warehouses, n_clients = ident.split("_")[:2]
        return "RES_Facility_%s_%d_%s" % (ident, int(n_warehouses) + int(n_clients), suffix)
    network = case["author_data"][:-len(".txt")]
    return "RES_Network_%s_%s_%s" % (network, case["author_K"], suffix)


# Metrics whose definition is the same in both codes; the others are recorded
# with their own definition but not compared.
METRIC_DEFINITIONS = {
    "master_solves": ("Master problem solves", True,
                      "Number of master MILP solves (idol: master_solves; authors: number of "
                      "master_model calls)."),
    "scenarios_added": ("Scenarios added (idol)", False,
                        "Scenarios added to the master problem or the pool by exact separation."),
    "exact_separations": ("Exact separations (authors)", False,
                          "Number of subproblem_model (separation MILP) solves; idol does not "
                          "report this count."),
    "cuts": ("Cuts (SICG)", False,
             "idol: Benders cuts in the master; authors: constraints added in master_SICG."),
    "recourse_solves": ("Recourse LP solves", False,
                        "idol: recourse LPs of pooled separation; authors: primal second-stage "
                        "model solves."),
    "master_time_s": ("Master time (s)", False, "Time in master problem solves."),
    "separation_time_s": ("Separation time (s)", False,
                          "idol: all separation, pooled LPs included; authors: separation MILPs only."),
}


def command_template(method, problem):
    """The command with placeholders, as shown on the website. For idol_cl,
    $I is the instance folder of idol-instances and $M its model folder."""
    case = {"problem": problem, "instance": "<instance>", "uncertainty_set": "<set>.mps",
            "author_data": "<data>.txt", "author_K": "<K>", "gamma": 0, "delta": 0}
    if METHODS[method]["kind"] == "idol":
        instance_dir = "<idol-instances>/%s/<instance>" % COLLECTIONS[problem]
        command = " ".join(idol_command(method, case, "<idol-instances>", json_output="result.json"))
        command = command.replace(instance_dir + "/" + MODEL_DIR, "$M").replace(instance_dir, "$I")
        return "I=%s; M=$I/%s\n%s" % (instance_dir, MODEL_DIR, command)
    command = flambard_command(method, case)
    for i, option in enumerate(command[:-1]):
        if option in ("--G", "--D"):
            command[i + 1] = "<Gamma>" if option == "--G" else "<Delta>"
    return " ".join(command)


# ── Cases ─────────────────────────────────────────────────────────────────────

def author_data_for(problem, instance):
    """The authors' data file and demand count K of an idol-instances instance."""
    if problem == "fltp":
        return instance + ".txt", ""
    network, k = instance.rsplit("_K", 1)
    return network + ".txt", k


def discover_cases(idol_instances_root):
    """All integer-budget cases of the two collections, in a fixed order."""
    cases = []
    for problem in ("fltp", "ndp"):
        collection = Path(idol_instances_root) / COLLECTIONS[problem]
        for instance_dir in sorted(p for p in collection.iterdir() if p.is_dir()):
            for unc in sorted((instance_dir / "uncertainty_sets").glob("*.mps")):
                match = SET_PATTERN.match(unc.name)
                if not match:
                    continue
                gamma, delta = int(match.group(1)), int(match.group(2))
                author_data, author_k = author_data_for(problem, instance_dir.name)
                cases.append({
                    "case_id": "%s/%s/G%d-D%d" % (problem, instance_dir.name, gamma, delta),
                    "problem": problem,
                    "instance": instance_dir.name,
                    "uncertainty_set": unc.name,
                    "gamma": gamma,
                    "delta": delta,
                    "author_data": author_data,
                    "author_K": author_k,
                })
    cases.sort(key=lambda c: (c["problem"], natural_key(c["instance"]), c["gamma"], c["delta"]))
    return cases


def natural_key(text):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text)]


def input_files(case, idol_instances_root):
    """The idol-instances files a case reads, by manifest checksum column."""
    instance_dir = Path(idol_instances_root) / COLLECTIONS[case["problem"]] / case["instance"]
    model_dir = instance_dir / MODEL_DIR
    files = {
        "sha256_model": model_dir / "model.mps",
        "sha256_stages": model_dir / "stages.aux",
        "sha256_par": model_dir / "uncertainty.par",
        "sha256_unc": instance_dir / "uncertainty_sets" / case["uncertainty_set"],
    }
    if case["problem"] == "fltp":
        files["sha256_dual_bounds"] = model_dir / "dual_bounds.txt"
    return files


MANIFEST_COLUMNS = ["case_id", "problem", "instance", "uncertainty_set", "gamma", "delta",
                    "author_data", "author_K", "smoke", "sha256_model", "sha256_stages",
                    "sha256_par", "sha256_unc", "sha256_dual_bounds", "sha256_author_data"]


def read_manifest(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


# ── Normalization ─────────────────────────────────────────────────────────────
# Canonical fields (same vocabulary as analysis/schema.py):
#   status       optimal | infeasible | feasible | unknown | error
#   termination  normal | time_limit | memory_limit | crash | ...
#   objective    upper bound of the minimization (value of the incumbent), or None
#   bound        valid lower bound, or None
#   time_s       solve time measured by the code itself, or None
#   metrics      only counts whose definition is known; None when unavailable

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
    return {
        "status": status,
        "termination": termination,
        "native_status": "%s (%s)" % (native_status, reason),
        "numerical_warning": False,
        "objective": finite_or_none(result.get("best_objective")),
        "bound": finite_or_none(result.get("best_bound")),
        "time_s": finite_or_none(result.get("time_seconds")),
        "metrics": {
            "master_solves": metrics.get("master_solves"),
            "scenarios_added": sum_or_none(metrics, ["feasibility_scenarios_added",
                                                     "optimality_scenarios_added",
                                                     "unified_scenarios_added"]),
            "cuts": metrics.get("benders_cuts"),
            "recourse_solves": metrics.get("recourse_solves"),
            "master_time_s": metrics.get("master_time_seconds"),
            "separation_time_s": metrics.get("separation_time_seconds"),
        },
        "code_version": data.get("idol_version"),
    }


def sum_or_none(metrics, names):
    values = [metrics.get(n) for n in names]
    return sum(values) if all(v is not None for v in values) else None


FLAMBARD_FIELDS = [
    "problem_type", "instance", "size_1", "size_2", "size_3", "gamma", "delta",
    "solution_method", "subproblem_formulation", "seed", "status", "primal", "primal_plus",
    "primal_post", "dual", "solution_time", "master_time", "master_solves", "subproblem_time",
    "subproblem_solves", "second_stage_time", "second_stage_solves", "ssp_realization_fixed_time",
    "ssp_realization_fixed_solves", "ssp_duals_fixed_time", "ssp_duals_fixed_solves",
    "sicg_constraints_added", "sicg_realizations_added", "post_time", "post_solves",
]


def normalize_flambard(result_path):
    """Canonical result from the authors' results/RES_*.txt line."""
    line = Path(result_path).read_text().strip()
    values = [v.strip() for v in line.split(";")]
    if len(values) != len(FLAMBARD_FIELDS):
        raise ValueError("expected %d fields, found %d" % (len(FLAMBARD_FIELDS), len(values)))
    row = dict(zip(FLAMBARD_FIELDS, values))
    native = row["status"]
    warning = "NUMERICAL INSTABILITIES" in native
    if native.startswith("OPTIMAL"):
        status, termination = "optimal", "normal"
    elif native.startswith("INFEASIBLE"):
        status, termination = "infeasible", "normal"
    elif native == "TIME_LIM":
        termination = "time_limit"
        status = "feasible" if finite_or_none(row["primal"]) is not None else "unknown"
    else:
        status, termination = "unknown", "other"

    def count(name):
        value = finite_or_none(row[name])
        return int(value) if value is not None else None

    return {
        "status": status,
        "termination": termination,
        "native_status": native,
        "numerical_warning": warning,
        "objective": finite_or_none(row["primal"]),
        "bound": finite_or_none(row["dual"]),
        "time_s": finite_or_none(row["solution_time"]),
        "metrics": {
            "master_solves": count("master_solves"),
            "exact_separations": count("subproblem_solves"),
            "cuts": count("sicg_constraints_added") if row["solution_method"] == "SICG" else None,
            "recourse_solves": count("second_stage_solves"),
            "master_time_s": finite_or_none(row["master_time"]),
            "separation_time_s": finite_or_none(row["subproblem_time"]),
        },
        "code_version": None,
    }


def is_solved(result):
    return result.get("status") in ("optimal", "infeasible")


def values_agree(a, b):
    return abs(a - b) <= AGREE_ABS + AGREE_REL * max(abs(a), abs(b))


# ── Contradictions between methods ────────────────────────────────────────────
# Every problem is a minimization: "objective" is an upper bound (the value
# of a robust feasible first stage) and "bound" a lower bound. A
# contradiction is reported without deciding which code is wrong.

def contradictions(results):
    """Contradictions among {method: canonical result} for one case."""
    found = []
    methods = sorted(results)
    for i, a in enumerate(methods):
        for b in methods[i + 1:]:
            ra, rb = results[a], results[b]
            if ra["status"] == "optimal" and rb["status"] == "optimal" \
                    and ra["objective"] is not None and rb["objective"] is not None \
                    and not values_agree(ra["objective"], rb["objective"]):
                found.append(("objective_mismatch", a, b,
                              "optimal values %.10g and %.10g" % (ra["objective"], rb["objective"])))
            for x, y in ((a, b), (b, a)):
                rx, ry = results[x], results[y]
                if rx["status"] == "infeasible" and ry["objective"] is not None:
                    found.append(("feasibility", x, y,
                                  "%s proves infeasibility, %s has a solution of value %.10g"
                                  % (x, y, ry["objective"])))
                if rx["bound"] is not None and ry["objective"] is not None \
                        and rx["bound"] > ry["objective"] \
                        and not values_agree(rx["bound"], ry["objective"]):
                    found.append(("bound_violation", x, y,
                                  "lower bound %.10g of %s above the solution value %.10g of %s"
                                  % (rx["bound"], x, ry["objective"], y)))
    return found


def relative_gap(result):
    """(objective - bound) / max(|objective|, 1), or None without both bounds."""
    if result.get("objective") is None or result.get("bound") is None:
        return None
    return max(0.0, result["objective"] - result["bound"]) / max(abs(result["objective"]), 1.0)
