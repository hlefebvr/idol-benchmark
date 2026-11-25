# Development workflows

These are short shared workflows, not additional mandatory tasks. Read AGENTS.md,
SPEC.md and current TODO.txt first. Use only the relevant workflow. No agent-specific
skill installation is necessary; Codex and Claude read the same instructions.

## Add a benchmark adapter
Inspect actual API/CLI and version. Verify same mathematical formulation and
objective. Pin configuration and dependency versions. Capture native output,
normalize status/bounds conservatively, keep metric units and semantics explicit.
Treat errors as unsolved; distinguish parser errors. Never patch external solver.
Check a few small instances locally where dependencies permit. Document limitations.

## Prepare a campaign
Resolve immutable revision and code/input/config digests. Materialize full task
plan. Check remote environment, build and dependency prerequisites before marking
ready. No submissions in setup. Validate directories and executable hashes.
Document exact commands and leave actual HPC submission to maintainer.

## Collect and normalize results
Stage, reconcile planned tasks against outputs and scheduler states, distinguish
missing from failure, check identity/checksums and duplicates. Retain native and
normalized fields. Promote complete snapshot atomically; preserve permanent
references/releases and prevent duplicate import chronology changes. Strip logs
and sensitive data from tracked results and public output.

## Review scientific comparisons
Use fixed manifest denominator, exact solved-event ECDFs, consistent units and
metric definitions. Treat timeout/error at cap only in penalized summaries.
Include proven infeasibility, do not count invalid/disputed solved claims as
confirmed. Check objective sense and interval consistency. Separate correctness
conflicts, execution errors and speed regressions. Show coverage and provenance.
Manually inspect counts and ECDF endpoints; no dedicated automated suite.

## Build and deploy website
Run offline analysis from retained statistics; ensure missing results and empty
archive are represented honestly. Inspect interactive figures, hover metadata,
filters and relative assets. Configure Pages workflow to build from committed
stats on push to main, upload static output and deploy with scoped permissions.
Never push or publish yourself; no HPC access from CI. Document Pages activation.
