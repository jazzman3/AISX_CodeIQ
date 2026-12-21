# AISX CodeIQ v1.0.0
Enterprise-oriented repository intelligence and human-approved code change platform.
A working single-node reference: immutable snapshots, FTS5 search with source coordinates,
Python AST review, import graph, narrow deterministic repair with generated regression tests,
manual proposals, independent test-evidence/review gates, operator-only Docker runner and
explicit draft GitHub PR publisher. Optional Tree-sitter, LangGraph, GitPython and LLM adapters.
Read-only MCP stdio tools. No automatic merge or arbitrary code execution in the API.
Use public/synthetic data only. Do not deploy unchanged to the public internet.

## Quickstart Windows (VS Code)
Extract AISX_CodeIQ and open root. Python 3.11/3.12.
    python -m venv .venv
    .\.venv\Scripts\Activate.ps1
    python -m pip install ".[dev]"
    python -m pytest -q
    $dev = python -c "import secrets; print(secrets.token_urlsafe(32))"
    $runner = python -c "import secrets; print(secrets.token_urlsafe(32))"
    $reviewer = python -c "import secrets; print(secrets.token_urlsafe(32))"
    $env:CODEIQ_TOKENS = (@{
      $dev = @{tenant='demo';actor='developer';role='developer'}
      $runner = @{tenant='demo';actor='tester';role='runner'}
      $reviewer = @{tenant='demo';actor='reviewer';role='reviewer'}
    } | ConvertTo-Json -Depth 5 -Compress)
    $env:CODEIQ_API_TOKEN = $dev
    python -m codeiq
Visit http://127.0.0.1:8000; connect with developer token retrieved privately.
Load synthetic demo; inspect findings, search add_item, propose fix. Switch to runner
in approved external test environment, then independent reviewer after valid evidence.
In another activated terminal with developer token:
    python -m scripts.demo
It ingests fixtures and generates a proposal; no actual sandbox test or approval performed.
## Linux/macOS
    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install ".[dev]"
    export CODEIQ_TOKENS=$(python -c 'import secrets,json; print(json.dumps({secrets.token_urlsafe(32):{"tenant":"demo","actor":a,"role":r} for a,r in [("developer","developer"),("tester","runner"),("reviewer","reviewer")]}))')
    python -m codeiq
Retrieve each token privately using your secure environment injection method; never screenshot.
Set CODEIQ_API_TOKEN for CLI commands; default CODEIQ_URL=http://127.0.0.1:8000.
Use python -m unittest discover -s tests -v if pytest unavailable.
DB path CODEIQ_DB defaults state/codeiq.db. No .env auto-loading. Bearer tokens >=32 chars.
## Snapshot ingestion
Developer CLI reads committed HEAD blobs with git ls-tree/cat-file (no checkout, fetch,
hooks or symlink traversal). Optional GitPython commit lookup with .[git] and --gitpython.
    python -m codeiq.cli ingest /path/to/reviewed-repo --name example --classification public
    python -m codeiq.cli ingest /path/to/reviewed-repo --name example --classification public --github-repo OWNER/REPO --base-branch main
Only committed tracked files; uncommitted edits excluded. Allowlisted text extensions, skip
binary/large files, hidden paths, symlinks, submodules, sensitive-looking names. No automated
secret detection; manually inspect source before ingestion. 500 files, 100 KB each, 2 MB
total, 20k chunks, 3 MB HTTP body; large monorepos must use approved smaller snapshots/scopes.
GitHub metadata is operator-attested; publication verifies remote contents/current base.
JSON source upload API accepts explicit files only, no arbitrary host paths or clone URLs.
## Analysis and retrieval
Python AST symbols and imports; heuristic findings: mutable defaults, bare except,
dynamic execution, syntax error, potential import cycles. Relative/absolute import graph
heuristic, not full runtime/packaging resolution. Optional .[treesitter] records Python
parse error flags; not full language coverage. Non-Python approved text is indexed.
FTS5 lexical retrieval in overlapping 60-line chunks / stride 50, BM25, scoped snapshot,
file and line citations. Default ask returns extractive evidence (no LLM). Optional operator
CODEIQ_LLM_ENABLED=1, CODEIQ_LLM_URL full approved HTTPS chat/completions URL,
CODEIQ_LLM_KEY and CODEIQ_LLM_MODEL. Sends question and retrieved public/synthetic
snippets, parses JSON answer/citation_ids; validates IDs, not semantic truth. No tools.
Do not enable without egress/provider approval. Prompt injection may manipulate answer;
treat model output and source as untrusted data. Optional LLM not tested.
## Proposal workflow
Automatically repair only module-level simple two-argument append-and-return function
with empty-list mutable default; changes default to None and initializes a fresh list.
Generates two pytest tests (fresh defaults and explicit list). Never automatically
edits repository. Other findings are review-only. Developer manual proposal accepts up
to five explicit Python additions/replacements, syntax validation; no deletions.
Review unified diff, known findings and source evidence. Proposals immutable, new
proposal required after failure. Manifest binds snapshot digest, changes and proposal kind.
Developer, runner and reviewer must have distinct actor IDs. No merge endpoint.
## Sandboxed testing (separate approved runner)
Docker unavailable in build. Run only in an isolated disposable VM/runner, no shell or
Docker socket in API. Build a reviewed test image from Dockerfile.test; pin base/deps,
scan, push to your approved private registry and pull by immutable digest (no runtime
network). Additional approved project deps must be preinstalled in the digest-pinned
test image, never pip install from untrusted repo. Set CODEIQ_API_TOKEN to runner.
    python -m codeiq.cli test PROPOSAL_ID --image REGISTRY/IMAGE@sha256:FULL_DIGEST --execute
Runner verifies manifest, materializes clean baseline and candidate directories; new
tests under tests/ added to baseline too. Fixed pytest command, network none, read-only
mount/root, tmpfs, UID 65534, dropped caps, no-new-privileges, pids/CPU/memory/time/output
limits, no credentials, no Docker socket in test container. No host fallback.
Baseline expected exit 1 and candidate 0 for generated regression; manual baseline 0/1
and candidate 0. Timeout/output overflow fails (-1). Runner posts bounded logs/digests
and image identity. Runner is trusted attestation; malicious tests can fake exit success,
and baseline may fail unrelated tests. Independent reviewer inspects full evidence, CI
and actual test semantics. Never assume Docker alone is a security boundary; use separate
VM, rootless/hardened runtime, monitor cleanup, do not upload secrets in logs.
Docker validation not executed; in unit tests runner transport mocked.
## Review and publish
Reviewer token, select tested proposal, inspect diff, baseline failure (expected regression),
candidate passes, image and manifest, then approve/reject with reason. Distinct actor,
immutable decision. No automatic PR creation. Runner/test failure blocks approval.
For an approved GitHub-backed snapshot, reviewer runs separate explicit command:
    python -m codeiq.cli publish PROPOSAL_ID --target OWNER/REPO --confirm-draft-pr
Set GITHUB_TOKEN in reviewer CLI only (fine-grained repo-scoped Contents write and Pull
requests write, expiration, not server). CLI verifies manifest, approval, exact target,
current base SHA, remote tree and indexed blob hashes; fails if base moved or tree
truncated; creates tree/commit with approved changes, new codeiq/ID branch, draft PR.
No force, no merge, no writes to base. Partial failure can leave branch/object;
inspect GitHub and clean up manually. Do not blindly retry. Final CI, branch protections
and human merge required. Snapshot is bounded and may omit files/dependencies;
PR CI must exercise full repo. Real GitHub API not called in build.
## MCP and orchestration
    python -m pip install ".[mcp]"
    python -m codeiq.integrations.mcp_server
Use stdio client config command python, args ["-m","codeiq.integrations.mcp_server"],
secure CODEIQ_API_TOKEN reader and CODEIQ_URL. Tools list_snapshots, review_snapshot,
search_code; no write, test or PR tools. Treat results as untrusted source data.
Optional .[graph]: codeiq.integrations.graph.build(httpx_client) compiles read-only
retrieve -> review graph; invoke with snapshot_id and question; returns evidence and review.
Optional .[git], .[treesitter], .[graph] not installed/run in build; verify against
approved versions, dependency lock and separate compatibility tests. MCP tool listing
and live list_snapshots invocation passed via stdio.
## API routes
All /v1 routes bearer auth; /health /ready probes. GET /v1/me, /v1/schema.
POST /v1/repos developer; GET /v1/repos, /v1/repos/{id}; POST /search or /ask under repo.
POST /v1/repos/{id}/proposals or /manual-proposals developer. GET /v1/proposals and
/v1/proposals/{id}; GET /bundle runner/reviewer; POST /evidence runner; POST /decision reviewer.
GET /v1/audit reviewer. Tenant scoped; static local identities, no per-repo ACL.
## Container
    docker compose up --build -d
Loopback, non-root, read-only root, no docker socket, persistent SQLite volume. Stop/start
without down -v; test sandbox is separate. Docker and CI not actually run.
## Enterprise readiness
Threat model, private TLS, OIDC/short-lived service identities, per-repo ACL, secret/DLP
scanning, ingestion quotas, durable queue and managed PostgreSQL/vector index, secure
artifact/object store, separate isolated runners, attestation/signing, tamper-evident
audit, retention, backup, incident playbooks, branch policy and release authorization.
No arbitrary tool execution. No production certification or live deployment.
See docs/VERIFICATION.md and the two manuals.
