import numpy as np
from click.testing import CliRunner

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


def _write_dataset(folder, traces, plaintexts, keys):
    folder.mkdir()
    for i, trace in enumerate(traces):
        np.save(folder / ("avg__%d.npy" % i), trace)
    for name, values in (("pt_", plaintexts), ("key_", keys)):
        (folder / (name + ".txt")).write_text("\n".join(bytes(v).hex() for v in values))
    return folder


def test_load_dataset_with_variable_key(tmp_path):
    rng = np.random.default_rng(1)
    pts, keys = rng.integers(0, 256, (2, 400, 16)).tolist()
    traces = 10 + rng.normal(0, 0.05, (400, 20))
    for i in range(400):
        traces[i, 5] += _hw(snr_compare.sbox[pts[i][3] ^ keys[i][3]])
    traces[0] = traces[17] = 0      # errors during collection
    folder = _write_dataset(tmp_path / "d", traces, pts, keys)
    loaded, new_pts, key = snr_compare.load_dataset(str(folder), 0, 0, 0)
    assert len(loaded) == len(new_pts) == 398
    corr = snr_compare.compute_known_key_correlation(loaded, new_pts, key[3], 3)
    assert np.argmax(corr) == 5 and corr[5] > 0.99


def test_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("MPLBACKEND", "Agg")
    traces, pts, key = _make_leaky_traces(n=300)
    good = _write_dataset(tmp_path / "good", 10 + traces, pts, [key])
    bad_key = tmp_path / "other_key.txt"
    bad_key.write_text("55" * 16)
    noise = _write_dataset(tmp_path / "noise", 10 + traces, [], [])

    def run(*args):
        result = CliRunner().invoke(snr_compare.main, [
            "--data-path", str(good), "--save", str(tmp_path / "plot.png"), *args])
        assert result.exception is None or isinstance(result.exception, SystemExit)
        return result

    result = run("--all-bytes")
    assert result.exit_code == 0 and (tmp_path / "plot.png").stat().st_size > 0
    peak = lambda r: float(r.output.split("Peak correlation:")[1].split()[0])
    assert peak(run()) > 0.99 > 0.5 > peak(run("--key-file", str(bad_key)))
    # background noise has no key
    assert run("--data-path2", str(noise), "--waveform").exit_code == 0
    result = run("--data-path2", str(noise))
    assert result.exit_code == 2 and "--waveform" in result.output
