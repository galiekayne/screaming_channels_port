import types

import numpy as np

from screamingchannels import analyze


def _cfg(**overrides):
    base = dict(
        target_freq=2.4e9,
        sampling_rate=1e6,
        num_points=1,
        num_traces_per_point=100,
        traces_per_point_multiplier=1.2,
        bandpass_lower=0.18e6,
        bandpass_upper=0.22e6,
        lowpass_freq=2e3,
        drop_start=0.0,
        trigger_offset=0.0,
        trigger_rising=True,
        signal_length=100e-6,  # 100 samples at 1 MHz
        template_name=None,
        min_correlation=0.0,
    )
    base.update(overrides)
    return types.SimpleNamespace(**base)


def _synthetic_bursts(fs=1e6, tone=0.2e6, n_bursts=6, burst=200, gap=200):
    """A quiet background with periodic tone bursts in the trigger band."""
    out = []
    t_burst = np.arange(burst) / fs
    for _ in range(n_bursts):
        out.append(0.8 * np.exp(2j * np.pi * tone * t_burst))
        out.append(0.001 * np.ones(gap, dtype=np.complex64))
    return np.concatenate(out).astype(np.complex64)


def test_bandpass_filter_passband_gain():
    fs = 1e6
    t = np.arange(4000) / fs
    inband = np.sin(2 * np.pi * 0.2e6 * t)
    outband = np.sin(2 * np.pi * 0.01e6 * t)
    yin = analyze.butter_bandpass_filter(inband, 0.18e6, 0.22e6, fs, 6)
    yout = analyze.butter_bandpass_filter(outband, 0.18e6, 0.22e6, fs, 6)
    # settle transients, compare steady-state energy
    assert np.std(yin[1000:]) > 10 * np.std(yout[1000:])


def test_find_starts_detects_bursts():
    cfg = _cfg()
    sig = np.absolute(_synthetic_bursts())
    starts, trigger, average = analyze.find_starts(cfg, sig)
    assert len(starts) >= 1


def test_extract_returns_average_trace(tmp_path):
    cfg = _cfg()
    capture = tmp_path / "cap"
    _synthetic_bursts().tofile(str(capture))
    out = analyze.extract(str(capture), cfg)
    assert out.shape == (int(cfg.signal_length * cfg.sampling_rate),)


def test_extract_empty_file_returns_zero_trace(tmp_path):
    trace_len = 100
    template = tmp_path / "tpl.npy"
    np.save(str(template), np.ones(trace_len, dtype=np.float32))
    cfg = _cfg(template_name=str(template), drop_start=10.0)  # drops past end of data
    capture = tmp_path / "cap"
    _synthetic_bursts().tofile(str(capture))
    out = analyze.extract(str(capture), cfg)
    assert out.shape == (trace_len,)
    assert (out == 0).all()


def test_extract_empty_data_no_template_returns_zero_trace(tmp_path):
    # First-run workflow uses template_name=None. If data is empty after
    # drop_start, extract must return a zero trace of the configured length,
    # not crash on len(None).
    cfg = _cfg(template_name=None, drop_start=10.0)
    capture = tmp_path / "cap"
    _synthetic_bursts().tofile(str(capture))
    out = analyze.extract(str(capture), cfg)
    assert out.shape == (int(cfg.signal_length * cfg.sampling_rate),)
    assert (out == 0).all()
