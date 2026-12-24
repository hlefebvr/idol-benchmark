"""
Protocol of the robust preset "lefebvre": validation of idol against the codes
of H. Lefebvre, E. Malaguti and M. Monaci (2024), "Adjustable robust
optimization with discrete uncertainty", INFORMS Journal on Computing 36(1),
and against the column-and-constraint generation (CCG) code the paper
compares with.

This module is the single definition of the cases, of the methods and of
their exact commands, and of how their outputs are normalized. It is used by
the task runner on the HPC (Python 3.9, standard library only), by the
collection step and by the website.

Cases: the idol-instances collections mkp_Lefebvre_et_al_2024 (multiple
knapsack with uncertain weights, n in {10, 15}, budgets 1 to 4) and
flp_Lefebvre_et_al_2024 (facility location with facility disruptions,
budgets 2 to 4), the experiments of Sections 5.1.2 and 5.2 of the paper.
idol_cl solves the idol-instances files; the authors' codes read the raw
files the collections are generated from.

The authors' branch-and-cut codes solve every budget of an instance in one
run, each with its own time limit of 3600 s: their task is an instance, not a
case (see TASK_UNIT).
"""

import csv
import json
import math
import re
from pathlib import Path

# ── Protocol constants ────────────────────────────────────────────────────────

TIME_LIMIT_S = 3600
THREADS = 1
# The stopping gap of the authors' branch-and-cut codes (idol 67113f72:
# ToleranceForRelativeGapMIP; state_opt_cpp: the same default), passed to
# idol_cl; the CCG code stops at its default opt_tol = 1e-4.
REL_GAP = 1e-4
FEASIBILITY_TOL = 1e-5
# Extra wall time granted to a run over its time limits before the runner
# kills it: start-up, Julia compilation and the CCG warm-up are not measured.
WALL_GRACE_S = 900

OBJECTIVE_AGREE_REL = 2e-4
BOUND_AGREE_ABS = 1e-3
BOUND_AGREE_REL = 1e-6
# The authors' branch-and-cut codes print their values with the default
# precision of C++ streams, 6 significant digits: half a unit of the last one.
PRINTED_REL = {"author-bc": 5e-6}

GITHUB = "https://github.com/hlefebvr/%s.git"
# Reference code, at the commits that produced the paper's results (private
# repositories: setup.sh clones them on the local machine and stages them).
AUTHOR_REPOS = {
    "adjustbale_multiple_knapsack": "3ab4ef54bc09f200ffb5cacd6081fcffce168d34",
    "state_opt_cpp": "891f0ae85ef4fd70d45431d2aa0b2f16fd40040b",
    "state_machine_cpp": "53186f1e434f53944585195195ce150c3c6a5a0e",
    "AC_AdjustableRobustOptimizationWithBinaryUncertainty": "5c2582f44a77732e112f675dbc9bd5006cb183d8",
    "compare_RobustOptLagrangianDual.jl": "ab06f6e8527d8928531f3e554568135d043ea894",
}
# The FLP branch-and-cut is built on this idol commit (public repository).
IDOL_2023 = ("https://github.com/hlefebvr/idol.git", "67113f72617277797c46aa0dcc83b93ca4f351aa")

COLLECTIONS = {
    "mkp": "robust/collection/mkp_Lefebvre_et_al_2024",
    "flp": "robust/collection/flp_Lefebvre_et_al_2024",
}
RAW_DIRS = {
    "mkp": "robust/generate/mkp_Lefebvre_et_al_2024/src",
    "flp": "robust/generate/flp_Lefebvre_et_al_2024/src",
}
# MKP: the authors' code weighs a deviating item w + wbar, not wbar as the
# text of the paper (see the README of the idol-instances collection).
MODEL_DIR = {"mkp": "models/uncertain_rhs_authors_code", "flp": "models/uncertain_rhs"}
BUDGETS = {"mkp": (1, 2, 3, 4), "flp": (2, 3, 4)}
MKP_PATTERN = re.compile(r"^instance_mkp_N(\d+)_K(\d+)_H(\d+)_A(\d+)__(\d+)$")
FLP_PATTERN = re.compile(r"^instance_F(\d+)_C(\d+)__MU(\d+)__(\d+)$")
PROBLEMS = ("mkp", "flp")
SMOKE_INSTANCES = ("mkp/instance_mkp_N10_K2_H100_A25__0", "flp/instance_F10_C20__MU200__0")

# ── Methods ───────────────────────────────────────────────────────────────────
# "kind" is the code that runs a method, "pair" its counterpart, "problems"
# the problems it is run on.

METHODS = {
    "idol-lcg": {
        "kind": "idol", "pair": "author-bc", "label": "idol BBBB-LCG", "problems": ("mkp", "flp"),
    },
    "idol-ald": {
        "kind": "idol", "pair": "author-ccg", "label": "idol CCG-ALD", "problems": ("flp",),
    },
    "author-bc": {
        "kind": "author", "pair": "idol-lcg", "label": "Lefebvre et al. B&C", "problems": ("mkp", "flp"),
    },
    "author-ccg": {
        "kind": "author", "pair": "idol-ald", "label": "CCG (LagrangianDual)", "problems": ("flp",),
    },
}
IDOL_METHODS = [m for m, d in METHODS.items() if d["kind"] == "idol"]
AUTHOR_METHODS = [m for m, d in METHODS.items() if d["kind"] == "author"]
# The tasks of a method: one per case, or one per instance (all its budgets).
TASK_UNIT = {"idol-lcg": "case", "idol-ald": "case", "author-bc": "instance", "author-ccg": "case"}
NOT_COMPARED = {
    "mkp": "The paper reports no CCG run on the multiple knapsack problem: its uncertainty is in the "
           "technology matrix of the original model, and CCG is not run on its linearization.",
}


def applies(method, case):
    return case["problem"] in METHODS[method]["problems"]


def idol_command(method, case, inputs_root, idol_cl="idol_cl", json_output="result.json",
                 time_limit=TIME_LIMIT_S):
    """The exact idol_cl command for a method and a case (list of arguments)."""
    problem = case["problem"]
    instance_dir = Path(inputs_root) / COLLECTIONS[problem] / case["instance"]
    model_dir = instance_dir / MODEL_DIR[problem]
    command = [
        str(idol_cl), "robust", "solve", str(model_dir / "model.mps"),
        "--aux", str(model_dir / "stages.aux"),
        "--par", str(model_dir / "uncertainty.par"),
        "--unc", str(instance_dir / "uncertainty_sets" / case["uncertainty_set"]),
        "--solver", "Cplex",
    ]
    if method == "idol-lcg":
        command += ["--algorithm", "BBBB", "--separation", "LCG"]
        if problem == "flp":
            # The authors' FLP code branches on the IIS of its cuts (Nodes::BendersIIS).
            command += ["--iis"]
    else:
        command += ["--algorithm", "CCG", "--separation", "ALD/D", "--complete-recourse"]
    command += [
        "--time-limit", str(time_limit),
        "--thread-limit", str(THREADS),
        "--tol-mip-relative-gap", repr(REL_GAP),
        "--tol-feasibility", repr(FEASIBILITY_TOL),
        "--json-output", str(json_output),
    ]
    return command


def author_command(method, case, binaries, julia="julia", env=".", json_output="result.json",
                   time_limit=TIME_LIMIT_S):
    """The exact command of the authors' code. author-bc: the binary of the
    problem on the raw file of the instance, run in an empty directory (the
    FLP code appends to ./results.csv); its time limit, 3600 s per budget, is
    fixed in the code. author-ccg: the driver solve.jl of author_code/."""
    raw = case["author_instance"]
    if method == "author-bc":
        if case["problem"] == "mkp":
            return [str(Path(binaries) / "mkp_solve"), raw, "true"]
        return [str(Path(binaries) / "DisruptionFLP_solve"), raw]
    return [str(julia), "--project=%s" % env, str(Path(env) / "solve.jl"), raw, str(case["budget"]),
            "%.1f" % time_limit, repr(REL_GAP), repr(FEASIBILITY_TOL), str(json_output)]


def command_template(method, problem):
    """The command with placeholders, as shown on the website. For idol_cl,
    $I is the instance folder of idol-instances and $M its model folder."""
    case = {"problem": problem, "instance": "<instance>", "uncertainty_set": "budgeted-<k>.mps",
            "budget": "<k>", "author_instance": "<idol-instances>/%s/<instance>.txt" % RAW_DIRS[problem]}
    if METHODS[method]["kind"] == "idol":
        instance_dir = "<idol-instances>/%s/<instance>" % COLLECTIONS[problem]
        command = " ".join(idol_command(method, case, "<idol-instances>"))
        command = command.replace(instance_dir + "/" + MODEL_DIR[problem], "$M").replace(instance_dir, "$I")
        return "I=%s; M=$I/%s\n%s" % (instance_dir, MODEL_DIR[problem], command)
    return " ".join(author_command(method, case, "<bin>", env="<ccg_env>"))


METRIC_DEFINITIONS = {
    "nodes": ("Branch-and-bound nodes", True,
              "Nodes of the branch-and-bound over the first-stage decisions (idol: nodes of BBBB; authors' "
              "B&C: created nodes)."),
    "cuts": ("Cuts (B&C)", False, "Optimality cuts generated (idol: none recorded; authors' MKP code: cuts of "
                                  "the incumbent's node; authors' FLP code: size of the cut pool)."),
    "master_solves": ("Master problem solves (CCG)", True,
                      "Outer CCG master solves (idol: master_solves; CCG code: iterations of run_ccg)."),
}

# ── Cases ─────────────────────────────────────────────────────────────────────


def in_paper(problem, instance):
    """The instances of the paper: MKP with n in {10, 15}, every FLP instance."""
    if problem == "mkp":
        match = MKP_PATTERN.match(instance)
        return bool(match) and int(match.group(1)) in (10, 15)
    return bool(FLP_PATTERN.match(instance))


def discover_cases(idol_instances_root):
    cases = []
    for problem in PROBLEMS:
        collection = Path(idol_instances_root) / COLLECTIONS[problem]
        for instance_dir in sorted(p for p in collection.iterdir() if p.is_dir()):
            if not in_paper(problem, instance_dir.name):
                continue
            for budget in BUDGETS[problem]:
                cases.append({
                    "case_id": "%s/%s/k%d" % (problem, instance_dir.name, budget),
                    "problem": problem,
                    "instance": instance_dir.name,
                    "uncertainty_set": "budgeted-%d.mps" % budget,
                    "budget": budget,
                })
    cases.sort(key=lambda c: (c["problem"], natural_key(c["instance"]), c["budget"]))
    return cases


def natural_key(text):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text)]


def raw_file(case, idol_instances_root):
    return Path(idol_instances_root) / RAW_DIRS[case["problem"]] / (case["instance"] + ".txt")


def input_files(case, idol_instances_root):
    """The idol-instances files a case reads, by manifest checksum column."""
    instance_dir = Path(idol_instances_root) / COLLECTIONS[case["problem"]] / case["instance"]
    model_dir = instance_dir / MODEL_DIR[case["problem"]]
    return {
        "sha256_model": model_dir / "model.mps",
        "sha256_stages": model_dir / "stages.aux",
        "sha256_par": model_dir / "uncertainty.par",
        "sha256_unc": instance_dir / "uncertainty_sets" / case["uncertainty_set"],
        "sha256_raw": raw_file(case, idol_instances_root),
    }


MANIFEST_COLUMNS = ["case_id", "problem", "instance", "uncertainty_set", "budget", "smoke",
                    "sha256_model", "sha256_stages", "sha256_par", "sha256_unc", "sha256_raw"]


def read_manifest(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def with_author_instance(case, idol_instances_root):
    return dict(case, author_instance=str(raw_file(case, idol_instances_root)))


def instance_id(case):
    return "%s/%s" % (case["problem"], case["instance"])


def task_ids(method, cases):
    """The tasks of a method, in manifest order: case ids, or instance ids."""
    applicable = [c for c in cases if applies(method, c)]
    if TASK_UNIT[method] == "case":
        return [c["case_id"] for c in applicable]
    return list(dict.fromkeys(instance_id(c) for c in applicable))


def task_cases(method, task_id, cases):
    """The cases a task solves."""
    if TASK_UNIT[method] == "case":
        return [c for c in cases if c["case_id"] == task_id]
    return [c for c in cases if instance_id(c) == task_id and applies(method, c)]


# ── Normalization ─────────────────────────────────────────────────────────────
# Canonical fields (same vocabulary as analysis/schema.py):
#   status       optimal | infeasible | feasible | unknown | error
#   termination  normal | time_limit | memory_limit | crash | other
#   objective    upper bound of the minimization, or None
#   bound        valid lower bound, or None
#   time_s       solve time measured by the code itself, or None
# Every problem is a minimization (of the negative profit).

def finite_or_none(value, infinity=1e19):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and abs(value) < infinity else None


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
        "objective": finite_or_none(result.get("best_objective")),
        "bound": finite_or_none(result.get("best_bound")),
        "time_s": finite_or_none(result.get("time_seconds")),
        "metrics": {
            "nodes": metrics.get("nodes_created"),
            "cuts": None,
            "master_solves": metrics.get("master_solves"),
        },
        "code_version": data.get("idol_version"),
    }


def parse_mkp_output(text):
    """{budget: canonical result} from the standard output of mkp_solve: one
    line per budget, instance, type, n, K, budget, time, status, objective,
    lower bound, upper bound, nodes, cuts of the incumbent, cut pool, ..."""
    results = {}
    for line in text.splitlines():
        fields = line.strip().split(",")
        if len(fields) < 13 or not fields[0].startswith("instance_mkp_"):
            continue
        budget = int(fields[4])
        results[budget] = amend_mkp_result({
            "native_status": fields[6],
            "objective": finite_or_none(fields[9], 1e300), "bound": finite_or_none(fields[8], 1e300),
            "time_s": finite_or_none(fields[5]),
            "metrics": {"nodes": int(fields[10]), "cuts": int(fields[11]), "master_solves": None},
        })
    return results


def amend_mkp_result(result):
    """Status of a result of mkp_solve. The status it prints is that of the
    last solve of the restricted master (rmp.solution_status() in
    mkp_solve_main.cpp), not that of the algorithm: a run is solved when it
    ends before its time limit with the bounds of its branch-and-bound equal
    (it stops then: no run of the campaign ends otherwise), and an unsolved
    run that ends at its time limit is a time limit."""
    upper, lower, time_s = result.get("objective"), result.get("bound"), finite_or_none(result.get("time_s"))
    ended_early = time_s is not None and time_s < TIME_LIMIT_S
    if ended_early and upper is not None and lower is not None \
            and upper - lower <= REL_GAP * max(abs(upper), 1.0):
        status, termination = "optimal", "normal"
    elif ended_early and upper is None and lower is None and result["native_status"] == "Infeasible":
        status, termination = "infeasible", "normal"
    else:
        status = "feasible" if upper is not None else "unknown"
        termination = "other" if ended_early else "time_limit"
    return dict(result, status=status, termination=termination)


def parse_flp_output(text):
    """{budget: canonical result} from the results.csv of DisruptionFLP_solve:
    instance, budget, status, reason, objective, time, nodes, relative gap,
    absolute gap, cut pool size. The bound is the objective minus the
    absolute gap (idol 67113f72: |ub - lb|, a minimization)."""
    results = {}
    for line in text.splitlines():
        fields = line.strip().split(",")
        if len(fields) < 10:
            continue
        budget, native, reason = int(float(fields[1])), fields[2], fields[3]
        objective, abs_gap = finite_or_none(fields[4]), finite_or_none(fields[8])
        if (native, reason) == ("Optimal", "Proved"):
            status, termination = "optimal", "normal"
        elif native == "Infeasible" and reason == "Proved":
            status, termination = "infeasible", "normal"
        else:
            termination = "time_limit" if reason == "TimeLimit" else "other"
            status = "feasible" if objective is not None else "unknown"
        results[budget] = amend_flp_result({
            "status": status, "termination": termination, "native_status": "%s (%s)" % (native, reason),
            "objective": objective,
            "bound": objective - abs_gap if objective is not None and abs_gap is not None else None,
            "time_s": finite_or_none(fields[5]),
            "metrics": {"nodes": int(float(fields[6])), "cuts": int(float(fields[9])), "master_solves": None},
        })
    return results


def amend_flp_result(result):
    """The bound of an unsolved run of the FLP branch-and-cut (idol 67113f72)
    is not valid, and a "Fail (NotSpecified)" is a time limit when the time is
    exhausted. The node solver, Benders, gets the remaining time:
    - when the time runs out in a solve of its master or subproblem, the node
      is not solved to optimality and the run is a "Fail (NotSpecified)"; the
      lower bound is then updated without the failed node and its unsolved
      siblings, and becomes the objective when no other node is active
      (BranchAndBound.cpp, execute and update_best_lower_bound);
    - when it runs out between two of its iterations, Benders stops with the
      status of its master, Optimal (Benders.cpp, main_loop and
      stopping_condition), and the node takes the value of a master that
      lacks cuts (Nodes_BendersIIS.h): the master maximizes over the
      disruptions theta <= f(xi; x, y) for the generated (x, y) only, so this
      value is at least the bound of the node, max over xi of min over (x, y).
    The objective, a solution, remains."""
    if result.get("status") in ("optimal", "infeasible"):
        return result
    termination = result["termination"]
    if result.get("native_status") == "Fail (NotSpecified)":
        time_s = finite_or_none(result.get("time_s"))
        termination = "time_limit" if time_s is not None and time_s >= TIME_LIMIT_S else termination
    return dict(result, bound=None, termination=termination)


def normalize_ccg(json_path, time_limit=TIME_LIMIT_S):
    """Canonical result from the JSON written by author_code/solve.jl. run_ccg
    stops when its gap, |ub - lb| / |ub + 1e-3| (src/utilities.jl of the CCG
    code), is at most opt_tol, when the time is exhausted, or when a solve
    terminates abnormally."""
    data = json.loads(Path(json_path).read_text())
    lb, ub = finite_or_none(data.get("lb")), finite_or_none(data.get("ub"))
    elapsed = finite_or_none(data.get("time_s"))
    gap = data.get("gap")
    if gap is not None and lb is not None and ub is not None and gap <= data["opt_tol"]:
        status, termination = "optimal", "normal"
    else:
        termination = "time_limit" if elapsed is not None and elapsed >= time_limit else "other"
        status = "feasible" if ub is not None else "unknown"
    return {
        "status": status,
        "termination": termination,
        "native_status": "iterations %s, gap %s" % (data.get("iterations"), "%.3g" % gap if gap is not None else "-"),
        "objective": ub,
        "bound": lb,
        "time_s": elapsed,
        "metrics": {"nodes": None, "cuts": None, "master_solves": data.get("iterations")},
    }


def is_solved(result):
    return result.get("status") in ("optimal", "infeasible")


def relative_gap(result):
    """(objective - bound) / max(|objective|, 1), or None without both bounds."""
    if result.get("objective") is None or result.get("bound") is None:
        return None
    return max(0.0, result["objective"] - result["bound"]) / max(abs(result["objective"]), 1.0)


# ── Contradictions between methods ────────────────────────────────────────────
# A contradiction is reported without deciding which code is wrong.

def contradictions(results):
    """Contradictions among {method: canonical result} for one case."""
    found = []
    methods = sorted(results)
    for i, a in enumerate(methods):
        for b in methods[i + 1:]:
            ra, rb = results[a], results[b]
            printed = PRINTED_REL.get(a, 0.0) + PRINTED_REL.get(b, 0.0)
            if ra["status"] == "optimal" and rb["status"] == "optimal" \
                    and ra["objective"] is not None and rb["objective"] is not None \
                    and abs(ra["objective"] - rb["objective"]) \
                    > (OBJECTIVE_AGREE_REL + printed) * max(abs(ra["objective"]), abs(rb["objective"]), 1.0):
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
                        > BOUND_AGREE_ABS + (BOUND_AGREE_REL + printed) * max(abs(rx["bound"]), abs(ry["objective"])):
                    found.append(("bound_violation", x, y,
                                  "lower bound %.10g of %s above the solution value %.10g of %s"
                                  % (rx["bound"], x, ry["objective"], y)))
    return found
