# Start here — idol-benchmark

This is an instruction kit for a fresh, empty hlefebvr/idol-benchmark working tree.
It does not contain implementation, campaign data, or an actual Actions workflow.
Extract all files at repository root. Keep existing Git metadata if present; do
not delete or rewrite remote history. The maintainer handles any reset of the old
repository. Commit the instruction files on the intended development branch.

Start Codex or Claude Code with:

    Read AGENTS.md, SPEC.md, SKILLS.md and TODO.txt. We are starting from an
    empty repository. Implement task 01 first and proceed in numerical order,
    respecting decision gates. Ask me for missing HPC configuration. Never
    submit real jobs, push or publish on my behalf. Write the GitHub Actions
    workflow that deploys the generated static site on push to main.

After implementation, the intended usage is:

    ./setup.sh <idol-tag-or-commit>     # local; compile remotely, no jobs
    ./submit.sh --local                # local smoke (after local prerequisites)
    # SSH into HPC prepared submission directory:
    ./submit.sh                        # manually submit; full campaign reset
    # Back locally, after jobs finish:
    ./analyze.sh                       # collect stats and build site/
    ./analyze.sh --no-download          # rebuild from saved stats alone
    # Review, commit stats/code, then push to main yourself.

Enable GitHub Settings > Pages > Source: GitHub Actions when the workflow is
ready. Expected project URL is https://hlefebvr.github.io/idol-benchmark/ unless
customized. Private-repository Pages requires a qualifying GitHub plan; published
Pages content may be public. Do not change repository visibility without approval.
Official documentation: https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages

AGENTS.md is the shared authority; CLAUDE.md imports it. SPEC.md specifies the
scientific/operational details. TODO.txt is the ordered implementation backlog.
SKILLS.md provides lightweight shared procedures, avoiding duplicate skill trees.
