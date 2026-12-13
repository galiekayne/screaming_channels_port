import numpy as np

from screamingchannels.load import load_one, load_all, load_traces


def test_load_one_parses_hex(tmp_path):
    p = tmp_path / "key.txt"
    p.write_text("00ff10\n")
    assert load_one(str(p)) == [0, 255, 16]


def test_load_all_number_limit(tmp_path):
    p = tmp_path / "pt.txt"
    p.write_text("0001\n0203\n0405\n")
    assert load_all(str(p), number=2) == [[0, 1], [2, 3]]


def test_load_all_reads_everything(tmp_path):
    p = tmp_path / "pt.txt"
    p.write_text("0001\n0203\n")
    assert load_all(str(p)) == [[0, 1], [2, 3]]


def test_load_traces_windows_and_aligns(tmp_path):
    for i in range(3):
        np.save(str(tmp_path / f"avg__{i}.npy"), np.arange(10, dtype=np.float32))
    out = load_traces(str(tmp_path / "avg_"), 3, 2, 6)
    assert out.shape == (3, 4)
