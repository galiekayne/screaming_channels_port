import glob
import json
import os
import types

import numpy as np
import pytest
from click.testing import CliRunner

from screamingchannels import reproduce, sdr
from tests.test_sdr import soapy  # noqa: F401 (fixture)

CONFIG_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "config")
KEY = "0f0e0d0c0b0a09080706050403020100"
PT = "aabbccddeeff00112233445566778899"


class FakeTarget:
    """
    Stand-in for serial.Serial that behaves like firmware/main.c.

    Raises if it receives something that the firmware would not understand.
    """
    last = None

    def __init__(self, *_args, **_kwargs):
        self.output = []
        self.log = []
        self.channel = None
        self.mode = None
        FakeTarget.last = self

    def write(self, data):
        assert isinstance(data, bytes)
        self.log.append(data)
        command, rest = data[:1], data[1:].strip()
        if self.log[-2:-1] == [b"a"]:
            self.channel = int(data)
            self.output.append(b"%d\r\n" % self.channel)
        elif self.mode is None:
            assert data in (b"a", b"p0", b"o", b"c", b"n", b"u", b"U", b"w", b"v", b"e")
            if data == b"a":
                self.output.append(b"Enter start channel\r\n")
            elif data == b"p0":
                self.output += [b"power\r\n", b"0\r\n"]
            elif data not in (b"c", b"e"):
                self.output.append(b"ok\r\n")
            if data in (b"n", b"u", b"U", b"w", b"v"):
                self.mode = data
        elif command in (b"k", b"p", b"i"):
            assert len(rest.split(b" ")) == 16
            self.output.append(rest + b"\r\n")
        elif command == b"n":
            self.output.append(rest + b"\r\n")
        elif command == b"r":
            self.output.append(b"done\r\n")
        elif command == b"q":
            self.mode = None
            self.output.append(b"bye\r\n")
        else:
            raise AssertionError("unexpected command %r" % data)

    def readline(self):
        assert self.output, "the target has nothing to say, real one would time out"
        return self.output.pop(0)

    def sent(self, command):
        """Payloads sent with a command, as hex."""
        return [bytes(map(int, data[1:].split())).hex() for data in self.log
                if data[:1] == command and len(data) > 10]

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass


@pytest.fixture
def collect(tmp_path, monkeypatch):
    """Run "collect" against a fake target, replaying a capture."""
    fs = 5e6
    # Each encryption modulates the amplitude, and has a tone used as trigger.
    encryption = 0.5 + 0.2 * np.cos(2 * np.pi * 1.9e6 * np.arange(1500) / fs)
    capture = np.tile(np.concatenate([0.5 * np.ones(900), encryption]), 8)
    replay = tmp_path / "replay.cf32"
    capture.astype(np.complex64).tofile(replay)
    target = tmp_path / "out"
    target.mkdir()
    monkeypatch.setattr(reproduce.serial, "Serial", FakeTarget)
    monkeypatch.setattr(reproduce.serial.tools.list_ports, "comports", lambda: [])
    monkeypatch.setattr(reproduce.time, "sleep", lambda _s: None)

    def run(*args, firmware=None, collection=None, options=(), exit_code=0):
        config = {
            "firmware": {"mode": "tinyaes", "fixed_key": False, "modulate": True},
            "collection": {
                "target_freq": 2.528e9, "sampling_rate": fs,
                "num_points": 3, "num_traces_per_point": 3,
                "bandpass_lower": 1.85e6, "bandpass_upper": 1.95e6,
                "lowpass_freq": 5e3, "drop_start": 0.0,
                "trigger_rising": True, "trigger_offset": 0.0,
                "signal_length": 200e-6, "template_name": None,
                "min_correlation": 0.0,
            },
        }
        config["firmware"].update(firmware or {})
        config["collection"].update(collection or {})
        cfg = tmp_path / "cfg.json"
        cfg.write_text(json.dumps(config))
        result = CliRunner().invoke(reproduce.cli, [
            "--radio=file", "--outfile", str(tmp_path / "cap"), "--device", "/dev/fake",
            "--replay-file", str(replay), *options, "collect", *args, str(cfg), str(target)])
        if result.exception and not isinstance(result.exception, SystemExit):
            raise result.exception
        assert result.exit_code == exit_code, result.output
        run.output = result.output
        return target
    return run


def lines(filename):
    return filename.read_text().splitlines()


@pytest.mark.parametrize("filename", [
    f for f in sorted(glob.glob(os.path.join(CONFIG_DIR, "*.json")))
    if os.path.basename(f) != "villa_mbed.json"],   # its mode was never supported
                         ids=os.path.basename)
def test_shipped_configs_are_valid(filename, monkeypatch):
    monkeypatch.setattr(reproduce.path, "isfile", lambda _p: True)
    with open(filename) as f:
        firmware, collection = reproduce.load_config(f)
    assert collection.sampling_rate > 0


@pytest.mark.parametrize("radio,expected", [
    ("HackRF", [("AMP", 0), ("LNA", 32), ("VGA", 40)]),
    ("USRP_mini", [(41,)]),
    ("PlutoSDR", [(65,)]),
    ("bladeRF", [(30,)]),
])
def test_gains_from_config_reach_the_radio(collect, soapy, radio, expected):  # noqa: F811
    gains = {"channel": 0, "hackrf_gain": 0, "hackrf_gain_if": 35, "hackrf_gain_bb": 39,
             "plutosdr_gain": 65, "usrp_gain": 41, "bladerf_gain": 30}
    collect(collection=gains, options=["--radio=" + radio])
    assert soapy.last.set["Gain", 0] == expected
    collect(collection=gains, options=["--radio=" + radio, "--gain=25"])
    assert soapy.last.set["Gain", 0] == [(25,)]


def test_conventional_mode(collect, soapy):  # noqa: F811
    collect(firmware={"conventional": True}, options=["--radio=HackRF"])
    assert soapy.last.set["Gain", 0] == [("AMP", 0), ("LNA", 24), ("VGA", 28)]
    assert b"a" not in FakeTarget.last.log and b"o" not in FakeTarget.last.log


def test_channel_is_sent_to_the_target(collect):
    collect(collection={"channel": 55})
    assert FakeTarget.last.channel == 55
    assert FakeTarget.last.log[:4] == [b"a", b"55\n", b"o", b"n"]


def test_random_inputs(collect):
    target = collect()
    keys, pts = lines(target / "key_.txt"), lines(target / "pt_.txt")
    assert len(set(keys)) == len(set(pts)) == 3
    assert FakeTarget.last.sent(b"k") == keys
    assert FakeTarget.last.sent(b"p") == pts
    for i in range(3):
        trace = np.load(target / ("avg__%d.npy" % i))
        assert trace.shape == (1000,) and trace.any()


def test_fixed_inputs_are_sent_once(collect, tmp_path):
    pt_file = tmp_path / "pt.hex"
    pt_file.write_text(PT + "\n")
    target = collect("--fixed-key", KEY, "--plaintext-file", str(pt_file))
    assert lines(target / "key_.txt") == [KEY]
    assert lines(target / "pt_.txt") == [PT] * 3    # one per trace
    assert FakeTarget.last.sent(b"k") == [KEY]
    assert FakeTarget.last.sent(b"p") == [PT]


def test_sequences_from_files(collect, tmp_path):
    values = ["%032x" % i for i in range(5)]
    f = tmp_path / "values.txt"
    f.write_text("\n".join(values) + "\n\n")
    # A sequence wins over what the config says.
    target = collect("--plaintext-file", str(f), "--key-file", str(f),
                     firmware={"fixed_key": True, "fixed_plaintext": True})
    assert lines(target / "pt_.txt") == lines(target / "key_.txt") == values[:3]
    assert FakeTarget.last.sent(b"p") == FakeTarget.last.sent(b"k") == values[:3]


@pytest.mark.parametrize("args,message", [
    (["--fixed-key", "abcd"], "32 hex characters"),
    (["--fixed-plaintext", "zz" * 16], "not valid hex"),
])
def test_bad_values(collect, args, message):
    collect(*args, exit_code=2)
    assert message in collect.output


def test_too_few_plaintexts(collect, tmp_path):
    f = tmp_path / "values.txt"
    f.write_text((PT + "\n") * 2)
    collect("--plaintext-file", str(f), exit_code=2)
    assert "at least num_points (3) lines" in collect.output


def test_fixed_vs_fixed(collect):
    target = collect(firmware={"fixed_vs_fixed": True})
    assert lines(target / "key_.txt") == ["00" * 16, "30" * 16, "00" * 16]
    assert set(lines(target / "pt_.txt")) == {"00" * 16}
    collect("--fixed-key", KEY, firmware={"fixed_vs_fixed": True}, exit_code=2)


def test_keygen_mode_sends_init_vectors(collect):
    target = collect(firmware={"mode": "hwcrypto_keygen", "fixed_key": True})
    assert FakeTarget.last.sent(b"i") == lines(target / "pt_.txt")
    assert FakeTarget.last.sent(b"p") == []


def test_keep_all_raw_and_max_power(collect):
    target = collect("--raw", "--max-power", collection={"keep_all": True})
    assert np.load(target / "avg__0.npy").shape == (3, 1000)
    raw = np.load(target / "raw__2.npy")
    assert raw.dtype == np.complex64 and raw.shape == (8 * 2400,)
    assert FakeTarget.last.log[0] == b"p0"


def test_mimo(collect, soapy):  # noqa: F811
    target = collect("--raw", options=["--radio=USRP_B210_MIMO"])
    for what in ("ch1", "ch2", "mr", "eg"):
        assert np.load(target / ("avg__%s_0.npy" % what)).shape == (1000,)
    assert (target / "raw__ch2_0.npy").exists()


def test_combine_mimo():
    a, b = np.array([1., 2., 3.]), np.array([2., 2., 5.])
    mr, eg = reproduce.combine_mimo([a, a], [b, b])
    np.testing.assert_allclose(eg, a + b)
    np.testing.assert_allclose(mr, a * a.mean() / a.std() + b * b.mean() / b.std())
    # nothing received by one of the two antennas
    np.testing.assert_allclose(reproduce.combine_mimo(a, 0 * a)[0], a * a.mean() / a.std())


@pytest.mark.parametrize("firmware,collection,message", [
    ({"mode": "nope"}, {}, "Unsupported firmware mode"),
    ({}, {"hackrf_gian": 1}, "Unknown: hackrf_gian"),
    ({}, {"template_name": "missing.npy"}, "Template missing.npy not found"),
])
def test_config_errors(collect, firmware, collection, message):
    collect(firmware=firmware, collection=collection, exit_code=2)
    assert message in collect.output


def test_missing_radio_is_a_clean_error(collect, monkeypatch):
    monkeypatch.setattr(sdr, "SoapySDR", None)
    collect(options=["--radio=HackRF"], exit_code=1)
    assert "SoapySDR is not installed" in collect.output


def test_background(collect, soapy, tmp_path):  # noqa: F811
    collect()   # writes the config
    out = tmp_path / "background"
    out.mkdir()
    # the fake radio gives only 10 samples per read: keep the traces short
    cfg = json.loads((tmp_path / "cfg.json").read_text())
    cfg["collection"]["signal_length"] = 1e-6
    (tmp_path / "cfg.json").write_text(json.dumps(cfg))
    result = CliRunner().invoke(reproduce.cli, [
        "--radio=HackRF", "--outfile", str(tmp_path / "cap"), "background",
        str(tmp_path / "cfg.json"), str(out), "--num-traces", "2"])
    assert result.exit_code == 0, result.output
    np.testing.assert_array_equal(np.load(out / "avg__0.npy"), np.arange(5))
    assert (out / "pt_.txt").read_text() == (out / "key_.txt").read_text() == ""


@pytest.mark.parametrize("requested,expected", [
    ("COM7", "COM7"),
    ("com7", "com7"),
    ("/dev/ttyACM0", "COM5"),   # the default does not exist: first USB port
])
def test_resolve_device_on_windows(monkeypatch, requested, expected):
    ports = [types.SimpleNamespace(device="COM1", vid=None),
             types.SimpleNamespace(device="COM5", vid=0x1366),
             types.SimpleNamespace(device="COM7", vid=0x1366)]
    monkeypatch.setattr(reproduce.os.path, "exists", lambda p: False)
    monkeypatch.setattr(reproduce.serial.tools.list_ports, "comports", lambda: ports)
    assert reproduce.resolve_device(requested) == expected


def test_paper_commands_keep_their_names():
    assert {"cw_with_regswitch", "create_waterfall", "hwencryption",
            "eddystone_unlock_collect"} <= set(reproduce.cli.commands)
