import types

import numpy as np
import pytest

from screamingchannels import sdr


def test_make_source_file(tmp_path):
    infile = tmp_path / "in.cf32"
    np.array([1 + 2j, 3 + 4j], dtype=np.complex64).tofile(str(infile))
    src = sdr.make_source("file", 2.4e9, 5e6, str(tmp_path / "out.cf32"),
                          replay_file=str(infile))
    assert isinstance(src, sdr.FileSource)


def test_filesource_replays_complex64(tmp_path):
    data = np.array([1 + 2j, 3 - 1j, 0 + 0j, 5 + 5j], dtype=np.complex64)
    infile = tmp_path / "in.cf32"
    outfile = tmp_path / "out.cf32"
    data.tofile(str(infile))
    src = sdr.FileSource(str(infile), str(outfile))
    src.start()
    src.stop()
    src.wait()
    out = np.fromfile(str(outfile), dtype=np.complex64)
    assert np.array_equal(out, data)


def test_filesource_reset_trace_truncates(tmp_path):
    infile = tmp_path / "in.cf32"
    outfile = tmp_path / "out.cf32"
    np.array([1 + 1j], dtype=np.complex64).tofile(str(infile))
    src = sdr.FileSource(str(infile), str(outfile))
    src.start(); src.stop(); src.wait()
    assert outfile.stat().st_size > 0
    src.reset_trace()
    assert outfile.stat().st_size == 0


def test_soapysource_without_soapy_raises_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr(sdr, "SoapySDR", None)
    with pytest.raises(sdr.SDRUnavailableError, match="conda-forge"):
        sdr.make_source("HackRF", 2.4e9, 5e6, str(tmp_path / "out.cf32"))


class FakeDevice:
    """Stand-in for SoapySDR.Device that streams a ramp on each channel."""
    last = None
    fail_open = False
    results = None      # values returned by readStream before the samples

    def __init__(self, args):
        if self.fail_open:
            raise RuntimeError("SoapySDR::Device::make() no match")
        self.args = args
        self.set = {}
        self.streams = 0
        self.active = False
        self.closed = False
        self.pending = list(self.results or [])
        FakeDevice.last = self

    def __getattr__(self, name):
        if not name.startswith("set"):
            raise AttributeError(name)

        def setter(_direction, channel, *args):
            self.set.setdefault((name[3:], channel), []).append(args)
        return setter

    def hasGainMode(self, _direction, _channel):
        return True

    def setupStream(self, _direction, _format, channels):
        self.streams += 1
        self.channels = channels
        return "stream"

    def activateStream(self, _stream):
        self.active = True

    def deactivateStream(self, _stream):
        self.active = False

    def closeStream(self, _stream):
        self.closed = True

    def readStream(self, _stream, buffers, n):
        assert self.active and len(buffers) == len(self.channels)
        if self.pending:
            return types.SimpleNamespace(ret=self.pending.pop(0))
        for channel, buff in enumerate(buffers):
            buff[:10] = np.arange(10) + 100 * channel
        return types.SimpleNamespace(ret=10)


@pytest.fixture
def soapy(monkeypatch):
    monkeypatch.setattr(sdr, "SoapySDR", types.SimpleNamespace(Device=FakeDevice))
    monkeypatch.setattr(FakeDevice, "results", None)
    monkeypatch.setattr(FakeDevice, "fail_open", False)
    return FakeDevice


def make(radio, tmp_path, **kwargs):
    sdr.make_source(radio, 2.4e9, 5e6, str(tmp_path / "out"), **kwargs)
    return FakeDevice.last


@pytest.mark.parametrize("config,expected", [
    ((0, 35, 39), {"AMP": 0, "LNA": 32, "VGA": 40}),    # example configs
    ((0, 40, 44), {"AMP": 0, "LNA": 40, "VGA": 44}),    # defaults
    ((14, 100, 100), {"AMP": 14, "LNA": 40, "VGA": 62}),
    ((0, -5, 0), {"AMP": 0, "LNA": 0, "VGA": 0}),
])
def test_hackrf_gains_like_osmosdr(config, expected):
    assert sdr.hackrf_gains(*config) == expected


def test_gain_per_element_or_overall(soapy, tmp_path):
    dev = make("HackRF", tmp_path, gains={"LNA": 32, "AMP": 0})
    assert dev.set["Gain", 0] == [("LNA", 32), ("AMP", 0)]
    assert dev.set["GainMode", 0] == [(False,)]     # no AGC
    assert make("bladeRF", tmp_path, gains=25).set["Gain", 0] == [(25,)]


@pytest.mark.parametrize("radio,address,args", [
    ("USRP", "10.0.3.40", {"driver": "uhd", "addr": "10.0.3.40"}),
    # Radios on USB must not be searched on the network.
    ("USRP_mini", "10.0.3.40", {"driver": "uhd"}),
    ("USRP_B210", "10.0.3.40", {"driver": "uhd"}),
    ("HackRF", "10.0.3.40", {"driver": "hackrf"}),
    ("PlutoSDR", "10.0.3.40", {"driver": "plutosdr"}),
    ("PlutoSDR", "ip:192.168.2.1", {"driver": "plutosdr", "uri": "ip:192.168.2.1"}),
])
def test_radio_address(soapy, tmp_path, radio, address, args):
    assert make(radio, tmp_path, radio_address=address).args == args


def test_antenna_and_bandwidth(soapy, tmp_path):
    dev = make("USRP_mini", tmp_path)
    assert dev.set["Antenna", 0] == [("TX/RX",)]
    assert ("Bandwidth", 0) not in dev.set
    assert make("HackRF", tmp_path).set["Bandwidth", 0] == [(3e6,)]
    assert make("HackRF", tmp_path, bandwidth=2e6).set["Bandwidth", 0] == [(2e6,)]


def test_capture_more_than_once(soapy, tmp_path):
    out = tmp_path / "out"
    out.write_bytes(b"left over from a previous experiment")
    src = sdr.make_source("HackRF", 2.4e9, 5e6, str(out))
    for _ in range(2):
        src.start()
        src.stop()
        src.wait()
        data = np.fromfile(out, dtype=np.complex64)
        assert len(data) >= 10 and np.array_equal(data[:10], np.arange(10))
        src.reset_trace()
        assert out.stat().st_size == 0
    src.close()
    assert soapy.last.streams == 1 and soapy.last.closed and not soapy.last.active


def test_mimo_writes_one_file_per_antenna(soapy, tmp_path):
    out = str(tmp_path / "out")
    src = sdr.make_source("USRP_B210_MIMO", 2.4e9, 5e6, out, gains=40)
    with src:
        pass
    assert np.fromfile(out, dtype=np.complex64)[1] == 1
    assert np.fromfile(out + "_2", dtype=np.complex64)[1] == 101
    for channel in (0, 1):
        assert soapy.last.set["Antenna", channel] == [("RX2",)]
        assert soapy.last.set["Bandwidth", channel] == [(2.5e6,)]
        assert soapy.last.set["Gain", channel] == [(40,)]


def test_timeout_and_overflow_are_not_fatal(soapy, tmp_path, monkeypatch):
    monkeypatch.setattr(soapy, "results", [-1, -4, 0])
    with sdr.make_source("HackRF", 2.4e9, 5e6, str(tmp_path / "out")):
        pass
    assert (tmp_path / "out").stat().st_size > 0


def test_stream_error_is_reported(soapy, tmp_path, monkeypatch):
    monkeypatch.setattr(soapy, "results", [-7])
    src = sdr.make_source("HackRF", 2.4e9, 5e6, str(tmp_path / "out"))
    with pytest.raises(RuntimeError, match="read error -7"):
        src.start()


def test_silent_radio_is_reported(soapy, tmp_path, monkeypatch):
    monkeypatch.setattr(soapy, "results", [-1] * 10**6)
    monkeypatch.setattr(sdr.SoapySource, "_START_TIMEOUT", 0.05)
    src = sdr.make_source("HackRF", 2.4e9, 5e6, str(tmp_path / "out"))
    with pytest.raises(RuntimeError, match="not sending any samples"):
        src.start()


def test_radio_not_found(soapy, tmp_path, monkeypatch):
    monkeypatch.setattr(soapy, "fail_open", True)
    with pytest.raises(sdr.SDRUnavailableError, match="Check that it is connected"):
        make("HackRF", tmp_path)
