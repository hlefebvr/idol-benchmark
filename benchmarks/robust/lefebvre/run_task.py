#!/usr/bin/env python3
"""
Run one task of the robust preset "lefebvre" and write the canonical result
of each of its cases as JSON, atomically, to <out-dir>/<case id>.json. A task
is a case, or, for the authors' branch-and-cut (author-bc), an instance:
their code solves every budget of it in one run. Used by the SLURM arrays and
by ./submit.sh --preset lefebvre --local. Python 3.9, standard library only.

    run_task.py --method M --task-id T --manifest F --idol-instances DIR
                --refs-bin DIR --ccg-code DIR --ccg-env DIR --idol-cl BIN --julia BIN
                --out-dir DIR --log-dir DIR [--time-limit S] [--meta JSON]

--time-limit applies to idol_cl and the CCG code; the authors' branch-and-cut
codes have their 3600 s per budget in their source. The solver output goes
to --log-dir (never committed). A case that gets no readable result is
recorded with status "error" and the reason; it is never dropped.
"""

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from analysis import lefebvre  # noqa: E402


def run(command, cwd, log_path, wall_limit):
    """Run a command, its output appended to log_path; returns (exit code, wall s, killed)."""
    start = time.time()
    with open(log_path, "a") as log:
        log.write("$ %s\n" % " ".join(command))
        log.flush()
        process = subprocess.Popen(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT)
        try:
            code = process.wait(timeout=wall_limit)
            killed = False
        except subprocess.TimeoutExpired:
            process.kill()
            code = process.wait()
            killed = True
    return code, time.time() - start, killed


def failure(note):
    return {"status": "error", "termination": "crash", "native_status": None,
            "objective": None, "bound": None, "time_s": None,
            "metrics": {}, "code_version": None, "notes": note}


def keep(path, log_dir, name):
    if path.exists():
        shutil.move(str(path), str(Path(log_dir) / name))


def run_idol(args, case, log_path):
    json_path = Path(args.out_dir) / ("%s.idol.json.tmp.%d" % (log_path.stem, os.getpid()))
    command = lefebvre.idol_command(args.method, case, args.idol_instances, args.idol_cl, json_path,
                                    args.time_limit)
    code, wall, killed = run(command, None, log_path, args.time_limit + lefebvre.WALL_GRACE_S)
    try:
        result = lefebvre.normalize_idol(json_path)
    except (OSError, ValueError) as error:
        result = failure("no readable idol_cl JSON output (%s)" % error.__class__.__name__)
    finally:
        keep(json_path, args.log_dir, log_path.stem + ".json")
    return command, {case["case_id"]: (code, wall, killed, result)}


def run_ccg(args, case, log_path):
    json_path = Path(args.out_dir) / ("%s.ccg.json.tmp.%d" % (log_path.stem, os.getpid()))
    command = lefebvre.author_command(args.method, case, args.refs_bin, args.julia, args.ccg_env, json_path,
                                      args.time_limit)
    code, wall, killed = run(command, args.ccg_code, log_path, args.time_limit + lefebvre.WALL_GRACE_S)
    try:
        result = lefebvre.normalize_ccg(json_path, args.time_limit)
        result["code_version"] = "compare_RobustOptLagrangianDual.jl@" \
            + lefebvre.AUTHOR_REPOS["compare_RobustOptLagrangianDual.jl"][:7]
    except (OSError, ValueError, KeyError) as error:
        result = failure("no readable result from the CCG code (%s)" % error.__class__.__name__)
    finally:
        keep(json_path, args.log_dir, log_path.stem + ".json")
    return command, {case["case_id"]: (code, wall, killed, result)}


def run_bc(args, cases, log_path):
    """One run of the authors' branch-and-cut on an instance, all its budgets."""
    problem = cases[0]["problem"]
    command = lefebvre.author_command(args.method, cases[0], args.refs_bin)
    work = Path(args.log_dir) / (log_path.stem + ".work")
    shutil.rmtree(str(work), ignore_errors=True)
    work.mkdir(parents=True)
    wall_limit = len(cases) * lefebvre.TIME_LIMIT_S + lefebvre.WALL_GRACE_S
    code, wall, killed = run(command, str(work), log_path, wall_limit)
    if problem == "mkp":
        text = log_path.read_text(errors="replace")
        parsed = lefebvre.parse_mkp_output(text)
        repo = "adjustbale_multiple_knapsack"
    else:
        csv_path = work / "results.csv"
        parsed = lefebvre.parse_flp_output(csv_path.read_text() if csv_path.exists() else "")
        repo = "AC_AdjustableRobustOptimizationWithBinaryUncertainty"
    version = "%s@%s" % (repo, lefebvre.AUTHOR_REPOS[repo][:7])
    outcome = {}
    for case in cases:
        result = parsed.get(int(case["budget"]))
        if result is None:
            result = failure("no output line for budget %s" % case["budget"])
        result["code_version"] = version
        # The wall time of the run, shared by its budgets.
        outcome[case["case_id"]] = (code, wall, killed, result)
    return command, outcome


def cpu_model():
    try:
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--method", required=True, choices=sorted(lefebvre.METHODS))
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--idol-instances", required=True)
    parser.add_argument("--refs-bin", required=True)
    parser.add_argument("--ccg-code", required=True)
    parser.add_argument("--ccg-env", required=True)
    parser.add_argument("--idol-cl", default="idol_cl")
    parser.add_argument("--julia", default="julia")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--log-dir", required=True)
    parser.add_argument("--time-limit", type=int, default=lefebvre.TIME_LIMIT_S)
    parser.add_argument("--meta", default="{}", help="JSON object merged into every result")
    args = parser.parse_args()

    cases = [lefebvre.with_author_instance(c, args.idol_instances)
             for c in lefebvre.task_cases(args.method, args.task_id, lefebvre.read_manifest(args.manifest))]
    if not cases:
        sys.exit("%s has no case %s" % (args.method, args.task_id))
    Path(args.log_dir).mkdir(parents=True, exist_ok=True)
    Path(args.out_dir).mkdir(parents=True, exist_ok=True)
    log_path = Path(args.log_dir) / (args.task_id.replace("/", "__") + ".log")

    kind = lefebvre.METHODS[args.method]["kind"]
    if kind == "idol":
        command, outcome = run_idol(args, cases[0], log_path)
    elif args.method == "author-ccg":
        command, outcome = run_ccg(args, cases[0], log_path)
    else:
        command, outcome = run_bc(args, cases, log_path)

    for case in cases:
        code, wall, killed, result = outcome[case["case_id"]]
        if killed and result["status"] in ("error", "unknown", "feasible"):
            result = dict(result, status="feasible" if result.get("objective") is not None else "unknown",
                          termination="time_limit", notes="killed by the runner after %.0f s" % wall)
        elif code != 0 and result["status"] != "error":
            result["notes"] = "exit code %d" % code
        record = {
            "schema_version": 1,
            "preset": "lefebvre",
            "case_id": case["case_id"],
            "method_id": args.method,
            "task_id": args.task_id,
            "exit_code": code,
            "wall_time_s": wall,
            "time_limit_s": lefebvre.TIME_LIMIT_S if args.method == "author-bc" else args.time_limit,
            "command": command,
            "host": platform.node(),
            "cpu": cpu_model(),
        }
        record.update(json.loads(args.meta))
        record.update(result)
        out = Path(args.out_dir) / (case["case_id"].replace("/", "__") + ".json")
        tmp = "%s.tmp.%d" % (out, os.getpid())
        with open(tmp, "w") as f:
            json.dump(record, f, indent=2)
            f.write("\n")
        os.replace(tmp, str(out))
        print("%s %s: %s (%s)" % (args.method, case["case_id"], record["status"], record["termination"]))


if __name__ == "__main__":
    main()
