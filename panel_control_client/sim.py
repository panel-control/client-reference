"""Simulated device: a configurable subset of the catalog, settable values, commands applied like a real device."""
import json
from pathlib import Path

CATALOG = {c["id"]: c for c in json.loads((Path(__file__).parent / "catalog.json").read_text())["capabilities"]}
DEFAULTS = {"brightness": 50, "warmth": 0, "keep_awake": False, "battery_level": 80, "charging": False,
            "power_state": "active", "cpu_usage": 5, "wifi_signal": 70, "ip_address": "192.168.1.50",
            "ssid": "sim-net", "mac_address": "02:00:00:00:00:01", "kernel_version": "6.1.0-sim"}
IDENTITY = {"manufacturer": "Panel Control", "model": "Reference Simulator", "sw_version": "0.1.0"}


def readable(cap: str) -> bool:
    """Write-only capabilities (buttons) are never read and never appear in state.values."""
    return "r" in CATALOG[cap]["access"]


class SimDevice:
    def __init__(self, capabilities=None, identity: dict | None = None, values: dict | None = None):
        # capabilities: catalog ids, or hello entries like {"id": "brightness", "min": 0, "max": 100}
        self.capabilities = [c if isinstance(c, dict) else {"id": c} for c in (capabilities or CATALOG)]
        unknown = [c["id"] for c in self.capabilities if c["id"] not in CATALOG]
        if unknown:
            raise ValueError(f"not in the catalog: {unknown}")
        self.ids = [c["id"] for c in self.capabilities]
        self.identity = {**IDENTITY, **(identity or {})}  # serial_number only goes out with send_serial=1
        self.values = {i: DEFAULTS.get(i, "" if CATALOG[i]["type"] == "text" else False if CATALOG[i]["type"] == "boolean" else 0)
                       for i in self.ids if readable(i)}
        self.values.update(values or {})
        self.applied: list[tuple[str, object]] = []  # (capability, value) of every command applied; press value is None
        self.fail: dict[str, str] = {}  # capability -> error: its next commands fail (ack ok:false)

    def get(self, cap: str):
        if cap == "frontlight_on" and "brightness" in self.values:  # catalog: true when brightness > 0
            return self.values["brightness"] > 0
        return self.values.get(cap)

    def set(self, cap: str, value) -> None:
        """Apply a command; raise ValueError(message) on failure (the agent acks it ok:false)."""
        c = CATALOG.get(cap)
        if cap not in self.ids:
            raise ValueError("capability not declared")
        if "w" not in c["access"]:
            raise ValueError("capability is read-only")
        if cap in self.fail:
            raise ValueError(self.fail[cap])
        if c["type"] == "none":
            if value is not None:
                raise ValueError("press takes no value")
        elif c["type"] == "boolean":
            if not isinstance(value, bool):
                raise ValueError("expected boolean")
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or not c["min"] <= value <= c["max"]:
            raise ValueError("expected number in range")
        if c["type"] != "none":
            self.values[cap] = value
        self.applied.append((cap, value))
