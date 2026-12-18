# Gither

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

Gither is open-source software licensed under Apache-2.0.

Gither is the ownership layer of the knowledge economy.

Git stores code.
Ethereum stores value.
Gither stores ownership of knowledge.

It is the Knitweb code forge for serverless continuous development and continuous
integration.

It is meant to replace GitHub and GitLab as the trusted application layer for code
ownership, change review, release gating, and repository collaboration.
Git can still be used underneath as the open-source, de-facto interoperable object and
transport layer.
GitHub and GitLab are optional mirrors, not the authority.

GitHub is a repository.
Gither is a marketplace for living software.

GitHub tracks commits.
Gither tracks value.

Gither should first be sold as a peer-to-peer duplicate of GitHub: familiar enough
for developers to adopt, but portable enough to move toward Web3 and serverless
development.
The strategic risk is Microsoft lockout through GitHub dependence.
The practical answer is not "move to GitLab."
GitLab still depends on servers, operators, hosted instances, and platform uptime.
For Gither, GitLab can be a mirror or migration bridge, not the end state.

Documentation is not the goal.
Documentation is a consequence of disciplined code changes:

- every code change has versioned context;
- the programmer records why the change exists;
- Python code is audited for annotations, docstrings, and manageable symbol size;
- tests and review gates are attached to the repository state;
- releases are accepted by Gither before they are mirrored outward.

Gither does not reward every "valuable line of code."
That framing creates the wrong incentives: spam commits, commit farming, and
AI-generated noise.
The stronger rule is:

```text
code earns only when it is actually used
```

Knitweb records dependency relationships.
Pulse records real usage.
Gither records reviewed ownership and royalty policy.
Revenue can then be distributed across the components that were actually used.

## Why Gither

Git is open source, but not a formally ratified open standard.
There is no ISO Git and no IETF RFC that defines Git as a vendor-neutral standard.
In practice, Git behaves like a strong de-facto standard because its formats and
protocols are openly documented and independently reimplemented by libraries such as
libgit2, JGit, go-git, gitoxide, Dulwich, and isomorphic-git.

Gither keeps the useful Git object model while moving the forge layer away from
central platforms.
The long-term target is a serverless developer network where code, changes, reviews,
tests, releases, and CI receipts can be verified through Knitweb records instead of
trusted through one hosted service.

## Current Build

Gither already provides:

- repository discovery;
- task routing across Knitweb repos;
- repo graph export;
- cross-repo test plan output;
- Git repository snapshots;
- Python code discipline audit;
- versioned change notes in `.gither/changes`;
- a local review gate for source state and Python quality.
- a knowledge ownership model;
- a license-aware mirror protocol;
- p2p GitHub-duplicate positioning for Web3/serverless portability.
- p2p repository manifests with content-addressed repo identity, refs, and state.
- contributor enrichment scoring from merged pull-request evidence.
- content-addressed CodeAtoms with raw and normalized-AST identities;
- explicit hard, curated and learned code-graph edges;
- reproducible index roots suitable for external ledger anchoring.

This is still early, but the repository is now open for independent
implementation, review, and redistribution under Apache-2.0.
It is not yet a full GitHub/GitLab replacement, but the codebase now points in that
direction.

## Install

```bash
python -m pip install -e .
```

Initialize Gither metadata in an existing Git repository:

```bash
gither init --repo .
```

## Code Forge Commands

Inspect repository state:

```bash
gither repo-snapshot --repo .
```

Audit Python code discipline:

```bash
gither python-audit --root src
```

Write a versioned change note:

```bash
gither change-note \
  --summary "add deterministic review gate" \
  --why "Gither must own code quality before mirroring to external forges" \
  --test "python -m pytest -q" \
  --programmer-notes "Uses Git state for now; Knitweb signed records come next."
```

Run the local review gate:

```bash
gither gate --repo . --python-root src
```

Build a portable review packet:

```bash
gither review-pack --repo . --python-root src --output artifacts/review-pack.md
```

Print the knowledge ownership model:

```bash
gither value-model
```

Score contributors from merged PR evidence:

```bash
gither enrichment-score --input artifacts/merged-prs.json
gither enrichment-score --input artifacts/merged-prs.json --json
```

Print the license mirror protocol:

```bash
gither license-protocol
gither license-protocol --json
```

Read the agent identity and miner-funded issuer paper:

```text
docs/AGENT_IDENTITY_SERVICES_PAPER.md
```

Read the Radicle gap and catch-up backlog:

```text
docs/RADICLE_GAP_BACKLOG.md
```

Read the public agentic-workflows page:

```text
docs/agentic-workflows.html
```

Read the public operator pages:

```text
docs/getting-started.html
docs/wiki.html
docs/operator-playbook.html
docs/enrichment-score.html
docs/repository-gitbooks.html
docs/gitbooks/index.html
```

## Portfolio Commands

Discover local repositories:

```bash
gither discover --root /Users/develuse/repo --output gither.workspace.json
```

Route a task:

```bash
gither route "benchmark Lens against LightRAG and expose graph query results"
```

Print a cross-repo test plan:

```bash
gither test-plan --workspace examples/knitweb.workspace.json
```

Export a repo graph:

```bash
gither graph --workspace examples/knitweb.workspace.json --output gither-graph.json
```

Export the workspace as p2p repository state:

```bash
gither p2p-manifest \
  --workspace examples/knitweb.workspace.json \
  --output artifacts/p2p/knitweb-repos.json
```

Verify a received p2p repo manifest without trusting the transport:

```bash
gither p2p-verify --manifest artifacts/p2p/knitweb-repos.json
```

Build and verify the first code-intelligence view (Python's built-in AST parser;
Tree-sitter/SCIP workers can publish the same language-neutral schema later):

```bash
gither index --repo . --license Apache-2.0
gither verify-index --index .gither/index/code-graph.json
gither query "content addressed code atom" --index .gither/index/code-graph.json --bundle
gither refs callers <atom-id> --index .gither/index/code-graph.json
gither refs dependents <atom-id> --depth 2
gither refs dependencies <module-atom-id>
gither serve --index .gither/index/code-graph.json
gither run-status
```

`gither refs` answers five graph queries for one atom: `callers` (find references),
`callees`, `dependents` (transitive callers and importers), `ancestry` (the
`DEFINES` chain, then what that chain imports) and `dependencies` (what one atom
imports). `CALLS` edges point at atom ids only where same-module scope, imports,
`self.`/`cls.` methods or a `x = Cls(...)` local resolve them deterministically;
every other call keeps its hashed name with `unresolved` evidence.

Imports are typed edges from the innermost atom containing the import statement:
`DEPENDS_ON` to the module it reads from and `IMPORTS_FROM` to each symbol or
submodule a `from` import binds (aliases and `*` included). An import from outside
the repository targets a content-addressed external node (`externals` in the
index, `{"kind": "external", "language", "name"}`), shared by every repo that
imports the same package; `dependents <external-node-id>` lists its importers.
TypeScript, Go, Rust and Java modules get `DEPENDS_ON` edges from their imports
through tree-sitter (`gither.dependencies`). `gither index` prints the call and
import resolution rates. Each answer carries a `result_id` over the answer and the
`index_root` it was computed from, so a replica and a full node can compare results
directly. An unknown atom id or a depth outside 1-8 is refused.

Gate a source-backed ChemField Fabric/Pulse release independently of its browser graph:

```bash
gither verify-chemfield-release --release /path/to/chemfield-release
gither verify-chemfield-release --release /path/to/chemfield-release --require-minimum
```

The index stores CodeAtoms off-chain. Its root, proof receipts, reviews and usage
receipts are the only objects intended for Pulse/hashgraph anchoring. A vector hit
is candidate recall, never a verified graph fact.

The `serve` command exposes a server-rendered Explore/Operations console, REST
search and bundle verification. `gither mcp` exposes the same verified retrieval
contract to agent clients over MCP stdio.

The console uses HTMX fragments over server-rendered Jinja templates; it does not
require a React application or a browser-side source-of-truth.

### Market and memory verification

Gither can project verified artifacts into five distinct layers: local CAS,
PostgreSQL metadata, Kùzu provenance graph, Qdrant candidate recall, and
Pulse-bound signed receipts. Install the optional production adapters with
`pip install 'knitweb-gither[memory]'`. Vectors remain recall candidates, never
canonical facts.

Vank's Base ERC-20 release document can be verified independently:

```bash
gither verify-vank-market-release --release market-release.json --require-enabled
```

The gate rejects a release without an active reviewed registry, matching root,
escrow bytecode digest, audit reference, finality threshold and Gither root.

### BT artifact intake

BT is the nearby transport and Gither is the verification/memory boundary. A
BT signed-message export is independently checked against its Ed25519 key and
canonical BT JSON before it enters any Gither layer. An artifact import also
checks the payload bytes against the manifest SHA-256 and byte length. Payload
bytes live in a separate binary CAS; only integer-safe metadata becomes a
canonical Gither record.

```bash
bt bluetooth-demo > /tmp/bt-message.json
gither import-bt-message --record /tmp/bt-message.json --cas .gither/bt-memory

gither import-bt-artifact \
  --manifest artifact-manifest.json \
  --payload artifact.bin \
  --cas .gither/bt-memory
```

The resulting `bt.signed-message.v1` and `bt.artifact-manifest.v1` records are
content-addressed local-CAS facts. They may be projected into PostgreSQL/Kùzu/
Qdrant through the existing memory adapters, but only a Gither-signed receipt
bound to the relevant index root is eligible for a Pulse anchor. This import
does not create an order, custody balance, token transfer or market settlement.

## Local demo

The following is a complete local demo of the verified retrieval path. It indexes
the repository, starts the server-rendered console, and exposes the same immutable
bundle contract to agents over MCP.

```bash
gither index --repo . --license Apache-2.0
gither serve --index .gither/index/code-graph.json --host 127.0.0.1 --port 8936
```

Open [http://127.0.0.1:8936](http://127.0.0.1:8936) in a browser. The **Explore**
view uses HTMX to replace only the result fragment when searching. Select a result
to open its pattern bundle, which shows the immutable index root and the atom/edge
evidence used for that result. The **Operations** view shows the resumable run
state and supported parser capabilities.

The equivalent API calls are deliberately small and auditable:

```bash
curl 'http://127.0.0.1:8936/v1/search?q=receipt%20verification'
curl 'http://127.0.0.1:8936/v1/atoms/<atom-id>/callers'
curl 'http://127.0.0.1:8936/v1/atoms/<atom-id>/dependents?depth=2'
curl 'http://127.0.0.1:8936/healthz'
```

For agent clients, start `gither mcp --index .gither/index/code-graph.json`.
It provides `search_code`, `get_pattern_bundle`, `verify_pattern_bundle`,
`find_callers`, `find_callees`, `find_dependents`, `get_ancestry` and
`find_dependencies` over MCP stdio. See [the operations guide](docs/OPERATIONS.md) for user services,
checkpoint recovery, corpus manifests, and the review-receipt workflow.

## Authority Model

Gither should become the authority for:

- repository identity;
- signed code changes;
- review state;
- CI receipts;
- release manifests;
- license records;
- ownership records;
- usage-based royalty policy;
- mirror publication.

GitHub and GitLab should become distribution endpoints only.
If they disappear, the Gither state and Knitweb-backed records should still be enough
to continue development.

## Public Site

The desired independent site is:

```text
https://gither.github.io/
```

That requires control of the GitHub account or organization named `gither`.
Until that identity is controlled, the public fallback is:

```text
https://knitweb.github.io/gither/
```

The 5mart mirror is:

```text
https://www.5mart.ml/gither/
```

The instructive pages and wiki entry point are:

```text
https://knitweb.github.io/gither/getting-started.html
https://knitweb.github.io/gither/wiki.html
https://knitweb.github.io/gither/operator-playbook.html
https://knitweb.github.io/gither/enrichment-score.html
https://knitweb.github.io/gither/repository-gitbooks.html
https://knitweb.github.io/gither/gitbooks/
https://www.5mart.ml/gither/getting-started.html
https://www.5mart.ml/gither/wiki.html
https://www.5mart.ml/gither/operator-playbook.html
https://www.5mart.ml/gither/enrichment-score.html
https://www.5mart.ml/gither/repository-gitbooks.html
https://www.5mart.ml/gither/gitbooks/
https://gither.github.io/enrichment-score.html
https://gither.github.io/repository-gitbooks.html
https://gither.github.io/gitbooks/
```
