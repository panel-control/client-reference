# CLAUDE.md

Reference implementation of a Panel Control client (device): the normative executable example of the client side of the wire contract, a simulator for testing servers, and an in-process test helper (`SimClient`) for other repos. Part of the panel-control multi-repo ecosystem. `client-kindle/ey21` is the device-specific (POSIX sh) implementation of the same protocol behaviour; keep both in step (backoff, 409/401/429 handling, config reload on 401, device-id rules). Depends only on the contract, vendored in `contract/` at `contract.version`, never edited here (`sh sync-contract.sh`, verify with `--check`, `CONTRACT_SRC` overrides the source). KISS/YAGNI.

Rules:
- `agent.py` must read as the reference: one step method per request, `run()` chains them, only `run()` sleeps. `config.py` follows `contract/config-file.md` rule by rule and must pass `contract/config-fixtures`.
- `catalog.json` in the package is copied from the contract by `sync-contract.sh`, never edited.
- Protocol behaviour changes start in the contract.
- Logging: `logging.getLogger(__name__)`; never log the token or serial numbers.
- Tests run against server-reference in-process (`uv pip install -e ../server-reference`, local path) and validate bodies against `contract/schema`. `tests/conftest.py` patches server-reference's stale `device.name` requirement until it is fixed there.

See README.md for commands.
