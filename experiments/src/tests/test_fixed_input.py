import json

import click
import numpy as np
import pytest
from click.testing import CliRunner

from screamingchannels import reproduce
from tests.test_reproduce import _FakeSerial


def test_resolve_prefers_file_over_hex(tmp_path):
    p = tmp_path / "k.hex"
    p.write_text("00112233445566778899aabbccddeeff\n")
    out = reproduce.resolve_fixed_value("ffffffffffffffffffffffffffffffff", str(p))
    assert out == bytes.fromhex("00112233445566778899aabbccddeeff")


def test_resolve_hex_when_no_file():
    out = reproduce.resolve_fixed_value("00112233445566778899aabbccddeeff", None)
    assert out == bytes.fromhex("00112233445566778899aabbccddeeff")


def test_resolve_none_when_neither():
    assert reproduce.resolve_fixed_value(None, None) is None


def test_resolve_bad_length_raises():
    with pytest.raises(click.UsageError):
        reproduce.resolve_fixed_value("abcd", None)


def test_resolve_bad_file_hex_raises(tmp_path):
    p = tmp_path / "k.hex"
    p.write_text("nothex")
    with pytest.raises(click.UsageError):
        reproduce.resolve_fixed_value(None, str(p))


def _make_replay_capture(tmp_path):
    fs = 5e6
    t = np.arange(400) / fs
    burst = 0.8 * np.exp(2j * np.pi * 1.9e6 * t)
    gap = 0.001 * np.ones(400, dtype=np.complex64)
    cap = np.concatenate(
        [np.concatenate([burst, gap]) for _ in range(8)]
    ).astype(np.complex64)
    replay = tmp_path / "replay.cf32"
    cap.tofile(str(replay))
    return replay, fs


def test_collect_fixed_key_and_plaintext_from_file(tmp_path, monkeypatch):
    replay, fs = _make_replay_capture(tmp_path)

    config = {
        "firmware": {"mode": "tinyaes", "fixed_key": False, "modulate": True},
        "collection": {
            "target_freq": 2.528e9, "sampling_rate": fs,
            "num_points": 3, "num_traces_per_point": 3,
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

    # fixed key via hex, fixed plaintext via file
    pt_file = tmp_path / "pt.hex"
    pt_file.write_text("aabbccddeeff00112233445566778899\n")
    fixed_key_hex = "0f0e0d0c0b0a09080706050403020100"

    monkeypatch.setattr(reproduce.serial, "Serial", _FakeSerial)
    monkeypatch.setattr(reproduce.serial.tools.list_ports, "comports", lambda: [])

    runner = CliRunner()
    result = runner.invoke(reproduce.cli, [
        "--radio=file", "--outfile", str(outfile),
        "--device", "/dev/fake", "--replay-file", str(replay),
        "collect",
        "--fixed-key", fixed_key_hex,
        "--plaintext-file", str(pt_file),
        str(cfg_path), str(target),
    ])
    assert result.exit_code == 0, result.output

    # Despite num_points=3, fixing both key and plaintext collapses each to one line.
    key_lines = [l for l in (target / "key_.txt").read_text().splitlines() if l.strip()]
    pt_lines = [l for l in (target / "pt_.txt").read_text().splitlines() if l.strip()]
    assert key_lines == ["0f0e0d0c0b0a09080706050403020100"]
    assert pt_lines == ["aabbccddeeff00112233445566778899"]

    saved = list(target.glob("avg_*.npy"))
    assert saved, "no trace saved"
