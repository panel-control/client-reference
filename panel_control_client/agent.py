"""The agent: hello -> periodic state -> long-poll commands -> config fetch, with the contract's error handling.

Read this file as the normative reference for client authors (contract/README.md); client-kindle/ey21 is the
device-specific shell implementation of the same behaviour. The step methods (hello, send_state, poll_commands,
config) each do exactly one request and update the agent's state; run() is the loop that chains them and sleeps.
"""
import asyncio
import contextlib
import json
import logging
import time
from pathlib import Path
from typing import Any, NamedTuple

import aiohttp

from . import __version__
from .config import Config, ConfigError, load_config
from .device_id import load_device_id
from .sim import CATALOG, SimDevice, readable

log = logging.getLogger(__name__)
BACKOFF_MAX = 120


class Response(NamedTuple):
    status: int  # 0 = no HTTP response (network error, timeout)
    data: Any  # parsed JSON body, None when absent or not JSON
    raw: str


class Agent:
    def __init__(self, config: Config, state_dir: str | Path, sim: SimDevice, *, config_path: str | Path | None = None,
                 backoff_base: float = 5, auth_wait: float = 60, lockout_wait: float = 300):
        self.cfg, self.sim, self.config_path = config, sim, config_path
        self.device_id: str | None = load_device_id(state_dir)  # set to None to omit X-Panel-Device (bad_device_id tests)
        self.backoff_base, self.auth_wait, self.lockout_wait = backoff_base, auth_wait, lockout_wait
        # protocol state
        self.need_hello = True  # initially and after 409 (hello_required / device_mismatch)
        self.declared: set[str] = set()
        self.config_rev: int | None = None
        self.enabled: list[str] = []  # enabled by the host AND declared AND readable: the only ones read and reported
        self.intervals: dict[str, int] = {}  # config.interval_s: absent ids are polled every loop, sent on change
        self.heartbeat, self.poll_wait = 60, 25
        self.acks: list[dict] = []  # applied commands, sent with the next state
        self.commands: list[dict] = []  # every command received, in order
        self.exchanges: list[tuple[str, str, Any, Response]] = []  # (method, endpoint, request body, response)
        self.wait = 0.0  # what run() must sleep after the last failed step
        self.reload_pending = False
        self._backoff, self._b409 = backoff_base, 1.0
        self._last: dict[str, str] = {}  # last sent value per capability (json), for change detection
        self._due: dict[str, float] = {}
        self._force: set[str] = set()  # capabilities to re-report right after a command touched them
        self._last_state = 0.0
        self._session: aiohttp.ClientSession | None = None
        self._task: asyncio.Task | None = None

    # ---- transport
    async def call(self, method: str, endpoint: str, body=None, query=None, timeout: float = 10) -> Response:
        headers = {"Authorization": f"Bearer {self.cfg.token}"}  # never logged
        if self.device_id is not None:
            headers["X-Panel-Device"] = self.device_id
        self._session = self._session or aiohttp.ClientSession()
        try:
            async with self._session.request(method, f"{self.cfg.url}/api/panel_control/{endpoint}", headers=headers,
                                             params=query, json=body, timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                raw = await r.text()
                try:
                    data = json.loads(raw)
                except ValueError:
                    data = None
                resp = Response(r.status, data, raw)
        except (aiohttp.ClientError, TimeoutError) as e:
            log.warning("%s: %s", endpoint, type(e).__name__)
            resp = Response(0, None, "")
        self.exchanges.append((method, endpoint, body, resp))
        return resp

    def _check(self, resp: Response) -> bool:
        """True on 200. Otherwise record what to wait (self.wait) and what to do next; the caller never sleeps in a step."""
        s = resp.status
        if s == 200:
            self._backoff = self.backoff_base
            self.wait = 0
            return True
        code = resp.data.get("error") if isinstance(resp.data, dict) else None
        if s == 409:  # hello_required or device_mismatch: hello again, slow doubling (1 s .. 120 s)
            log.warning("409 %s, re-hello", code)
            self.need_hello, self.wait = True, self._b409
            self._b409 = min(self._b409 * 2, BACKOFF_MAX)
        elif s == 401:  # token wrong or regenerated: wait, then reload the config (run() does that)
            log.warning("unauthorized (check token)")
            self.wait, self.reload_pending = self.auth_wait, True
        elif s == 429:
            log.warning("locked out, wait %ss", self.lockout_wait)
            self.wait = self.lockout_wait
        else:
            self._soft(f"http {s}" if s else "host unreachable")
        return False

    def _soft(self, reason: str) -> None:
        """Backoff base, doubling to 120 s; any 200 resets it."""
        log.warning("%s, retry in %ss", reason, self._backoff)
        self.wait = self._backoff
        self._backoff = min(self._backoff * 2, BACKOFF_MAX)

    def reload_config(self) -> None:
        """After a 401: pick up a token edited while running; an invalid file keeps the old config."""
        if self.config_path:
            try:
                self.cfg = load_config(self.config_path)
            except ConfigError as e:
                log.warning("config reload failed: %s", e)

    # ---- steps: one request each
    def hello_body(self) -> dict:
        ident = dict(self.sim.identity)
        if not self.cfg.send_serial:
            ident.pop("serial_number", None)
        return {"contract": 2, "agent_version": __version__, "device": ident, "capabilities": self.sim.capabilities}

    async def hello(self, body: dict | None = None) -> Response:
        """body overrides the generated hello (e.g. a contract fixture); its capabilities become the declared set."""
        body = body if body is not None else self.hello_body()
        resp = await self.call("POST", "hello", body)
        if self._check(resp):
            try:
                self.heartbeat, self.poll_wait = int(resp.data["heartbeat_s"]), int(resp.data["poll_wait_s"])
                self.declared = {c["id"] for c in body["capabilities"]}
                self._apply_config(resp.data["config"])
            except (KeyError, TypeError, ValueError):
                self._soft("bad hello response")
                return resp
            self.need_hello, self._last_state = False, 0.0
            log.info("hello ok (%d capabilities, %d enabled)", len(self.declared), len(self.enabled))
        return resp

    def _apply_config(self, cfg: dict) -> None:
        self.config_rev = cfg["config_rev"]
        self.enabled = [i for i in cfg["enabled"] if i in self.declared and i in CATALOG and readable(i)]
        self.intervals = {k: int(v) for k, v in cfg["interval_s"].items()}
        self._last.clear()
        self._due.clear()

    async def config(self) -> Response:
        resp = await self.call("GET", "config")
        if self._check(resp):
            try:
                self._apply_config(resp.data)
            except (KeyError, TypeError, ValueError):
                self._soft("bad config response")
            else:
                log.info("config rev %s applied (%d enabled)", self.config_rev, len(self.enabled))
        return resp

    async def _check_rev(self, rev) -> None:
        """Every state/commands response carries config_rev; fetch config when it differs from ours."""
        if rev != self.config_rev:
            await self.config()

    def collect(self) -> dict:
        """Values to report now: interval capabilities when due, the others when changed, forced ones always."""
        now, vals = time.time(), {}
        for cap in self.enabled:
            iv, forced = self.intervals.get(cap), cap in self._force
            if iv is not None:
                if not forced and now < self._due.get(cap, 0):
                    continue
                self._due[cap] = now + iv
            v = self.sim.get(cap)
            if iv is None and not forced and self._last.get(cap) == json.dumps(v):
                continue
            self._last[cap] = json.dumps(v)
            vals[cap] = v  # None = reading failed/unknown
        self._force.clear()
        return vals

    async def send_state(self, values: dict | None = None, body: dict | None = None) -> Response:
        """values=None collects them; body overrides the whole request (e.g. invalid payloads in tests).
        The pending acks ride along and are dropped once the host answered 200."""
        body = body if body is not None else {"time": int(time.time()),
                                              "values": self.collect() if values is None else values,
                                              "acks": list(self.acks)}
        resp = await self.call("POST", "state", body)
        if self._check(resp):
            if not isinstance(resp.data, dict) or "config_rev" not in resp.data:
                self._last.clear()
                self._soft("bad state response")
                return resp
            self.acks = [a for a in self.acks if a not in body.get("acks", [])]
            self._last_state = time.time()
            await self._check_rev(resp.data["config_rev"])
        else:
            self._last.clear()  # values may not have arrived: resend everything
        return resp

    async def poll_commands(self, wait: float = 0) -> Response:
        """Long poll (the host clamps wait to 0-55 s); an empty list means timeout. Commands are applied at once."""
        resp = await self.call("GET", "commands", query={"wait": str(int(wait))}, timeout=wait + 10)
        if self._check(resp):
            d = resp.data
            if not isinstance(d, dict) or "config_rev" not in d or not isinstance(d.get("commands"), list):
                self._soft("bad commands response")
                return resp
            self._b409 = 1
            for cmd in d["commands"]:
                self.commands.append(cmd)
                self._apply(cmd)
            await self._check_rev(d["config_rev"])
        return resp

    def _apply(self, cmd: dict) -> None:
        """Apply one command and queue its ack (ok:false is a warning only, the host never retries)."""
        cap = cmd["capability"]
        try:
            if cap not in self.declared:
                raise ValueError("capability not declared")
            self.sim.set(cap, cmd["value"])  # a value-less button arrives with value null
            ack = {"id": cmd["id"], "ok": True}
            if cap in CATALOG and readable(cap):
                self._force.add(cap)  # report the new value in the next state
        except ValueError as e:
            ack = {"id": cmd["id"], "ok": False, "error": str(e)}
        log.info("cmd %s %s", cap, "ok" if ack["ok"] else f"FAILED: {ack['error']}")
        self.acks.append(ack)

    # ---- the loop
    def _poll_wait(self) -> float:
        """Long-poll no longer than the next heartbeat or interval-due capability (at least 1 s, at most poll_wait_s)."""
        now = time.time()
        nxt = min([self._last_state + self.heartbeat] + [d for c, d in self._due.items() if c in self.enabled])
        return max(1, min(self.poll_wait, nxt - now))

    async def _sleep(self) -> None:
        w, self.wait = self.wait, 0
        if w:
            await asyncio.sleep(w)
        if self.reload_pending:
            self.reload_pending = False
            self.reload_config()

    async def run(self) -> None:
        while True:
            t0 = time.time()
            if self.need_hello:
                await self.hello()
                await self._sleep()
                if self.need_hello:
                    continue
            vals = self.collect()
            if vals or self.acks or t0 - self._last_state >= self.heartbeat:
                await self.send_state(vals)
                await self._sleep()
                if self.need_hello:
                    continue
            n = len(self.commands)
            await self.poll_commands(self._poll_wait())
            await self._sleep()
            if len(self.commands) == n and time.time() - t0 < 1:
                await asyncio.sleep(1 - (time.time() - t0))  # never spin faster than 1 iteration/s

    # ---- lifecycle
    async def start(self) -> None:
        self._task = asyncio.create_task(self.run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        if self._session:
            await self._session.close()
            self._session = None

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, *exc):
        await self.stop()

    async def until(self, predicate, timeout: float = 5) -> None:
        """Wait (for tests against a started client) until predicate() is true."""
        async with asyncio.timeout(timeout):
            while not predicate():
                await asyncio.sleep(0.02)


class SimClient(Agent):
    """In-process simulated device for tests: SimClient(url, token, state_dir, capabilities=[...], device={...})."""

    def __init__(self, base_url: str, token: str, state_dir: str | Path, capabilities=None, device: dict | None = None,
                 values: dict | None = None, send_serial: bool = False, **timing):
        # capabilities: catalog ids (default all) or hello entries; device: hello `device` overrides; values: initial readings
        super().__init__(Config(base_url.rstrip("/"), token, send_serial), state_dir,
                         SimDevice(capabilities, device, values), **timing)
