import json
import threading

import numpy as np
import pytest
from click.testing import CliRunner

from screamingchannels import reproduce

zmq = pytest.importorskip("zmq")


class FakeBeacon:
    """Speaks the protocol of eddystone.py from a thread instead of a process."""
    def __init__(self, cmd):
        assert cmd[1:] == ["-m", "screamingchannels.eddystone", "aa:bb"]
        self.challenges = 0
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        socket = zmq.Context.instance().socket(zmq.REQ)
        socket.connect("tcp://127.0.0.1:7777")
        reply = b"ble dongle ready"
        while True:
            socket.send(reply)
            command = socket.recv()
            if command == b"set new key":
                reply = bytes(range(16))
            elif command == b"reconnect":
                reply = b"ready with new key"
            elif command == b"start":
                reply = bytes([self.challenges]) * 16
                self.challenges += 1
            elif command == b"quit":
                socket.send(b"done")
                break

    def poll(self):
        return None if self.thread.is_alive() else 0

    def wait(self, timeout):
        self.thread.join(timeout)

    def terminate(self):
        pass


def test_eddystone(tmp_path, monkeypatch):
    np.zeros(100, dtype=np.complex64).tofile(tmp_path / "iq")
    config = {"firmware": {"mode": "tinyaes", "fixed_key": True, "modulate": True},
              "collection": dict.fromkeys([
                  "bandpass_lower", "bandpass_upper", "lowpass_freq", "drop_start",
                  "trigger_offset", "trigger_rising", "signal_length", "min_correlation",
                  "template_name", "target_freq", "num_traces_per_point"], 0)}
    config["collection"].update(num_points=3, sampling_rate=5e6)
    (tmp_path / "cfg.json").write_text(json.dumps(config))
    monkeypatch.setattr(reproduce.subprocess, "Popen", FakeBeacon)
    # the second capture has no trace: it must be dropped with its challenge
    traces = iter([np.ones(5), np.zeros(5), 2 * np.ones(5)])
    monkeypatch.setattr(reproduce.analyze, "extract", lambda *_args: next(traces))

    result = CliRunner().invoke(reproduce.cli, [
        "--radio=file", "--replay-file", str(tmp_path / "iq"), "--outfile", str(tmp_path / "cap"),
        "eddystone_unlock_collect", "--mac-address", "aa:bb",
        str(tmp_path / "cfg.json"), str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "key_.txt").read_text() == bytes(range(16)).hex()
    assert (tmp_path / "pt_.txt").read_text().split() == ["00" * 16, "02" * 16]
    assert np.load(tmp_path / "avg__1.npy")[0] == 2
