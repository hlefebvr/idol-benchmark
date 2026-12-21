#!/usr/bin/env python3
"""
Run one (method, case) task of the robust preset "subramanyam" and write its
canonical result as JSON, atomically. Used by the SLURM arrays and by
./submit.sh --preset subramanyam --local. Python 3.9, standard library only.

    run_task.py --method M --case-id C --manifest F --idol-instances DIR
                --author-code DIR --author-env DIR --idol-cl BIN --julia BIN
                --out RESULT.json --log-dir DIR [--time-limit S] [--meta JSON]

The solver output goes to --log-dir (never committed). A task that produces no
readable result is recorded with status "error" and the reason; it is never
dropped.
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
from analysis import subramanyam  # noqa: E402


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


def run_idol(args, case, log_path):
    json_path = Path(args.out).with_suffix(".idol.json.tmp.%d" % os.getpid())
    command = subramanyam.idol_command(args.method, case, args.idol_instances, args.idol_cl,
                                    json_path, args.time_limit)
    code, wall, killed = run(command, None, log_path, args.time_limit + subramanyam.WALL_GRACE_S)
    try:
        result = subramanyam.normalize_idol(json_path)
    except (OSError, ValueError) as error:
        result = failure("no readable idol_cl JSON output (%s)" % error.__class__.__name__)
    finally:
        if json_path.exists():
            shutil.move(str(json_path), str(Path(args.log_dir) / (Path(log_path).stem + ".json")))
    return command, code, wall, killed, result


def run_author(args, case, log_path):
    json_path = Path(args.out).with_suffix(".author.json.tmp.%d" % os.getpid())
    command = subramanyam.author_command(args.method, case, args.julia, args.author_env, json_path,
                                         args.time_limit)
    code, wall, killed = run(command, args.author_code, log_path,
                             args.time_limit + subramanyam.WALL_GRACE_S)
    try:
        result = subramanyam.normalize_author(json_path, args.time_limit)
        result["code_version"] = "RobustOptLagrangianDual.jl@" + subramanyam.AUTHOR_COMMIT[:7]
    except (OSError, ValueError, KeyError) as error:
        result = failure("no readable result from the author's code (%s)" % error.__class__.__name__)
    finally:
        if json_path.exists():
            shutil.move(str(json_path), str(Path(args.log_dir) / (Path(log_path).stem + ".json")))
    return command, code, wall, killed, result


def cpu_model():
    try:
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or None


def failure(note):
    return {"status": "error", "termination": "crash", "native_status": None,
            "objective": None, "bound": None, "time_s": None,
            "metrics": {}, "code_version": None, "notes": note}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--method", required=True, choices=sorted(subramanyam.METHODS))
    parser.add_argument("--case-id", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--idol-instances", required=True)
    parser.add_argument("--author-code", required=True)
    parser.add_argument("--author-env", required=True)
    parser.add_argument("--idol-cl", default="idol_cl")
    parser.add_argument("--julia", default="julia")
    parser.add_argument("--out", required=True)
    parser.add_argument("--log-dir", required=True)
    parser.add_argument("--time-limit", type=int, default=subramanyam.TIME_LIMIT_S)
    parser.add_argument("--meta", default="{}", help="JSON object merged into the result")
    args = parser.parse_args()

    cases = {c["case_id"]: c for c in subramanyam.read_manifest(args.manifest)}
    case = cases[args.case_id]
    if not subramanyam.applies(args.method, case):
        sys.exit("%s is not run on %s" % (args.method, case["problem"]))
    Path(args.log_dir).mkdir(parents=True, exist_ok=True)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    log_path = Path(args.log_dir) / (args.case_id.replace("/", "__") + ".log")

    runner = run_idol if subramanyam.METHODS[args.method]["kind"] == "idol" else run_author
    command, code, wall, killed, result = runner(args, case, log_path)
    if killed:
        result = dict(result, status="unknown", termination="time_limit",
                      notes="killed by the runner after %d s" % (args.time_limit + subramanyam.WALL_GRACE_S))
    elif code != 0 and result["status"] != "error":
        result["notes"] = "exit code %d" % code

    record = {
        "schema_version": 1,
        "preset": "subramanyam",
        "case_id": args.case_id,
        "method_id": args.method,
        "exit_code": code,
        "wall_time_s": wall,
        "time_limit_s": args.time_limit,
        "command": command,
        "host": platform.node(),
        "cpu": cpu_model(),
    }
    record.update(json.loads(args.meta))
    record.update(result)

    tmp = "%s.tmp.%d" % (args.out, os.getpid())
    with open(tmp, "w") as f:
        json.dump(record, f, indent=2)
        f.write("\n")
    os.replace(tmp, args.out)
    print("%s %s: %s (%s)" % (args.method, args.case_id, record["status"], record["termination"]))


if __name__ == "__main__":
    main()
