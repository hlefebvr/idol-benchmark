#!/usr/bin/env python3
"""
Coluna.jl adapter for the MILP/Striplib benchmark.

Architecture note
-----------------
BlockDecomposition.jl's @axis macro creates a Julia type whose arity (number
of blocks) must be a compile-time literal.  Since nblocks is known only at
runtime (from the .dec file), we generate a small Julia script with nblocks
hardcoded, run it via `julia --project`, and parse the JSON it emits on stdout.

The generated script uses CPLEX as the default optimizer for master LP and
pricing subproblems, consistent with direct CPLEX and idol adapters.

Usage:
    coluna_runner.py <lp_file> <dec_file> [options]

Options:
    --julia <path>       Julia binary (default: julia)
    --project <path>     Julia project directory (default: same dir as this script)
    --time-limit <s>     Solver time limit (default: 3600)
    --mem-limit <mb>     Memory limit hint for CPLEX in MB (default: 10240)
    --seed <n>           CPLEX random seed (default: 0)
    --rel-gap <f>        Relative gap tolerance (default: 1e-4)
    --output <file|->    Write JSON result to file or stdout (default: stdout)
"""

import argparse
import json
import os
import re
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

# ── Objective sense from LP file ──────────────────────────────────────────────

def _detect_obj_sense_lp(lp_file: str) -> int:
    """Return -1 for maximization, +1 for minimization (LP default)."""
    try:
        with open(lp_file) as f:
            for _ in range(40):
                line = f.readline()
                if not line:
                    break
                stripped = line.strip()
                if not stripped or stripped.startswith('\\') or stripped.startswith('*'):
                    continue
                low = stripped.lower()
                if low.startswith('max'):
                    return -1
                if low.startswith('min'):
                    return 1
    except OSError:
        pass
    return 1


# ── Defaults ──────────────────────────────────────────────────────────────────
TIME_LIMIT_S = 3600.0
MEM_LIMIT_MB = 10240
SEED         = 0
REL_GAP      = 1e-4
JULIA_BIN    = "julia"
PROJECT_DIR  = str(Path(__file__).parent)

# ── .dec / .lp parsers ────────────────────────────────────────────────────────

def _parse_dec_raw(dec_file: str) -> tuple[int, dict[int, list[str]], set[str]]:
    """
    Low-level DEC parser.  Returns (nblocks, blocks, master_conss) where
    blocks maps block_id -> list of raw names (variable OR constraint names).
    """
    blocks: dict[int, list[str]] = {}
    master_conss: set[str] = set()
    nblocks = 0
    section = None
    current_block = 0
    skip_next = False

    with open(dec_file) as f:
        for ln in f:
            s = ln.strip()
            if not s or s.startswith(";") or s.startswith("%") or s.startswith("\\"):
                continue
            if skip_next:
                skip_next = False
                if section == "_nblocks_pending":
                    # This is the NBLOCKS value line — parse it here before skipping.
                    try:
                        nblocks = int(s)
                    except ValueError:
                        pass
                    section = None
                continue
            token = s.upper()
            if token == "PRESOLVED":
                skip_next = True
            elif token == "NBLOCKS":
                skip_next = True        # next non-blank line is the nblocks count
                section = "_nblocks_pending"
            elif token.startswith("BLOCK"):
                parts = s.split()
                current_block = int(parts[1])
                section = "block"
                blocks.setdefault(current_block, [])
            elif token == "MASTERCONSS":
                section = "master"
            elif token == "LINKING":
                section = "linking"
            elif section == "block":
                blocks[current_block].append(s)
            elif section == "master":
                master_conss.add(s)

    # Fix: skip_next consumed the nblocks line through the token check above;
    # a simpler re-read is used when nblocks is still 0.
    if nblocks == 0 and blocks:
        nblocks = max(blocks.keys())
    return nblocks, blocks, master_conss


def _parse_lp_con_vars(lp_file: str) -> dict[str, set[str]]:
    """Return {constraint_name -> set of variable names} from an LP file."""
    con_vars: dict[str, set[str]] = {}
    var_names: set[str] = set()
    section = None
    current_con: Optional[str] = None

    with open(lp_file) as f:
        for ln in f:
            s = ln.strip()
            if not s or s.startswith("\\"):
                continue
            low = s.lower()
            if re.match(r"^(minimize|maximize|min|max)\b", low):
                section = "obj"
            elif re.match(r"^(subject to|s\.t\.|st)\b", low):
                section = "cons"
            elif re.match(r"^(generals?|binaries?|binary)\b", low):
                section = "vars"
            elif re.match(r"^(bounds?|end)\b", low):
                section = "done"
            elif section == "cons":
                m = re.match(r"^([\w().,$~#%;^&*{}\[\]+?@|/<>!=-]+)\s*:", s)
                if m:
                    current_con = m.group(1)
                    con_vars.setdefault(current_con, set())
                    rest = s[m.end():]
                else:
                    rest = s
                if current_con:
                    for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_.#;@$~%^&*\[\]+?|/<>!=\-]*", rest):
                        con_vars.setdefault(current_con, set()).add(tok)
            elif section == "vars":
                for tok in s.split():
                    if re.match(r"^[A-Za-z_]", tok):
                        var_names.add(tok)

    return con_vars


def parse_dec(dec_file: str, lp_file: Optional[str] = None) -> tuple[int, dict[str, int], dict[str, int]]:
    """
    Parse a GCG-format .dec file.

    Returns (nblocks, var_to_block, ctr_to_block) where both maps are
    {name -> block_id (1-based)}.  Master variables/constraints are absent
    from the maps (not annotated = master, following idol's convention).

    Handles both variable-based and constraint-based BLOCK sections.
    lp_file is required to derive constraint-to-block and variable-to-block
    mappings in both cases.
    """
    nblocks, blocks, _master_conss = _parse_dec_raw(dec_file)
    if not blocks or lp_file is None:
        # Without LP info we can only do variable-based assignment, no ctr map.
        var_to_block = {v: blk for blk, vlist in blocks.items() for v in vlist}
        return nblocks, var_to_block, {}

    con_vars = _parse_lp_con_vars(lp_file)
    con_names = set(con_vars.keys())

    # Detect format from first entries.
    all_entries = [e for elist in blocks.values() for e in elist]
    sample = all_entries[:10]
    in_cons = sum(1 for e in sample if e in con_names)
    is_con_based = in_cons > len(sample) / 2

    if is_con_based:
        # DEC lists constraints per block; derive variable assignment from LP.
        ctr_to_block: dict[str, int] = {c: blk for blk, clist in blocks.items() for c in clist}
        var_to_block: dict[str, int] = {}
        for blk, con_list in blocks.items():
            for con in con_list:
                for v in con_vars.get(con, set()):
                    var_to_block.setdefault(v, blk)
    else:
        # DEC lists variables per block; derive constraint assignment from LP.
        var_to_block = {v: blk for blk, vlist in blocks.items() for v in vlist}
        ctr_to_block = {}
        for con, vars_in_con in con_vars.items():
            blks = {var_to_block[v] for v in vars_in_con if v in var_to_block}
            if len(blks) == 1:
                ctr_to_block[con] = next(iter(blks))
            # len == 0: pure master constraint; len > 1: linking (filtered out)

    return nblocks, var_to_block, ctr_to_block


# ── Julia script generator ────────────────────────────────────────────────────

_JULIA_TEMPLATE = r"""
# AUTO-GENERATED by coluna_runner.py — do not edit.
# nblocks = {nblocks}

using Logging
global_logger(ConsoleLogger(stderr))   # keep stdout clean for JSON output

using JuMP, BlockDecomposition, Coluna, CPLEX
const MOI = JuMP.MOI

# ── JIT warm-up ──────────────────────────────────────────────────────────────
# Solve a minimal 1-variable, 1-block B&P problem to trigger Julia/Coluna/CPLEX
# code-path compilation before the timed solve.  Uses a fresh independent model
# so no state leaks into the benchmark.
let
    local _cpx = optimizer_with_attributes(
        CPLEX.Optimizer, "CPX_PARAM_SCRIND" => 0, "CPX_PARAM_THREADS" => 1)
    local _col = optimizer_with_attributes(
        Coluna.Optimizer,
        "params" => Coluna.Params(
            solver = Coluna.Algorithm.TreeSearchAlgorithm(timelimit = 5.0)),
        "default_optimizer" => _cpx)
    @axis(_WarmBlocks, 1:1)
    local _m = BlockModel(_col)
    @variable(_m, 0 <= _x <= 1, Int)
    @constraint(_m, _c, _x >= 0)
    @objective(_m, Min, _x)
    @dantzig_wolfe_decomposition(_m, _wd, _WarmBlocks)
    local _sp = gettree(_m).root.subproblems[_WarmBlocks[1]].problem
    BlockDecomposition.setannotation!(_m, _x, _sp)
    BlockDecomposition.setannotation!(_m, _c, _sp)
    redirect_stdout(devnull) do; optimize!(_m); end
end
# ─────────────────────────────────────────────────────────────────────────────

# Axis type: literal count required by BlockDecomposition @axis macro.
@axis(RuntimeBlocks, 1:{nblocks})

# Variable and constraint → block assignments derived from DEC/LP files.
# Master variables/constraints are absent (not annotated = master).
const _VAR_BLOCK = {var_block_entries}
const _CTR_BLOCK = {ctr_block_entries}

function _json_escape(s::AbstractString)
    s = replace(s, "\\" => "\\\\")
    s = replace(s, "\"" => "\\\"")
    s = replace(s, "\n" => "\\n")
    return s
end

function _jval(x)
    x === nothing && return "null"
    x isa Bool && return x ? "true" : "false"
    x isa AbstractString && return "\"$(_json_escape(x))\""
    isinf(x) && return x > 0 ? "\"+inf\"" : "\"-inf\""
    return string(x)
end

function emit_json(d::Dict)
    parts = ["  $(_jval(string(k))): $(_jval(v))" for (k,v) in d]
    println("{{\n" * join(parts, ",\n") * "\n}}")
end

function solve(lp_file, time_limit, mem_mb, seed, rel_gap)
    cplex_opt = optimizer_with_attributes(
        CPLEX.Optimizer,
        "CPX_PARAM_THREADS"    => 1,
        "CPX_PARAM_SCRIND"     => 0,
        "CPX_PARAM_RANDOMSEED" => seed,
        "CPX_PARAM_EPGAP"      => rel_gap,
        "CPX_PARAM_WORKMEM"    => Float64(mem_mb),
    )

    coluna_opt = optimizer_with_attributes(
        Coluna.Optimizer,
        "params" => Coluna.Params(
            solver = Coluna.Algorithm.TreeSearchAlgorithm(
                timelimit = time_limit,
                opt_atol  = 0.0,
                opt_rtol  = rel_gap,
            )
        ),
        "default_optimizer" => cplex_opt,
    )

    # JuMP 1.x: read_from_file(filename) returns a new plain model (no optimizer).
    # We read into it then copy structure into the BlockModel.
    local plain
    try
        plain = read_from_file(lp_file)
    catch e
        emit_json(Dict(
            "method_id"             => "coluna",
            "objective_sense"       => 1,
            "native_status"         => "",
            "native_exit_code"      => -1,
            "status"                => "error",
            "termination"           => "parse_error",
            "objective_value"       => nothing,
            "objective_value_valid" => false,
            "best_bound"            => nothing,
            "best_bound_valid"      => false,
            "wall_time_s"           => 0.0,
            "solver_time_s"         => nothing,
            "nodes"                 => nothing,
            "lp_iterations"         => nothing,
            "bp_iterations"         => nothing,
            "peak_memory_bytes"     => nothing,
            "notes"                 => "parse error: $(sprint(showerror, e))",
        ))
        return
    end

    model = BlockModel(coluna_opt)

    # Copy variables (bounds and integrality) from plain model.
    var_map = Dict{{VariableRef, VariableRef}}()
    for pv in all_variables(plain)
        nm = JuMP.name(pv)
        mv = @variable(model, base_name=nm)
        if is_binary(pv)
            set_binary(mv)
        elseif is_integer(pv)
            set_integer(mv)
        end
        has_lower_bound(pv) && set_lower_bound(mv, lower_bound(pv))
        has_upper_bound(pv) && set_upper_bound(mv, upper_bound(pv))
        var_map[pv] = mv
    end

    # Remap AffExpr from plain-model variables to block-model variables.
    # linear_terms returns (coefficient, variable) pairs in JuMP 1.x.
    function _remap(expr::AffExpr)
        new_e = AffExpr(constant(expr))
        for (coeff, v) in linear_terms(expr)
            add_to_expression!(new_e, coeff, var_map[v])
        end
        return new_e
    end

    # Copy linear constraints, preserving names for block annotation.
    ctr_name_to_ref = Dict{{String, Any}}()
    for (F, S) in list_of_constraint_types(plain)
        (F == VariableRef || F == Vector{{VariableRef}}) && continue
        for c in all_constraints(plain, F, S)
            obj = constraint_object(c)
            nm  = JuMP.name(c)
            f   = _remap(obj.func)
            s   = obj.set
            local nc
            if     s isa MOI.EqualTo{{Float64}};    nc = @constraint(model, f == s.value,  base_name=nm)
            elseif s isa MOI.LessThan{{Float64}};   nc = @constraint(model, f <= s.upper,  base_name=nm)
            elseif s isa MOI.GreaterThan{{Float64}}; nc = @constraint(model, f >= s.lower, base_name=nm)
            elseif s isa MOI.Interval{{Float64}};   nc = @constraint(model, s.lower <= f <= s.upper, base_name=nm)
            else; continue
            end
            isempty(nm) || (ctr_name_to_ref[nm] = nc)
        end
    end

    # Copy objective.
    plain_obj = objective_function(plain, AffExpr)
    set_objective_sense(model, objective_sense(plain))
    set_objective_function(model, _remap(plain_obj))

    name_to_var = Dict{{String, VariableRef}}(JuMP.name(v) => v for v in all_variables(model))

    # 1. Apply DW decomposition (creates the decomposition tree).
    @dantzig_wolfe_decomposition(model, decomp, RuntimeBlocks)

    # 2. Retrieve Annotation objects (not AxisIds) from the tree.
    #    Coluna's MOI.set for VariableDecomposition/ConstraintDecomposition accepts
    #    only Annotation, not AxisId, so we must pass the leaf annotations directly.
    #    Anonymous JuMP variables (base_name=...) are not in model.obj_dict and are
    #    therefore never visited by register_decomposition(); we must annotate every one.
    _master_ann = gettree(model).root.master
    _sp_ann = Dict{{Int,Any}}(
        blk => gettree(model).root.subproblems[RuntimeBlocks[blk]].problem
        for blk in 1:{nblocks}
    )

    # 3. Annotate ALL variables.
    for (nm, var) in name_to_var
        ann = haskey(_VAR_BLOCK, nm) ? _sp_ann[_VAR_BLOCK[nm]] : _master_ann
        BlockDecomposition.setannotation!(model, var, ann)
    end

    # 4. Annotate ALL constraints.
    for (nm, ctr) in ctr_name_to_ref
        ann = haskey(_CTR_BLOCK, nm) ? _sp_ann[_CTR_BLOCK[nm]] : _master_ann
        BlockDecomposition.setannotation!(model, ctr, ann)
    end

    # Time limit set via TreeSearchAlgorithm.timelimit; Coluna ignores MOI.TimeLimitSec.

    obj_sense_raw = objective_sense(model)
    obj_sense_int = (obj_sense_raw == MOI.MAX_SENSE) ? -1 : 1

    # Timed solve.
    t0 = time()
    redirect_stdout(devnull) do
        optimize!(model)
    end
    wall_time = time() - t0

    ts = termination_status(model)

    has_primal = has_values(model)
    obj_val   = nothing
    obj_valid = false
    if has_primal
        try; obj_val = objective_value(model); obj_valid = true; catch; end
    end

    bnd_val   = nothing
    bnd_valid = false
    try
        bv = objective_bound(model)
        if isfinite(bv)
            bnd_val   = bv
            bnd_valid = true
        end
    catch; end

    solver_time = nothing
    try; solver_time = MOI.get(model, MOI.SolveTimeSec()); catch; end

    nodes = nothing
    try; nodes = Int(MOI.get(model, MOI.NodeCount())); catch; end

    status = if     ts == MOI.OPTIMAL;                   "optimal"
             elseif ts == MOI.INFEASIBLE;                "infeasible"
             elseif ts == MOI.TIME_LIMIT && has_primal;  "feasible"
             elseif ts == MOI.TIME_LIMIT;                "unknown"
             elseif ts == MOI.MEMORY_LIMIT;              "unknown"
             else;                                       "error"
             end

    termination = if     ts in (MOI.OPTIMAL, MOI.INFEASIBLE); "normal"
                  elseif ts == MOI.TIME_LIMIT;                 "time_limit"
                  elseif ts == MOI.MEMORY_LIMIT;               "memory_limit"
                  else;                                        "crash"
                  end

    emit_json(Dict(
        "method_id"             => "coluna",
        "objective_sense"       => obj_sense_int,
        "native_status"         => string(ts),
        "native_exit_code"      => 0,
        "status"                => status,
        "termination"           => termination,
        "objective_value"       => obj_val,
        "objective_value_valid" => obj_valid,
        "best_bound"            => bnd_val,
        "best_bound_valid"      => bnd_valid,
        "wall_time_s"           => wall_time,
        "solver_time_s"         => solver_time,
        "nodes"                 => nodes,
        "lp_iterations"         => nothing,
        "bp_iterations"         => nothing,
        "peak_memory_bytes"     => nothing,
        "notes"                 => "",
    ))
end

solve(
    raw"{lp_file}",
    {time_limit},
    {mem_mb},
    {seed},
    {rel_gap},
)
"""

def _julia_dict_entries(name_to_block: dict[str, int]) -> str:
    lines = []
    for name, blk in sorted(name_to_block.items()):
        # Escape backslash, double-quote, and $ (Julia interpolates $var in strings).
        escaped = name.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
        lines.append(f'    "{escaped}" => {blk},')
    return "\n".join(lines)


# Threshold above which we write dicts to CSV files instead of embedding them.
# Julia's parser fails on very large dict literals (~100k+ entries).
_LARGE_DICT_THRESHOLD = 5_000


def generate_script(lp_file: str, nblocks: int,
                    var_to_block: dict[str, int], ctr_to_block: dict[str, int],
                    time_limit: float, mem_mb: int, seed: int, rel_gap: float,
                    var_csv: Optional[str] = None,
                    ctr_csv: Optional[str] = None) -> str:
    """Generate the Julia solver script.

    When var_to_block or ctr_to_block are very large, pass pre-written CSV
    file paths via var_csv / ctr_csv; the generated script will load them
    at runtime instead of embedding a giant literal that overflows Julia's
    parser.
    """
    if var_csv is not None:
        var_block_code = (
            f'begin\n'
            f'    local _f = open(raw"{var_csv}")\n'
            f'    local _d = Dict{{String,Int}}()\n'
            f'    for ln in eachline(_f); k,v = split(ln, "\\t", limit=2); '
            f'_d[k] = parse(Int, strip(v)); end\n'
            f'    close(_f); _d\n'
            f'end'
        )
    else:
        var_block_code = (
            f'Dict{{String,Int}}(\n{_julia_dict_entries(var_to_block)}\n)'
        )

    if ctr_csv is not None:
        ctr_block_code = (
            f'begin\n'
            f'    local _f = open(raw"{ctr_csv}")\n'
            f'    local _d = Dict{{String,Int}}()\n'
            f'    for ln in eachline(_f); k,v = split(ln, "\\t", limit=2); '
            f'_d[k] = parse(Int, strip(v)); end\n'
            f'    close(_f); _d\n'
            f'end'
        )
    else:
        ctr_block_code = (
            f'Dict{{String,Int}}(\n{_julia_dict_entries(ctr_to_block)}\n)'
        )

    return _JULIA_TEMPLATE.format(
        nblocks=nblocks,
        var_block_entries=var_block_code,
        ctr_block_entries=ctr_block_code,
        lp_file=lp_file.replace("\\", "\\\\"),
        time_limit=time_limit,
        mem_mb=mem_mb,
        seed=seed,
        rel_gap=rel_gap,
    )


# ── Runner ─────────────────────────────────────────────────────────────────────

def run_julia(script: str, julia: str, project: str,
              timeout: float) -> tuple[str, str, int, float]:
    with tempfile.NamedTemporaryFile(suffix=".jl", mode="w", delete=False) as f:
        f.write(script)
        script_path = f.name
    try:
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                [julia, f"--project={project}", script_path],
                capture_output=True, text=True, timeout=timeout,
            )
            wall = time.monotonic() - t0
            return proc.stdout, proc.stderr, proc.returncode, wall
        except subprocess.TimeoutExpired:
            wall = time.monotonic() - t0
            return "", "process timeout", -1, wall
        except FileNotFoundError:
            wall = time.monotonic() - t0
            return "", f"julia binary not found: {julia}", -1, wall
    finally:
        os.unlink(script_path)


def parse_output(stdout: str, stderr: str, returncode: int, wall_time: float) -> dict:
    # Julia script emits a single JSON object to stdout.
    stdout = stdout.strip()
    if stdout:
        try:
            result = json.loads(stdout)
            result["wall_time_s"] = wall_time   # use Python-measured wall time
            # Peak memory from this process's children (covers Julia+CPLEX).
            ru = resource.getrusage(resource.RUSAGE_CHILDREN)
            rss = ru.ru_maxrss
            if rss > 0:
                result["peak_memory_bytes"] = rss * 1024 if sys.platform == "linux" else rss
            return result
        except json.JSONDecodeError:
            pass

    notes = (stderr or stdout or "no output from Julia")[:500].strip()
    return {
        "method_id":             "coluna",
        "objective_sense":       1,
        "native_status":         "",
        "native_exit_code":      returncode,
        "status":                "error",
        "termination":           "crash",
        "objective_value":       None,
        "objective_value_valid": False,
        "best_bound":            None,
        "best_bound_valid":      False,
        "wall_time_s":           wall_time,
        "solver_time_s":         None,
        "nodes":                 None,
        "lp_iterations":         None,
        "bp_iterations":         None,
        "peak_memory_bytes":     None,
        "notes":                 notes,
    }


# ── CLI ────────────────────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("lp_file")
    p.add_argument("dec_file")
    p.add_argument("--julia",      default=JULIA_BIN)
    p.add_argument("--project",    default=PROJECT_DIR)
    p.add_argument("--time-limit", type=float, default=TIME_LIMIT_S)
    p.add_argument("--mem-limit",  type=int,   default=MEM_LIMIT_MB)
    p.add_argument("--seed",       type=int,   default=SEED)
    p.add_argument("--rel-gap",    type=float, default=REL_GAP)
    p.add_argument("--output",     default="-")
    args = p.parse_args()

    nblocks, var_to_block, ctr_to_block = parse_dec(args.dec_file, lp_file=args.lp_file)
    if nblocks == 0:
        result = {
            "method_id": "coluna", "objective_sense": 1,
            "native_status": "", "native_exit_code": -1,
            "status": "error", "termination": "parse_error",
            "objective_value": None, "objective_value_valid": False,
            "best_bound": None, "best_bound_valid": False,
            "wall_time_s": 0.0, "solver_time_s": None,
            "nodes": None, "lp_iterations": None,
            "bp_iterations": None, "peak_memory_bytes": None,
            "notes": f"dec file has NBLOCKS=0: {args.dec_file}",
        }
    else:
        # For very large instances write dicts to temp CSV files so Julia's
        # parser is not asked to handle a multi-million-entry dict literal.
        var_csv: Optional[str] = None
        ctr_csv: Optional[str] = None
        _csv_files: list[str] = []
        if len(var_to_block) > _LARGE_DICT_THRESHOLD:
            import tempfile
            with tempfile.NamedTemporaryFile(
                    mode='w', suffix='.csv', delete=False) as fv:
                for k, v in var_to_block.items():
                    fv.write(f'{k}\t{v}\n')
                var_csv = fv.name
                _csv_files.append(var_csv)
        if len(ctr_to_block) > _LARGE_DICT_THRESHOLD:
            import tempfile
            with tempfile.NamedTemporaryFile(
                    mode='w', suffix='.csv', delete=False) as fc:
                for k, v in ctr_to_block.items():
                    fc.write(f'{k}\t{v}\n')
                ctr_csv = fc.name
                _csv_files.append(ctr_csv)
        try:
            script = generate_script(
                args.lp_file, nblocks, var_to_block, ctr_to_block,
                args.time_limit, args.mem_limit, args.seed, args.rel_gap,
                var_csv=var_csv, ctr_csv=ctr_csv,
            )
            # Hard process timeout: solver limit + 3 min startup
            timeout = args.time_limit + 180
            stdout, stderr, rc, wall = run_julia(script, args.julia, args.project, timeout)
            result = parse_output(stdout, stderr, rc, wall)
        finally:
            for f in _csv_files:
                try:
                    os.unlink(f)
                except OSError:
                    pass

    result["lp_file"]  = args.lp_file
    result["dec_file"] = args.dec_file
    # LP file is authoritative for objective sense — override whatever the Julia
    # script detected (MOI.MAX_SENSE detection is unreliable for some instances).
    result["objective_sense"] = _detect_obj_sense_lp(args.lp_file)

    text = json.dumps(result, indent=2) + "\n"
    if args.output == "-":
        sys.stdout.write(text)
    else:
        Path(args.output).write_text(text)

    return 1 if result["status"] == "error" else 0


if __name__ == "__main__":
    sys.exit(main())
