import numpy as np
import pytest

from screamingchannels.load import (count_traces, generic_load, load_all, load_one,
                                    load_traces)


def write(folder, traces, pts=None, keys=None, name=""):
    for i, trace in enumerate(traces):
        np.save(folder / ("avg_%s_%d.npy" % (name, i)), np.asarray(trace, dtype=float))
    (folder / "pt_.txt").write_text(
        "\n".join(pts if pts else ["%032x" % i for i in range(len(traces))]))
    (folder / "key_.txt").write_text("\n".join(keys or ["ff" * 16]))


def test_load_one_and_all(tmp_path):
    p = tmp_path / "pt.txt"
    p.write_text("0001\n02ff\n\n")
    assert load_one(p) == [0, 1]
    assert load_all(p) == [[0, 1], [2, 255]]
    assert load_all(p, number=1) == [[0, 1]]


def test_generic_load_all_the_traces_by_default(tmp_path):
    write(tmp_path, [[1, 2, 3], [0, 0, 0], [7, 8, 9]])
    fixed_key, pts, keys, traces = generic_load(str(tmp_path), "", 0)
    assert fixed_key
    # the empty trace is skipped together with its plaintext
    np.testing.assert_array_equal(traces, [[1, 2, 3], [7, 8, 9]])
    assert [p[-1] for p in pts] == [0, 2]
    assert keys == [[255] * 16] * 2


def test_generic_load_window_and_norm(tmp_path):
    write(tmp_path, [[9, 1, 2, 3], [9, 3, 2, 1]])
    np.testing.assert_array_equal(generic_load(tmp_path, "", 2, 1, 3)[3], [[1, 2], [3, 2]])
    np.testing.assert_array_equal(generic_load(tmp_path, "", 2, 2, 0)[3], [[2, 3], [2, 1]])
    traces = generic_load(tmp_path, "", 2, norm=True)[3]
    np.testing.assert_allclose(traces.mean(axis=1), 0, atol=1e-12)
    np.testing.assert_allclose(traces.std(axis=1), 1)


@pytest.mark.parametrize("average,expected,which", [
    (True, [[2, 3], [5, 5]], [0, 1]),
    (False, [[1, 2], [3, 4], [5, 5], [5, 5]], [0, 0, 1, 1]),
])
def test_generic_load_keep_all(tmp_path, average, expected, which):
    write(tmp_path, [[[1, 2], [3, 4]], [[5, 5], [5, 5]]])
    _, pts, _, traces = generic_load(tmp_path, "", 0, average=average)
    np.testing.assert_array_equal(traces, expected)
    assert [p[-1] for p in pts] == which


def test_generic_load_fixed_plaintext_in_one_line(tmp_path):
    write(tmp_path, [[1, 2], [3, 4]], pts=["ab" * 16])
    assert generic_load(tmp_path, "", 0)[1] == [[0xab] * 16] * 2


def test_generic_load_mimo(tmp_path):
    write(tmp_path, [[1, 2]])
    write(tmp_path, [[5, 6]], name="_mr")
    assert generic_load(tmp_path, "", 0, mimo="mr")[3].tolist() == [[5, 6]]


def test_count_traces(tmp_path):
    folder = tmp_path / "odd [name]"
    folder.mkdir()
    write(folder, [[1]] * 11)
    np.save(folder / "raw__99.npy", [1])
    np.save(folder / "avg__mr_50.npy", [1])
    assert count_traces(folder) == 11
    assert count_traces(tmp_path) == 0


def test_load_traces_aligns_and_cuts(tmp_path):
    pulse = np.zeros(20)
    pulse[8:11] = [1, 5, 1]
    write(tmp_path, [np.zeros(20), pulse, np.roll(pulse, 3), np.roll(pulse, -4)])
    traces = load_traces(str(tmp_path / "avg_"), 4, 5, 15)
    assert traces.shape == (4, 10)
    assert not traces[0].any()
    for trace in traces[1:]:
        np.testing.assert_array_equal(trace, pulse[5:15])
