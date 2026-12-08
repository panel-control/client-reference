from pathlib import Path

import pytest

from panel_control_client import ConfigError, load_config, parse_config

FIX = Path(__file__).resolve().parents[1] / "contract" / "config-fixtures"
NAMES = sorted(p.stem for p in FIX.glob("*.conf"))


@pytest.mark.parametrize("name", NAMES)
def test_fixture(name):
    expected = (FIX / f"{name}.expected").read_text().splitlines()
    if expected == ["invalid"]:
        with pytest.raises(ConfigError):
            parse_config((FIX / f"{name}.conf").read_bytes())
        return
    c = parse_config((FIX / f"{name}.conf").read_bytes())
    assert [f"url={c.url}", f"token={c.token}", f"send_serial={int(c.send_serial)}"] == expected


def test_fixture_count():
    assert len(NAMES) >= 30


def test_missing_file_is_invalid(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "nope")
