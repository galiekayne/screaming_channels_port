import importlib

import numpy as np

from screamingchannels import sdr


def test_make_source_file(tmp_path):
    infile = tmp_path / "in.cf32"
    np.array([1 + 2j, 3 + 4j], dtype=np.complex64).tofile(str(infile))
    src = sdr.make_source("file", 2.4e9, 5e6, str(tmp_path / "out.cf32"),
                          {"replay_file": str(infile)})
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
    try:
        sdr.SoapySource("hackrf", 2.4e9, 5e6, str(tmp_path / "out.cf32"))
    except sdr.SDRUnavailableError as e:
        assert "PothosSDR" in str(e) or "SoapySDR" in str(e)
    else:
        raise AssertionError("expected SDRUnavailableError")


def test_sdr_module_imports_without_soapy(monkeypatch):
    # Importing the module must never require SoapySDR to be installed.
    mod = importlib.reload(sdr)
    assert hasattr(mod, "make_source")
    assert hasattr(mod, "SDRSource")
