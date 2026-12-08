"""Device config file parser, exactly per contract/config-file.md ("Parsing rules" and "Validity")."""
import re
from dataclasses import dataclass
from pathlib import Path


class ConfigError(ValueError):
    """The config is invalid: the agent must not start (the message says why)."""


@dataclass
class Config:
    url: str
    token: str
    send_serial: bool = False


def parse_config(data: bytes | str) -> Config:
    text = data.decode("utf-8") if isinstance(data, bytes) else data  # rule 1: UTF-8
    text = text.removeprefix("﻿").replace("\r", "")  # rule 1: BOM, all CRs ignored
    url = token = ""
    send_serial = False
    for line in text.split("\n"):
        line = line.strip(" \t")  # rule 2
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (s.strip(" \t") for s in line.split("=", 1))  # rule 3: first "="
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':  # rule 4: exactly one pair, no re-trim
            value = value[1:-1]
        if key == "url":  # rule 5: last wins
            url = value
        elif key == "token":
            token = value
        elif key == "send_serial":  # rule 7: sticky, only the exact value "1"
            send_serial = send_serial or value == "1"
    url = url.rstrip("/")  # rule 6
    url = re.sub(r"/api/panel_control/[^/]+$", "", url)  # rule 6: v1 url migration
    if not re.match(r"https?://.", url):  # Validity
        raise ConfigError("url missing or not http(s)://")
    if not token:
        raise ConfigError("token missing")
    return Config(url, token, send_serial)


def load_config(path: str | Path) -> Config:
    try:
        return parse_config(Path(path).read_bytes())
    except (OSError, UnicodeDecodeError) as e:  # unreadable or missing file is invalid
        raise ConfigError(f"config not readable: {path}") from e
