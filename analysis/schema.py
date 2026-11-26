"""
Canonical result schema and normalization for the MILP/Striplib benchmark.

All solver outputs are translated to these fields before storage or analysis.
Null/None means unavailable; never use 0 as a missing value.
Mathematical infinities are stored as the strings "+inf" / "-inf", never as
JSON NaN or Infinity literals.

Status vocabulary
-----------------
Mathematical status (what the solver proved):
  optimal     proven optimal within REL_GAP tolerance, valid bound certificate
  infeasible  proven infeasible
  feasible    feasible solution found, optimality not proven
  unknown     no feasible solution, optimality not proven (normal at time limit)

Termination category (why it stopped):
  normal       solver-declared optimal or infeasible
  time_limit   wall-time budget exhausted
  memory_limit memory budget exhausted
  node_limit   node/iteration limit (if explicitly set)
  crash        solver or adapter process crashed (non-zero exit, no output)
  oom_kill     killed by OS/SLURM OOM handler
  parse_error  instance or decomposition could not be parsed
  missing      no result file and no terminal SLURM state
  pending      job submitted, not yet finished

A "solved event" for ECDF purposes requires status in {optimal, infeasible}
with a valid termination (normal, possibly time_limit for infeasible proofs).
"""

from dataclasses import dataclass, field, fields, asdict
from typing import Optional
import csv
import json
from pathlib import Path

# ── Resource profile ──────────────────────────────────────────────────────────

TIME_LIMIT_S: int = 3600
MEM_LIMIT_BYTES: int = 10 * 1024 ** 3   # 10 GiB
THREADS: int = 1
SEED: int = 0
REL_GAP: float = 1e-4

# Gap formula: |primal_min - dual_min| / max(|primal_min|, |dual_min|, 1.0)
# where primal_min and dual_min are bounds normalized to minimization sense.
GAP_DENOMINATOR_FLOOR: float = 1.0

# ── Vocabulary constants ───────────────────────────────────────────────────────

class Status:
    OPTIMAL    = "optimal"
    INFEASIBLE = "infeasible"
    FEASIBLE   = "feasible"
    UNKNOWN    = "unknown"
    ERROR      = "error"
    MISSING    = "missing"
    PENDING    = "pending"

SOLVED_STATUSES = {Status.OPTIMAL, Status.INFEASIBLE}

class Termination:
    NORMAL       = "normal"
    TIME_LIMIT   = "time_limit"
    MEMORY_LIMIT = "memory_limit"
    NODE_LIMIT   = "node_limit"
    CRASH        = "crash"
    OOM_KILL     = "oom_kill"
    PARSE_ERROR  = "parse_error"
    MISSING      = "missing"
    PENDING      = "pending"

SCHEMA_VERSION = 1

# ── Result row ────────────────────────────────────────────────────────────────

@dataclass
class ResultRow:
    # ── Identity ──────────────────────────────────────────────────────────────
    schema_version: int = SCHEMA_VERSION
    campaign_id: str = ""         # "<date>-<short_sha>" of the idol campaign
    reference_id: Optional[str] = None  # non-null when row reused from prior campaign
    dataset_id: str = "milp/striplib"
    instance_id: str = ""
    instance_sha256_lp: str = ""  # from manifest; verifies input identity
    method_id: str = ""
    config_digest: str = ""       # sha256 of effective method configuration JSON

    # ── Experiment context ─────────────────────────────────────────────────────
    idol_revision: Optional[str] = None  # full 40-char SHA; None for external refs
    idol_tag: Optional[str] = None       # release tag if applicable
    benchmark_sha: str = ""              # git SHA of this repo at run time
    seed: int = SEED
    threads: int = THREADS
    time_limit_s: int = TIME_LIMIT_S
    mem_limit_bytes: int = MEM_LIMIT_BYTES
    rel_gap_target: float = REL_GAP
    run_timestamp: Optional[str] = None  # ISO 8601 start time on compute node

    # ── Solver versions (recorded at run time) ─────────────────────────────────
    solver_version: str = ""     # primary solver e.g. "CPLEX 22.1.1"
    solver_stack: str = ""       # full stack e.g. "GCG 4.0 / SCIP 9.0 / SoPlex 7.0"

    # ── Native solver output (preserved verbatim) ─────────────────────────────
    native_status: str = ""      # solver's own status string
    native_exit_code: Optional[int] = None
    slurm_state: str = ""        # SLURM job state if available (COMPLETED, TIMEOUT…)

    # ── Normalized outcome ─────────────────────────────────────────────────────
    status: str = Status.MISSING
    termination: str = Termination.MISSING

    # Objective sense: +1 for minimization, -1 for maximization (from instance)
    objective_sense: int = 1

    # Primal/dual bounds in original problem sense (None = unavailable)
    # Store "+inf"/"-inf" as strings for infinities, never JSON Infinity.
    objective_value: Optional[float] = None   # best primal bound
    best_bound: Optional[float] = None        # best dual bound
    objective_value_valid: bool = False       # solver certifies this bound
    best_bound_valid: bool = False

    # Normalized to minimization: sense * value
    objective_value_min: Optional[float] = None
    best_bound_min: Optional[float] = None

    # Gap: |obj_min - bnd_min| / max(|obj_min|, |bnd_min|, GAP_DENOMINATOR_FLOOR)
    # None if either bound missing or invalid
    relative_gap: Optional[float] = None

    # ── Performance metrics ────────────────────────────────────────────────────
    # None = unavailable or not applicable for this method; never fabricate 0.
    wall_time_s: Optional[float] = None        # measured wall time (solve pipeline)
    solver_time_s: Optional[float] = None      # solver-reported solve time
    nodes: Optional[int] = None                # B&B nodes explored
    # CG/B&P iterations: use only if method actually performs column generation.
    # For CPLEX direct: LP simplex iterations (different semantics — label clearly).
    lp_iterations: Optional[int] = None
    bp_iterations: Optional[int] = None        # B&P master iterations (idol/Coluna)
    peak_memory_bytes: Optional[int] = None    # peak RSS covering full process tree

    # ── Validation ────────────────────────────────────────────────────────────
    validation_warnings: str = ""   # pipe-separated list of warning strings
    contradiction_id: str = ""      # non-empty if cross-method inconsistency found
    notes: str = ""                 # sanitized error/warning message


RESULT_FIELDS: list[str] = [f.name for f in fields(ResultRow)]


# ── Helper functions ──────────────────────────────────────────────────────────

def compute_gap(obj: Optional[float], bound: Optional[float],
                sense: int = 1) -> Optional[float]:
    """Gap normalized to minimization sense. Returns None if either bound missing."""
    if obj is None or bound is None:
        return None
    obj_min = sense * obj
    bnd_min = sense * bound
    denom = max(abs(obj_min), abs(bnd_min), GAP_DENOMINATOR_FLOOR)
    return abs(obj_min - bnd_min) / denom


def fill_derived(row: ResultRow) -> ResultRow:
    """Fill objective_value_min, best_bound_min, relative_gap from raw fields."""
    if row.objective_value is not None and row.objective_value_valid:
        row.objective_value_min = row.objective_sense * row.objective_value
    if row.best_bound is not None and row.best_bound_valid:
        row.best_bound_min = row.objective_sense * row.best_bound
    row.relative_gap = compute_gap(
        row.objective_value if row.objective_value_valid else None,
        row.best_bound if row.best_bound_valid else None,
        row.objective_sense,
    )
    return row


def is_solved(row: ResultRow) -> bool:
    """True iff this row counts as a solved event for ECDF purposes."""
    return row.status in SOLVED_STATUSES


def validate_row(row: ResultRow) -> list[str]:
    """Return list of validation warnings; empty means clean."""
    w: list[str] = []

    if row.status == Status.OPTIMAL:
        if not row.objective_value_valid or row.objective_value is None:
            w.append("optimal: missing or invalid objective_value")
        if not row.best_bound_valid or row.best_bound is None:
            w.append("optimal: missing or invalid best_bound")
        if row.wall_time_s is None:
            w.append("optimal: no wall_time_s")
        if row.relative_gap is not None and row.relative_gap > REL_GAP * 10:
            w.append(f"optimal: gap {row.relative_gap:.2e} exceeds tolerance")

    if row.status in (Status.OPTIMAL, Status.FEASIBLE):
        if row.objective_value_valid and row.best_bound_valid \
                and row.objective_value is not None and row.best_bound is not None:
            obj_min = row.objective_sense * row.objective_value
            bnd_min = row.objective_sense * row.best_bound
            # For minimization: dual <= primal; allow small numerical slop.
            slack = 1e-6 * max(abs(obj_min), 1.0)
            if bnd_min > obj_min + slack:
                w.append(
                    f"invalid bounds: dual_min={bnd_min:.6g} > primal_min={obj_min:.6g}"
                )

    return w


# ── CSV I/O ───────────────────────────────────────────────────────────────────

def write_results_csv(rows: list[ResultRow], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=RESULT_FIELDS)
        w.writeheader()
        for row in rows:
            w.writerow(asdict(row))


def _coerce_field(v: str, fobj) -> object:
    """
    Coerce a CSV string value to the declared field type.

    Works with both old-style string annotations ("Optional[float]") and
    modern Python type objects (float | None, introduced in 3.10+).
    """
    import typing, dataclasses

    ft = fobj.type
    # Resolve string annotations to actual type objects where possible.
    if isinstance(ft, str):
        try:
            ft = eval(ft, {"Optional": typing.Optional,  # noqa: S307
                           "int": int, "float": float, "bool": bool,
                           "str": str, "list": list, "dict": dict})
        except Exception:
            pass

    origin   = typing.get_origin(ft)
    ft_args  = typing.get_args(ft) if origin is not None else ()
    is_opt   = type(None) in ft_args
    base_t   = next((a for a in ft_args if a is not type(None)), ft) if ft_args else ft
    default  = fobj.default if fobj.default is not dataclasses.MISSING else None

    if v == "" or v is None:
        return None if is_opt else default
    if base_t is int:
        try:
            return int(float(v))   # handles "5.0" written by Python
        except (ValueError, TypeError):
            return default
    if base_t is float:
        try:
            return float(v)
        except (ValueError, TypeError):
            return default
    if base_t is bool:
        return v.lower() in ("true", "1", "yes")
    return v   # str and other types kept as-is


def read_results_csv(path: Path) -> list[ResultRow]:
    field_map = {f.name: f for f in fields(ResultRow)}
    rows = []
    with open(path, newline="") as f:
        for rec in csv.DictReader(f):
            coerced = {
                fname: _coerce_field(rec.get(fname, ""), fobj)
                for fname, fobj in field_map.items()
            }
            rows.append(ResultRow(**coerced))
    return rows
