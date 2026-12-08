import re

from panel_control_client import load_device_id


def test_generated_persisted_and_stable(tmp_path):
    a = load_device_id(tmp_path / "s")
    assert re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", a)
    assert (tmp_path / "s" / "device.id").read_text() == a + "\n"
    assert load_device_id(tmp_path / "s") == a


def test_invalid_is_regenerated(tmp_path):
    for bad in ["", "garbage", "0B9D7F2E-4C1A-4E5B-9A3D-6F1E2C3B4A5D", "0b9d7f2e-4c1a-4e5b-9a3d-6f1e2c3b4a5d-x"]:
        (tmp_path / "device.id").write_text(bad)
        new = load_device_id(tmp_path)
        assert new != bad and load_device_id(tmp_path) == new
