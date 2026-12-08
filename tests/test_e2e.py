"""The client against server-reference running in-process; request bodies and responses are schema-checked at teardown."""
import json
import logging

import pytest

from panel_control_client import SimClient

FAST = dict(backoff_base=0.05, auth_wait=0.05, lockout_wait=0.05)


async def test_hello_binds_and_state(make_client, admin):
    c = await make_client(capabilities=["brightness", "battery_level", "refresh_screen"])
    r = await c.hello()
    assert r.status == 200 and not c.need_hello
    assert sorted(c.enabled) == ["battery_level", "brightness"]  # write-only buttons are never read
    assert (await c.send_state()).status == 200
    [dev] = await admin("GET", "devices")
    assert dev["device_id"] == c.device_id and dev["capabilities"] == ["battery_level", "brightness", "refresh_screen"]
    assert (await admin("GET", "state"))[c.entry] == {"brightness": 50, "battery_level": 80}
    assert (await c.send_state()).status == 200
    assert c.exchanges[-1][2]["values"] == {}  # nothing changed, battery_level not due yet


async def test_command_delivery_and_ack(make_client, admin):
    c = await make_client(capabilities=["brightness", "keep_awake", "refresh_screen", "battery_level"])
    await c.hello()
    await c.send_state()
    for cmd, arg in [("brightness", 30), ("keep_awake", True), ("refresh_screen", None)]:
        await admin("POST", "send", {"entry": c.entry, "command": cmd, "args": arg})
    r = await c.poll_commands(wait=1)
    assert [x["capability"] for x in r.data["commands"]] == ["brightness", "keep_awake", "refresh_screen"]
    assert c.sim.applied == [("brightness", 30), ("keep_awake", True), ("refresh_screen", None)]
    assert c.sim.values["brightness"] == 30
    assert [a["ok"] for a in c.acks] == [True] * 3
    await c.send_state()  # acks + forced brightness/keep_awake re-report
    sent = c.exchanges[-1][2]
    assert [a["id"] for a in sent["acks"]] == [x["id"] for x in c.commands] and c.acks == []
    assert sent["values"]["brightness"] == 30
    assert (await c.poll_commands(wait=0)).data["commands"] == []


async def test_failed_command_acks_ok_false(make_client, admin):
    c = await make_client(capabilities=["brightness"])
    c.sim.fail["brightness"] = "write failed"
    await c.hello()
    await admin("POST", "send", {"entry": c.entry, "command": "brightness", "args": 10})
    await c.poll_commands()
    assert c.acks[0]["ok"] is False and c.acks[0]["error"] == "write failed"
    assert c.sim.applied == []


async def test_background_loop(make_client, admin):
    c = await make_client(capabilities=["brightness", "battery_level"])
    await c.start()
    await c.until(lambda: not c.need_hello and c._last_state)
    await admin("POST", "send", {"entry": c.entry, "command": "brightness", "args": 70})
    await c.until(lambda: c.sim.values["brightness"] == 70)
    await c.until(lambda: not c.acks)  # acked in a state post
    await c.until(lambda: any(e[1] == "state" and e[2]["acks"] for e in c.exchanges))
    await c.stop()
    assert (await admin("GET", "state"))[c.entry]["brightness"] == 70


async def test_hello_required_after_server_restart(make_client, server):
    c = await make_client(capabilities=["brightness"], **FAST)
    await c.hello()
    server.app["panel"].entries[c.entry].runtime.needs_hello = True  # as after a host restart
    r = await c.send_state()
    assert r.status == 409 and r.data["error"] == "hello_required" and c.need_hello
    assert (await c.hello()).status == 200


async def test_401_reloads_config(make_client, admin, server, tmp_path):
    c = await make_client(**FAST)
    cfg = tmp_path / "config"
    cfg.write_text(f"url={server.base}\ntoken=wrong-token\n")
    c.config_path = cfg
    c.cfg.token = "wrong-token"
    await c.start()
    await c.until(lambda: any(e[3].status == 401 for e in c.exchanges))
    new = await admin("POST", "unbind", {"entry": c.entry})  # "user edits the config": the right token
    cfg.write_text(f"url={server.base}\ntoken={new['token']}\n")
    await c.until(lambda: not c.need_hello)
    assert c.cfg.token == new["token"]


async def test_device_mismatch_with_second_client(make_client, tmp_path):
    a = await make_client(state_dir=tmp_path / "a")
    assert (await a.hello()).status == 200
    b = SimClient(a.cfg.url, a.cfg.token, tmp_path / "b", **FAST)
    try:
        r = await b.hello()
        assert r.status == 409 and r.data["error"] == "device_mismatch" and b.need_hello and b.wait > 0
    finally:
        await b.stop()
    assert (await a.send_state()).status == 200  # the bound device is unaffected


async def test_unauthorized_and_bad_device_id(make_client):
    c = await make_client(**FAST)
    c.cfg.token = "nope-nope-nope-nope"
    r = await c.hello()
    assert r.status == 401 and c.reload_pending and c.wait == c.auth_wait
    c.cfg.token, c.device_id = "x", None
    assert (await c.hello()).status in (400, 401)


async def test_unreachable_backoff_doubles(tmp_path):
    c = SimClient("http://127.0.0.1:1", "t", tmp_path, backoff_base=1)
    try:
        waits = []
        for _ in range(9):
            assert (await c.hello()).status == 0
            waits.append(c.wait)
        assert waits == [1, 2, 4, 8, 16, 32, 64, 120, 120]
    finally:
        await c.stop()


async def test_token_never_logged(make_client, caplog):
    caplog.set_level(logging.DEBUG)
    c = await make_client(**FAST)
    await c.hello()
    c.cfg.token = "wrong"
    await c.hello()
    assert c.exchanges and not any(t in caplog.text for t in ["wrong", c.cfg.token, "Bearer"])


async def test_hello_fixture_override(make_client):
    from conftest import CONTRACT
    c = await make_client()
    body = json.loads((CONTRACT / "fixtures/valid/hello-ey21.json").read_text())
    r = await c.hello(body)
    assert r.status == 200 and "brightness" in c.declared
    n = len(c.exchanges)
    bad = await c.send_state(body={"time": "x", "values": {}, "acks": []})
    assert bad.status == 400 and bad.data["error"] == "invalid_payload"
    assert (await c.hello({"contract": 1, "agent_version": "x", "device": {}, "capabilities": []})).data["error"] == "unsupported_contract"
    del c.exchanges[n:]  # deliberately invalid requests: not part of the schema check


async def test_config_rev_change_fetches_config(make_client, server):
    c = await make_client(capabilities=["brightness", "battery_level"])
    await c.hello()
    rt = server.app["panel"].entries[c.entry].runtime
    rev = c.config_rev
    rt.set_enabled({"brightness"})  # host side: the enabled set changed, so config_rev changes
    await c.send_state()
    assert c.config_rev != rev and c.enabled == ["brightness"]
    assert c.exchanges[-1][1] == "config"


@pytest.mark.parametrize("cfgtext", ["", "url=ftp://x\ntoken=t\n", "url=http://h\n"])
def test_cli_bad_config(tmp_path, cfgtext):
    import subprocess, sys
    f = tmp_path / "c"
    f.write_text(cfgtext)
    r = subprocess.run([sys.executable, "-m", "panel_control_client", "run", "--config", str(f), "--state-dir", str(tmp_path)],
                       capture_output=True, text=True)
    assert r.returncode != 0 and r.stderr.startswith("error:")
