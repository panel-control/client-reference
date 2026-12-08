import json
from pathlib import Path

import jsonschema
import pytest
from panel_control_server.server import create_app

from panel_control_client import SimClient

CONTRACT = Path(__file__).resolve().parents[1] / "contract"


def schema(name):
    return json.loads((CONTRACT / "schema" / f"{name}.schema.json").read_text())


RESPONSE_SCHEMA = {"hello": "hello-response", "state": "state-response", "commands": "commands-response", "config": "config"}


def assert_exchanges_valid(client):
    """Every request body the client sent and every response it got conforms to the contract schemas."""
    for _, endpoint, body, resp in client.exchanges:
        if endpoint in ("hello", "state"):
            jsonschema.validate(body, schema(endpoint))
        if resp.status == 200:
            jsonschema.validate(resp.data, schema(RESPONSE_SCHEMA[endpoint]))
        elif resp.status:
            jsonschema.validate(resp.data, schema("error"))


@pytest.fixture(autouse=True)
def _server_reference_name_optional(monkeypatch):
    """server-reference v0.1.0 still requires device.name in hello (contract 2.1.0: optional, clients omit it).
    Patched here until the server is fixed; a no-op once it is."""
    from panel_control_server.core import validation
    if "name" in validation._DEVICE_REQ:
        monkeypatch.setattr(validation, "_DEVICE_REQ", ("manufacturer", "model", "sw_version"))
        monkeypatch.setattr(validation, "_DEVICE_OPT", validation._DEVICE_OPT + ("name",))


@pytest.fixture
async def server(aiohttp_server, tmp_path):
    srv = await aiohttp_server(create_app(tmp_path / "server-state.json"))
    srv.base = str(srv.make_url("")).rstrip("/")
    return srv


@pytest.fixture
async def pair(server, aiohttp_client):
    """pair() -> (entry, token): a fresh unbound entry on the server, via the /_sim/ admin API."""
    async def do():
        import aiohttp
        async with aiohttp.ClientSession() as s:
            d = await (await s.post(f"{server.base}/_sim/pair")).json()
        return d["entry"], d["token"]
    return do


@pytest.fixture
async def make_client(server, pair, tmp_path):
    """make_client(...) -> started-less SimClient on a paired entry; schemas are checked and the client stopped at teardown."""
    made = []

    async def make(state_dir=None, token=None, **kw):
        entry, tok = await pair()
        c = SimClient(server.base, token or tok, state_dir or tmp_path / f"state{len(made)}", **kw)
        c.entry = entry
        made.append(c)
        return c
    yield make
    for c in made:
        await c.stop()
        assert_exchanges_valid(c)


@pytest.fixture
def admin(server):
    """admin(method, path, json) -> parsed JSON from the server's /_sim/ API."""
    async def do(method, path, body=None):
        import aiohttp
        async with aiohttp.ClientSession() as s:
            async with s.request(method, f"{server.base}/_sim/{path}", json=body) as r:
                return await r.json()
    return do
