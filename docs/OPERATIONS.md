# Gither operations pilot

The first deploy is intentionally local-first. Install the package, create a
dedicated `gither` Unix account, place an index under `/var/lib/gither/index`,
and configure `/etc/gither/gither.env`:

```text
GITHER_INDEX_PATH=/var/lib/gither/index/code-graph.json
GITHER_INDEX_DIR=/var/lib/gither/index
GITHER_REPOSITORY_PATH=/var/lib/gither/repos/target
```

Install `deploy/gither-web.service`, `deploy/gither-indexer.service` and the
timer into `/etc/systemd/system`, then run `systemctl daemon-reload` and enable
the web service and indexer timer. The web console binds to loopback by default;
put an authenticated TLS reverse proxy in front of it for remote operators.

`gither verify-index --index "$GITHER_INDEX_PATH"` is the precondition for any
receipt, federation or anchor publisher. The current web console exposes
read-only verified exploration and operations; signing stays in a local client
until the Pulse-key signer service is deployed.

## Resumable runs and corpus

Long-running index work checkpoints to `$XDG_STATE_HOME/gither/run-state.json`,
outside the repository. `gither run-status` prints the latest completed phase;
rerunning an index replaces only that checkpoint after a valid index has been
written. The pilot corpus manifest lives at `corpus/pilot-50.json`. Every source
must be pinned to a revision and have its source terms recorded before ingestion;
the initial manifest intentionally contains only the reviewed seed entries, not
invented commit hashes.

For an agent-local stdio interface, run:

```bash
gither mcp --index "$GITHER_INDEX_PATH"
```

It exposes `search_code`, `get_pattern_bundle` and `verify_pattern_bundle`, plus
the graph queries `find_callers`, `find_callees`, `find_dependents`,
`get_ancestry` and `find_dependencies`. All of them read the same validated index used by the REST and
web console; a graph query for an unknown atom id or an out-of-window depth
returns a `refused` answer instead of a result.

`gither.economy.settle_testnet_usage` is intentionally ledger-neutral: it turns
valid, undisputed signed usage receipts into a deterministic integer-credit
statement. A Pulse feed publisher may anchor that statement after its index root

## Five-layer market memory

Gither's portable default is the local CAS. Production nodes can additionally
enable PostgreSQL for metadata and policy filters, Kùzu for provenance graph
traversals, and Qdrant for semantic candidate recall through the `memory` extra.
Qdrant vectors are never canonical facts. Pulse anchoring accepts only valid
signed receipts that bind the exact Gither index root.

Vank Base market releases are checked without importing Vank:

```bash
gither verify-vank-market-release --release market-release.json --require-enabled
```

The gate checks registry root, active listings, escrow bytecode hash, audit
reference, finality threshold and Gither root. It does not deploy contracts or
turn on a market by itself.
has been verified; it never handles custody or redeemable value.
