import json
import os

import numpy as np
from click.testing import CliRunner

from screamingchannels import reproduce


def test_encode_for_device_is_bytes():
    out = reproduce._encode_for_device(b"\x00\x01\xff")
    assert isinstance(out, bytes)
    assert out == b"0 1 255"


def test_config_parses_backward_compatible():
    cfg_path = os.path.join(os.path.dirname(__file__), "..", "..",
                            "config", "example_collection_attack.json")
    with open(cfg_path) as f:
        cfg_dict = json.load(f)
    cfg_dict["firmware"].setdefault("mask_mode", 0)
    cfg_dict["firmware"].setdefault("slow_mode_sleep_time", 0.001)
    cfg_dict["collection"].setdefault("traces_per_point_multiplier", 1.2)
    fw = reproduce.FirmwareConfig(**cfg_dict["firmware"])
    col = reproduce.CollectionConfig(**cfg_dict["collection"])
    assert fw.mode == "tinyaes"
    assert col.sampling_rate == 5e6


def test_resolve_device_falls_back_when_missing(monkeypatch):
    class _Port:
        device = "COM3"
    monkeypatch.setattr(reproduce.os.path, "exists", lambda p: False)
    monkeypatch.setattr(reproduce.serial.tools.list_ports, "comports",
                        lambda: [_Port()])
    assert reproduce.resolve_device("/dev/ttyACM0") == "COM3"


class _FakeSerial:
    """Minimal serial stub that echoes parameter payloads so checks pass."""
    def __init__(self, *a, **k):
        self._last = b""

    def write(self, data):
        if data[:1] in (b"p", b"k") and len(data) > 1 and chr(data[1]).isdigit():
            self._last = data[1:].strip()

    def readline(self):
        return self._last + b"\r\n"

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def close(self):
        pass


def test_collect_uses_file_source(tmp_path, monkeypatch):
    # synthetic replay capture with tone bursts in the trigger band
    fs = 5e6
    t = np.arange(400) / fs
    burst = 0.8 * np.exp(2j * np.pi * 1.9e6 * t)
    gap = 0.001 * np.ones(400, dtype=np.complex64)
    cap = np.concatenate([np.concatenate([burst, gap]) for _ in range(8)]).astype(np.complex64)
    replay = tmp_path / "replay.cf32"
    cap.tofile(str(replay))

    config = {
        "firmware": {"mode": "tinyaes", "fixed_key": True, "modulate": True},
        "collection": {
            "target_freq": 2.528e9, "sampling_rate": fs,
            "num_points": 1, "num_traces_per_point": 3,
            "bandpass_lower": 1.85e6, "bandpass_upper": 1.95e6,
            "lowpass_freq": 5e3, "drop_start": 0.0,
            "trigger_rising": True, "trigger_offset": 0.0,
            "signal_length": 80e-6, "template_name": None,
            "min_correlation": 0.0,
        },
    }
    cfg_path = tmp_path / "cfg.json"
    cfg_path.write_text(json.dumps(config))
    target = tmp_path / "out"
    target.mkdir()
    outfile = tmp_path / "cap"

    monkeypatch.setattr(reproduce.serial, "Serial", _FakeSerial)
    monkeypatch.setattr(reproduce.serial.tools.list_ports, "comports", lambda: [])

    runner = CliRunner()
    result = runner.invoke(reproduce.cli, [
        "--radio=file", "--outfile", str(outfile),
        "--device", "/dev/fake", "--replay-file", str(replay),
        "collect", str(cfg_path), str(target),
    ])
    assert result.exit_code == 0, result.output
    saved = list(target.glob("avg_*.npy"))
    assert saved, "no trace saved"


def test_make_source_threads_gain_and_bandwidth(tmp_path, monkeypatch):
    from screamingchannels import sdr
    from tests.test_sdr import _patch_soapy
    _patch_soapy(monkeypatch)

    monkeypatch.setattr(reproduce, "RADIO", reproduce.Radio.HackRF)
    monkeypatch.setattr(reproduce, "RADIO_ADDRESS", "")
    monkeypatch.setattr(reproduce, "REPLAY_FILE", None)
    monkeypatch.setattr(reproduce, "GAIN", 25)
    monkeypatch.setattr(reproduce, "BANDWIDTH", 2e6)
    monkeypatch.setattr(reproduce, "OUTFILE", str(tmp_path / "cap"))

    src = reproduce._make_source(2.4e9, 5e6)
    assert 25 in src._device.gain_overall
    assert src._device.bandwidth == 2e6
