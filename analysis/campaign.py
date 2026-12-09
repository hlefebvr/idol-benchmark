"""
Campaign index: tracks all imported campaigns for a benchmark cohort and
maintains the baseline/previous/latest/releases pointers used by analysis.

Campaign chronology is import order, not git graph order.
Permanent campaigns (baseline, all releases) are never pruned.
"""

from dataclasses import dataclass, field, asdict, fields
from pathlib import Path
from typing import Optional
import json

SCHEMA_VERSION = 1


@dataclass
class CampaignMeta:
    """Metadata for one completed and imported campaign."""
    id: str                          # "<YYYY-MM-DD>-<short_sha>" or similar
    idol_revision: Optional[str]     # full 40-char SHA; None for external refs
    idol_tag: Optional[str]          # release tag if applicable; None otherwise
    requested_ref: str               # the ref passed to setup.sh (tag, branch, SHA)
    benchmark_sha: str               # git SHA of this repo used for the run
    manifest_digest: str             # sha256 of manifest.csv used
    import_timestamp: str            # ISO 8601 when this campaign was imported locally
    run_date: str                    # YYYY-MM-DD of HPC execution
    complete: bool                   # all 1000 jobs in terminal state
    n_planned: int                   # total planned rows (should equal 1000)
    n_complete: int                  # rows in terminal state (complete + failures)
    n_solved: int                    # rows with status in {optimal, infeasible}
    solver_versions: dict            # {"cplex": "22.1.1", "gcg": "4.0.0", …}
    machine_info: dict               # {"hostname": …, "cpu_model": …, "os": …}
    slurm_info: dict                 # {"partition": …, "job_array_id": …}
    # Full ISO submission timestamp — seconds precision, stable across re-imports.
    submitted_at: str = ""
    # Reference campaign ID reused for external methods (gcg, coluna), or null
    # if those methods were re-run in this campaign.
    external_reference_id: Optional[str] = None
    # Roles assigned after import; set by update_index().
    roles: list = field(default_factory=list)   # subset of: baseline previous latest


@dataclass
class CampaignIndex:
    """Index of all campaigns for one benchmark cohort."""
    schema_version: int
    benchmark: str                   # "milp/striplib"
    manifest_digest: str             # digest of the locked manifest
    campaigns: list                  # list of CampaignMeta dicts (not dataclasses for JSON)
    # Chronological roles — set to campaign ID or null
    baseline_id: Optional[str]       # first complete campaign ever (permanent)
    previous_id: Optional[str]       # second-most-recent complete campaign (rolling)
    latest_id: Optional[str]         # most recent complete campaign (rolling)
    releases: dict                   # {tag: campaign_id} for all tagged releases
    # Reference campaigns (cplex, gcg, coluna) tracked separately
    refs_campaigns: list = field(default_factory=list)   # list of ref campaign dicts
    refs_latest_id: Optional[str] = None                 # most recently imported ref campaign
    # Most recently submitted incomplete campaign (primary for live preview)
    ongoing_id: Optional[str] = None
    # All currently incomplete campaigns, ordered by submission date (oldest first)
    ongoing_ids: list = field(default_factory=list)


EMPTY_INDEX = CampaignIndex(
    schema_version=SCHEMA_VERSION,
    benchmark="milp/striplib",
    manifest_digest="",
    campaigns=[],
    baseline_id=None,
    previous_id=None,
    latest_id=None,
    releases={},
)


def load_index(path: Path) -> CampaignIndex:
    d = json.loads(path.read_text())
    # Accept indexes written before refs_campaigns/refs_latest_id were added.
    known = {f.name for f in fields(CampaignIndex)}
    filtered = {k: v for k, v in d.items() if k in known}
    return CampaignIndex(**{**asdict(EMPTY_INDEX), **filtered})


def save_index(index: CampaignIndex, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(index), indent=2) + "\n")


def update_index(index: CampaignIndex, new_meta: CampaignMeta) -> CampaignIndex:
    """
    Add or replace a campaign entry and recompute baseline/previous/latest.
    Campaigns that hold permanent roles (baseline, releases) are never pruned.
    """
    existing_ids = {c["id"] for c in index.campaigns}
    if new_meta.id in existing_ids:
        index.campaigns = [c for c in index.campaigns if c["id"] != new_meta.id]
    index.campaigns.append(asdict(new_meta))

    # Sort complete campaigns by submission date for role assignment.
    # Primary key: submitted_at (full ISO timestamp from campaign_meta.json) —
    # stable across re-imports and precise to the second.
    # Fallback to run_date (date only) then import_timestamp for older entries.
    def _submission_key(c: dict) -> tuple:
        submitted = c.get("submitted_at") or ""
        return (submitted or c.get("run_date") or "", c.get("import_timestamp") or "")

    complete = sorted(
        [c for c in index.campaigns if c["complete"]],
        key=_submission_key,
    )

    # Baseline is the first complete campaign ever; never reassigned.
    if index.baseline_id is None and complete:
        index.baseline_id = complete[0]["id"]

    if complete:
        index.latest_id = complete[-1]["id"]
        index.previous_id = complete[-2]["id"] if len(complete) >= 2 else None

    # ongoing_id = most recently SUBMITTED incomplete campaign when one exists;
    # otherwise the most recently imported complete campaign.
    # Use run_date (submission date from campaign_meta) to order incomplete campaigns
    # so that a force-complete re-import of an older campaign never hides a newer one.
    if index.campaigns:
        incomplete = sorted(
            [c for c in index.campaigns if not c.get("complete")],
            key=lambda c: c.get("run_date", "") or c.get("import_timestamp", ""),
        )
        if incomplete:
            # Newest incomplete campaign is the primary ongoing one.
            index.ongoing_id = incomplete[-1]["id"]
            # Expose ALL incomplete campaign IDs for multi-campaign version comparison.
            index.ongoing_ids = [c["id"] for c in incomplete]
        else:
            # All complete: ongoing = latest (no banner shown).
            index.ongoing_id = index.latest_id
            index.ongoing_ids = []

    # Tag releases: if the campaign carries a tag, register it.
    if new_meta.idol_tag and new_meta.complete:
        index.releases[new_meta.idol_tag] = new_meta.id

    # Update roles lists on each campaign dict.
    role_map: dict[str, list] = {}
    if index.baseline_id:
        role_map.setdefault(index.baseline_id, []).append("baseline")
    if index.previous_id:
        role_map.setdefault(index.previous_id, []).append("previous")
    if index.latest_id:
        role_map.setdefault(index.latest_id, []).append("latest")
    for tag, cid in index.releases.items():
        role_map.setdefault(cid, []).append(f"release:{tag}")

    for c in index.campaigns:
        c["roles"] = role_map.get(c["id"], [])

    return index


def update_refs(index: CampaignIndex, ref_meta: dict) -> CampaignIndex:
    """Register or replace a reference campaign entry and update refs_latest_id.

    refs_latest_id points to the most recently submitted campaign that covers
    CPLEX (the primary reference). Coluna-only campaigns are registered but
    do not replace refs_latest_id so the CPLEX/GCG anchor is preserved.
    """
    existing_ids = {c["id"] for c in index.refs_campaigns}
    if ref_meta["id"] in existing_ids:
        index.refs_campaigns = [c for c in index.refs_campaigns
                                 if c["id"] != ref_meta["id"]]
    index.refs_campaigns.append(ref_meta)

    # Prefer a campaign that includes cplex as refs_latest_id anchor.
    cplex_campaigns = [c for c in index.refs_campaigns
                       if "cplex" in c.get("methods", [])]
    anchor_pool = cplex_campaigns if cplex_campaigns else index.refs_campaigns
    if anchor_pool:
        index.refs_latest_id = max(
            anchor_pool,
            key=lambda c: c.get("submitted_at") or c.get("import_timestamp") or "",
        )["id"]
    return index
