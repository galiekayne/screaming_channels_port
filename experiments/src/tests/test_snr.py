import numpy as np

from screamingchannels import snr_compare


def _hw(x):
    return bin(x).count("1")


def _make_leaky_traces(n=3000, t=20, leak_sample=0, seed=0):
    """Traces whose sample `leak_sample` leaks HW(sbox[pt[0] ^ key[0]]).

    Returns (traces, plaintexts, key) with plaintexts/key in the list-of-ints
    form that load_all/load_one produce.
    """
    rng = np.random.default_rng(seed)
    key = list(range(16))  # key[0] == 0
    plaintexts = [[int(b) for b in rng.integers(0, 256, size=16)] for _ in range(n)]
    traces = rng.normal(0.0, 0.05, size=(n, t))
    for i in range(n):
        leak = _hw(snr_compare.sbox[plaintexts[i][0] ^ key[0]])
        traces[i, leak_sample] += leak
    return traces, plaintexts, key


def test_compute_snr_peaks_at_leaking_sample():
    traces, pts, key = _make_leaky_traces(leak_sample=0)
    snr = snr_compare.compute_snr(traces, pts, key[0], 0)
    assert np.argmax(snr) == 0


def test_compute_snr_few_classes_returns_zeros():
    traces, _, key = _make_leaky_traces(n=200)
    same_pts = [[7] * 16 for _ in range(traces.shape[0])]  # one HW class only
    out = snr_compare.compute_snr(traces, same_pts, key[0], 0)
    assert out.shape == (traces.shape[1],)
    assert (out == 0).all()


def test_compute_waveform_snr_shape():
    traces, _, _ = _make_leaky_traces(n=100)
    out = snr_compare.compute_waveform_snr(traces)
    assert out.shape == (traces.shape[1],)


def test_known_key_correlation_peaks_at_leak():
    traces, pts, key = _make_leaky_traces(leak_sample=0)
    corr = snr_compare.compute_known_key_correlation(traces, pts, key[0], 0)
    assert np.argmax(corr) == 0
