# panel-control / client-reference

Reference [Panel Control](https://github.com/panel-control/contract) client (device). Three roles: the executable, normative example of the client side of the wire contract (read `panel_control_client/agent.py`, `config.py`, `device_id.py`), a simulated device for testing servers (CLI and in-process `SimClient`), and a test helper for other repos (e.g. ha-control). `client-kindle/ey21` is the device-specific example (POSIX sh on a Kindle) of the same behaviour.

## Setup

```
uv venv .venv && uv pip install -e '.[dev]' -e ../server-reference
.venv/bin/python -m pytest -q
```

The tests run the client against server-reference in-process; it is a local-path dev dependency (not on PyPI), hence `-e ../server-reference`. Request bodies and responses are validated against `contract/schema`.

## Run against server-reference

```
# in server-reference
python -m panel_control_server run &
python -m panel_control_server pair          # prints entry=, url=, token=
# in client-reference: write them to a config file (format: contract/config-file.md)
printf 'url=http://127.0.0.1:8123\ntoken=<token>\n' > config
.venv/bin/python -m panel_control_client run --config config [--state-dir DIR] [--caps brightness,battery_level] [-v]
.venv/bin/python -m panel_control_client hello --config config     # one hello, prints the hello-response
# then, in server-reference: python -m panel_control_server send e1 brightness 40
```

`--state-dir` (default `~/.local/state/panel-control-client`) holds `device.id`, the generated client-owned device id; delete it to look like a new device (the host then answers `409 device_mismatch` until the passphrase is regenerated, `unbind`). `--caps` is a subset of the catalog (default all). Logs go to stderr via `logging`; the token is never logged.

## In-process API

```python
from panel_control_client import SimClient

c = SimClient(base_url, token, state_dir, capabilities=["brightness", "battery_level"],
              device={"model": "Test"}, values={"battery_level": 55}, send_serial=False)
r = await c.hello()                   # each step does one request, returns Response(status, data, raw), never sleeps
await c.send_state()                  # collects values (or send_state(values={...}) / send_state(body=...))
r = await c.poll_commands(wait=1)     # applies commands to c.sim, queues acks (c.acks) for the next state
await c.config()
await c.start(); await c.until(lambda: c.sim.values["brightness"] == 40); await c.stop()   # background loop
```

State to inspect: `c.commands` (received), `c.sim.applied` ([(capability, value)]), `c.sim.values`, `c.sim.fail` (capability -> error, makes a command ack `ok:false`), `c.enabled`, `c.config_rev`, `c.need_hello`, `c.wait` (backoff after a failed step), `c.exchanges` (method, endpoint, request body, Response). Set `c.device_id = None` to omit `X-Panel-Device`; `c.cfg.token = ...` to change the token. Backoff timings are constructor kwargs (`backoff_base`, `auth_wait`, `lockout_wait`).

## Contract

Vendored in `contract/` at `contract.version`; `sh sync-contract.sh` (`--check` to verify, `CONTRACT_SRC=/path/to/clone` for a local contract clone). It also copies `catalog.json` into the package.
