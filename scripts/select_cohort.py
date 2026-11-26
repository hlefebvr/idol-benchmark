#!/usr/bin/env python3
"""
Striplib cohort selection for the MILP/Striplib benchmark.

Queries the Striplib REST API to build a reproducible ~200-instance manifest.
Selection is independent of solver performance; uses seed-based stratified
sampling across families.

Usage:
    python3 scripts/select_cohort.py [--dry-run] [--out benchmarks/milp/striplib/manifest.csv]

Requires: requests, PyYAML (see requirements.txt)

The selection algorithm:
1. Fetch the full category tree to discover all families.
2. Determine per-family budget: proportional to min(family_size, CAP),
   normalized to TARGET total. Small families take all eligible instances.
3. Within each family, sort instances by var count and sample uniformly
   across the size range (every k-th, by index after sorting).
4. For each selected instance, pick the decomposition with the latest GCG
   version (breaking ties by UUID lexicographic order).
5. Write manifest CSV with instance metadata and chosen decomposition UUID.
   File checksums are added separately after download (task acquisition step).

Constants (change requires maintainer approval):
  SEED = 42       reproducibility seed for tie-breaking / shuffle
  TARGET = 200    target cohort size
  CAP = 25        max instances per large family
  SMOKE_N = 5     number of small smoke instances to tag
"""

import argparse
import csv
import hashlib
import json
import random
import sys
import time
from pathlib import Path

try:
    import requests
except ImportError:
    sys.exit("Install requests: pip install requests")

API_BASE = "https://striplib.or.rwth-aachen.de/api"
SEED = 42
TARGET = 200
CAP = 25
SMOKE_N = 5
OVERSAMPLE = 4      # candidate multiplier per family to absorb no-.dec instances
REQUEST_DELAY = 0.0  # no delay; server allows unauthenticated bursts
CACHE_FILE = Path(".striplib_cache.json")

rng = random.Random(SEED)
_cache: dict = {}


def _load_cache():
    global _cache
    if CACHE_FILE.exists():
        try:
            _cache = json.loads(CACHE_FILE.read_text())
        except Exception:
            _cache = {}


def _save_cache():
    CACHE_FILE.write_text(json.dumps(_cache))


def get(path: str, params: dict | None = None, retries: int = 5) -> dict | None:
    """Fetch JSON from path+params. Returns None on 500 (treat as empty)."""
    url = f"{API_BASE}{path}"
    cache_key = url + "?" + "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
    if cache_key in _cache:
        return _cache[cache_key]
    for attempt in range(retries):
        try:
            resp = requests.get(url, params=params, timeout=45)
            if resp.status_code == 500:
                print(f"  500 on {url} params={params} → skipping", file=sys.stderr)
                _cache[cache_key] = None
                _save_cache()
                return None
            resp.raise_for_status()
            time.sleep(REQUEST_DELAY)
            data = resp.json()
            _cache[cache_key] = data
            _save_cache()
            return data
        except requests.RequestException as e:
            if attempt == retries - 1:
                print(f"  failed {url}: {e}", file=sys.stderr)
                return None
            wait = 2 ** (attempt + 1)
            print(f"  retry {attempt+1}/{retries} after {wait}s: {e}", file=sys.stderr)
            time.sleep(wait)
    assert False  # unreachable


def paginate(path: str, params: dict | None = None):
    """Yield all items across paginated results."""
    p = dict(params or {})
    page = 1
    while True:
        p["page"] = page
        data = get(path, p)
        if data is None:
            break
        results = data.get("results", [])
        yield from results
        if not data.get("next"):
            break
        page += 1


def paginate_sampled(path: str, total_count: int, target: int,
                     params: dict | None = None):
    """
    Fetch just enough pages to get `target` evenly-spaced instances from
    `total_count` items without fetching every page.  Returns a list of
    instance dicts.
    """
    p = dict(params or {})
    page_size = 10  # Striplib default
    total_pages = (total_count + page_size - 1) // page_size

    if total_count <= target * 2:
        # Small enough to just get everything.
        return list(paginate(path, params))

    # Pick `target` page indices spread uniformly over [1, total_pages].
    step = total_pages / target
    page_indices = sorted(set(
        int(i * step) + 1 for i in range(target)
    ))
    page_indices = [min(i, total_pages) for i in page_indices]

    results = []
    seen_pages = set()
    for pg in page_indices:
        if pg in seen_pages:
            continue
        seen_pages.add(pg)
        p["page"] = pg
        data = get(path, p)
        if data is None:
            continue
        results.extend(data.get("results", []))
    return results


def fetch_category_tree() -> list[dict]:
    """Return flat list of root-level problem categories with uuid and count."""
    data = get("/category-tree/")
    # Response has shape: {tree: [...], leaf_categories: [...], ...}
    # We use the root nodes of `tree` (items with root=True) as our families,
    # because they correspond to distinct MILP problem types.
    cats = []
    for node in data.get("tree", []):
        if not node.get("root"):
            continue
        uuid = node.get("key")
        name = node.get("short_label") or node.get("name", "")
        clearname = node.get("label") or name
        count = node.get("instance_count", 0)
        if uuid and count > 0:
            cats.append({
                "uuid": uuid,
                "name": name,
                "clearname": clearname,
                "count": count,
            })
    return cats


def fetch_instances_for_category(cat_uuid: str, total: int,
                                 target: int) -> list[dict]:
    params = {"category": cat_uuid}
    if total <= target * 2:
        return list(paginate("/instances/", params))
    return paginate_sampled("/instances/", total, target, params)


def pick_decomposition(instance_uuid: str) -> dict | None:
    """Return the best decomposition for this instance (latest GCG version).

    NOTE: The Striplib API returns 500 when combining instance__uuid with a
    page parameter, so we fetch only the first (unpaginated) page here.
    Instances typically have 2-4 decompositions, well below the 10-item limit.
    """
    # Do NOT pass page= — it triggers a server 500.
    data = get("/decompositions/", {"instance__uuid": instance_uuid})
    if data is None:
        return None
    items = data.get("results", [])
    items = [d for d in items if str(d.get("dec_file", "")).lower() == "true"]
    if not items:
        return None
    items.sort(key=lambda d: (d.get("version", ""), d.get("uuid", "")),
               reverse=True)
    return items[0]


def compute_allocation(cats: list[dict]) -> dict[str, int]:
    """
    Proportional allocation capped at CAP per family, summing to TARGET.
    Small families take all their instances.
    """
    # Weight = min(count, CAP)
    weights = {c["uuid"]: min(c["count"], CAP) for c in cats}
    total_weight = sum(weights.values())
    raw = {uid: TARGET * w / total_weight for uid, w in weights.items()}

    # Floor then distribute leftover to largest remainders.
    floored = {uid: int(v) for uid, v in raw.items()}
    remainder = TARGET - sum(floored.values())
    fractional = sorted(raw.items(), key=lambda x: x[1] - int(x[1]),
                        reverse=True)
    for uid, _ in fractional[:remainder]:
        floored[uid] += 1

    # Never exceed actual count.
    for c in cats:
        floored[c["uuid"]] = min(floored[c["uuid"]], c["count"])

    return floored


def select_instances(instances: list[dict], target: int) -> list[dict]:
    """
    From a list of instance dicts, pick `target` using uniform stride
    over size-sorted list (ascending vars).  Deterministic.
    """
    if not instances:
        return []
    # Sort by var count then UUID for determinism.
    sorted_inst = sorted(instances, key=lambda x: (x.get("vars") or 0, x.get("uuid", "")))
    n = len(sorted_inst)
    target = min(target, n)
    if target == n:
        return sorted_inst
    # Uniform stride sampling.
    step = n / target
    picked = [sorted_inst[int(i * step)] for i in range(target)]
    return picked


def _fetch_candidates(cat_uuid: str, total: int, alloc: int) -> list[dict]:
    """Fetch up to alloc*OVERSAMPLE candidates for size-diversity filtering."""
    n = min(total, alloc * OVERSAMPLE)
    if total <= n:
        return list(paginate("/instances/", {"category": cat_uuid}))
    return paginate_sampled("/instances/", total, n, {"category": cat_uuid})


def _select_with_dec(instances: list[dict], alloc: int,
                     exclude: set | None = None) -> list[tuple[dict, dict]]:
    """Sort candidates by var count, filter to those with .dec, stride-sample alloc.

    Returns list of (instance, decomposition) pairs.
    """
    sorted_inst = sorted(instances,
                         key=lambda x: (x.get("vars") or 0, x.get("uuid", "")))
    with_dec = []
    for inst in sorted_inst:
        if exclude and inst["uuid"] in exclude:
            continue
        dec = pick_decomposition(inst["uuid"])
        if dec:
            with_dec.append((inst, dec))
    if not with_dec:
        return []
    n = len(with_dec)
    target = min(alloc, n)
    if target == n:
        return with_dec
    step = n / target
    return [with_dec[int(i * step)] for i in range(target)]


def _make_row(c: dict, inst: dict, dec: dict) -> dict:
    name_base = inst["name"].replace(".lp", "").replace(".mps", "")
    return {
        "instance_id": f"striplib_{c['name']}_{name_base}",
        "family": c["name"],
        "family_clearname": c["clearname"],
        "striplib_uuid": inst["uuid"],
        "name": inst.get("name", ""),
        "lp_file": inst.get("lp_file", ""),
        "n_vars": inst.get("vars", ""),
        "n_bin_vars": inst.get("bin_vars", ""),
        "n_int_vars": inst.get("int_vars", ""),
        "n_cont_vars": inst.get("cont_vars", ""),
        "n_constraints": inst.get("constr", ""),
        "n_linking_constraints": inst.get("linknaps_constr", ""),
        "decomp_uuid": dec["uuid"],
        "decomp_name": dec.get("name", ""),
        "decomp_version": dec.get("version", ""),
        "decomp_nblocks": dec.get("NBLOCKS", ""),
        "decomp_nlinkingvars": dec.get("nlinkingvars", ""),
        "decomp_nmasterconss": dec.get("nmasterconss", ""),
        # Checksums added after download
        "sha256_lp": "",
        "sha256_dec": "",
        "smoke": "",
        "notes": "",
    }


def build_manifest(dry_run: bool = False) -> list[dict]:
    print("Fetching category tree...", file=sys.stderr)
    cats = fetch_category_tree()
    print(f"  Found {len(cats)} leaf categories, "
          f"total instances: {sum(c['count'] for c in cats)}", file=sys.stderr)

    allocation = compute_allocation(cats)
    print("\nPlanned allocation:", file=sys.stderr)
    for c in sorted(cats, key=lambda x: -x["count"]):
        alloc = allocation[c["uuid"]]
        print(f"  {c['name']:30s} {c['count']:5d} instances → {alloc:3d} planned",
              file=sys.stderr)
    print(f"  TOTAL planned: {sum(allocation.values())}", file=sys.stderr)

    if dry_run:
        print("\n--dry-run: stopping before API enumeration.", file=sys.stderr)
        return []

    _load_cache()

    # Phase 1: per-family selection (only instances with a .dec file).
    rows = []
    selected_by_family: dict[str, set] = {}  # cat_uuid → set of instance UUIDs

    for c in cats:
        alloc = allocation[c["uuid"]]
        if alloc == 0:
            continue
        print(f"\nProcessing {c['name']} ({c['count']} → {alloc})...", file=sys.stderr)
        raw = _fetch_candidates(c["uuid"], c["count"], alloc)
        seen: dict = {}
        for inst in raw:
            seen[inst["uuid"]] = inst
        selected = _select_with_dec(list(seen.values()), alloc)
        selected_by_family[c["uuid"]] = {inst["uuid"] for inst, _ in selected}
        actual = len(selected)
        if actual < alloc:
            print(f"  WARNING: only {actual}/{alloc} candidates have a .dec",
                  file=sys.stderr)
        for inst, dec in selected:
            rows.append(_make_row(c, inst, dec))
        print(f"  → {actual} selected", file=sys.stderr)

    # Phase 2: fill shortfall from largest families.
    shortfall = TARGET - len(rows)
    if shortfall > 0:
        print(f"\nFilling shortfall of {shortfall} from large families...",
              file=sys.stderr)
        for c in sorted(cats, key=lambda x: -x["count"]):
            if shortfall <= 0:
                break
            exclude = selected_by_family.get(c["uuid"], set())
            # Fetch a wider set of candidates to find extras.
            extra_n = min(c["count"], len(exclude) + shortfall * OVERSAMPLE)
            raw = paginate_sampled("/instances/", c["count"], extra_n,
                                   {"category": c["uuid"]})
            seen = {inst["uuid"]: inst for inst in raw}
            extras = _select_with_dec(list(seen.values()), shortfall, exclude=exclude)
            if not extras:
                continue
            take = min(shortfall, len(extras))
            for inst, dec in extras[:take]:
                rows.append(_make_row(c, inst, dec))
                selected_by_family.setdefault(c["uuid"], set()).add(inst["uuid"])
                shortfall -= 1
            print(f"  filled {take} from {c['name']}", file=sys.stderr)

    if shortfall > 0:
        print(f"WARNING: could not fill all slots; final count = {len(rows)}",
              file=sys.stderr)

    # Tag SMOKE_N smallest instances for local smoke runs.
    rows.sort(key=lambda r: (int(r["n_vars"]) if r["n_vars"] else 999999,
                             r["instance_id"]))
    for r in rows[:SMOKE_N]:
        r["smoke"] = "yes"

    return rows


def write_manifest(rows: list[dict], out_path: Path):
    if not rows:
        print("No rows to write.", file=sys.stderr)
        return
    fieldnames = list(rows[0].keys())
    with open(out_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nWrote {len(rows)} rows to {out_path}", file=sys.stderr)
    print(f"Total instances (all have .dec): {len(rows)}", file=sys.stderr)
    print(f"Smoke instances: {sum(1 for r in rows if r['smoke']=='yes')}",
          file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true",
                        help="Print allocation only, do not query instances.")
    parser.add_argument("--out", default="benchmarks/milp/striplib/manifest.csv",
                        help="Output manifest path.")
    args = parser.parse_args()

    rows = build_manifest(dry_run=args.dry_run)
    if not args.dry_run:
        write_manifest(rows, Path(args.out))


if __name__ == "__main__":
    main()
