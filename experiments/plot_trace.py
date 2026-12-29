#!/usr/bin/env python3
"""
Overlay one or more averaged traces (``avg_*.npy``) on a single plot.

Usage::

    python3 plot_trace.py avg__0.npy avg__1.npy ...
    python3 plot_trace.py "OUTDIR/avg__*.npy"

Each argument is a NumPy ``.npy`` file written by ``sc-experiment collect``.
The magnitude (``np.absolute``) of every trace is plotted on shared axes.
"""

import glob
import os
import sys

import numpy as np


def traces_for_plot(files):
    """
    Load each ``.npy`` file and return ``[(filename, magnitude_array), ...]``.

    Raises FileNotFoundError (naming the path) for a missing file, so the
    caller gets a clear error instead of a raw NumPy traceback.
    """
    result = []
    for f in files:
        if not os.path.exists(f):
            raise FileNotFoundError(f)
        trace = np.load(f)
        result.append((f, np.absolute(trace)))
    return result


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("usage: plot_trace.py avg_0.npy [avg_1.npy ...]", file=sys.stderr)
        return 1

    from matplotlib import pyplot as plt

    # The Windows command prompt does not expand wildcards.
    files = []
    for arg in argv:
        files += sorted(glob.glob(arg)) or [arg]
    traces = traces_for_plot(files)
    for label, magnitude in traces:
        plt.plot(magnitude, label=os.path.basename(label))
    if len(traces) > 1:
        plt.legend()
    plt.xlabel("Sample")
    plt.ylabel("Magnitude")
    plt.show()
    return 0


if __name__ == "__main__":
    sys.exit(main())
