import importlib.util
import os

import numpy as np
import pytest

_PLOT_TRACE_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "plot_trace.py")


def _load_plot_trace():
    spec = importlib.util.spec_from_file_location("plot_trace", _PLOT_TRACE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_traces_for_plot_loads(tmp_path):
    plot_trace = _load_plot_trace()
    np.save(str(tmp_path / "a.npy"), np.array([-1, 2, -3], dtype=np.float32))
    out = plot_trace.traces_for_plot([str(tmp_path / "a.npy")])
    assert out[0][0].endswith("a.npy")
    assert np.array_equal(out[0][1], np.abs(np.array([-1, 2, -3], dtype=np.float32)))


def test_traces_for_plot_missing_file_errors(tmp_path):
    plot_trace = _load_plot_trace()
    with pytest.raises(FileNotFoundError):
        plot_trace.traces_for_plot([str(tmp_path / "nope.npy")])
