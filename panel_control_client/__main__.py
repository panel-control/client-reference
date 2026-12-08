"""CLI: python -m panel_control_client run|hello --config FILE [--state-dir DIR] [--caps a,b,c]"""
import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

from .agent import Agent
from .config import ConfigError, load_config
from .sim import SimDevice


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="panel_control_client")
    p.add_argument("cmd", choices=["run", "hello"], help="run: the agent loop; hello: one hello, print the response")
    p.add_argument("--config", required=True, help="device config file (contract/config-file.md)")
    p.add_argument("--state-dir", default=str(Path(os.environ.get("XDG_STATE_HOME", "~/.local/state")).expanduser()
                                              / "panel-control-client"), help="holds device.id")
    p.add_argument("--caps", help="comma-separated catalog ids to declare (default: all)")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        cfg = load_config(a.config)
        sim = SimDevice(a.caps.split(",") if a.caps else None)
    except (ConfigError, ValueError) as e:
        sys.exit(f"error: {e}")
    agent = Agent(cfg, a.state_dir, sim, config_path=a.config)

    async def go() -> int:
        try:
            if a.cmd == "run":
                await agent.run()
                return 0
            resp = await agent.hello()
            print(resp.raw)
            return 0 if resp.status == 200 else 1
        finally:
            await agent.stop()

    try:
        sys.exit(asyncio.run(go()))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
