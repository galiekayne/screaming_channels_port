#!/usr/bin/env python3
"""
Load the traces, plaintexts and keys written by sc-experiment.
"""

import glob
import re
from os import path

import numpy as np
from scipy import signal


def load_one(filename):
    """Load the first line of a plaintext/key file."""
    with open(filename, "r") as f:
        return list(bytes.fromhex(f.readline().strip()))


def load_all(filename, number=0):
    """Load all plaintexts or key(s) from a file, or only the first ones."""
    with open(filename, "r") as f:
        lines = [line.strip() for line in f if line.strip()]
    if number != 0:
        lines = lines[:number]
    return [list(bytes.fromhex(line)) for line in lines]


def count_traces(data_path, name=""):
    """How many traces are available, i.e., 1 + the last trace index."""
    pattern = re.compile(r"avg_%s_(\d+)\.npy$" % re.escape(name))
    matches = [pattern.match(path.basename(f))
               for f in glob.glob(path.join(glob.escape(data_path), "*.npy"))]
    return max([int(m.group(1)) + 1 for m in matches if m], default=0)


def load_traces(filename, number, wstart=0, wend=0):
    """
    Load the traces filename_0.npy, filename_1.npy, ... aligned to the first.

    Empty traces (errors during collection) are returned as they are.
    """
    target = None
    aligned = []
    for i in range(number):
        trace = np.absolute(np.load("%s_%d.npy" % (filename, i)))
        if trace.any():
            if target is None:
                target = trace.copy()
            else:
                shift = (np.argmax(signal.correlate(trace, target))
                         - (len(target) - 1))
                if shift > 0:
                    trace = np.concatenate((trace[shift:], np.zeros(shift)))
                elif shift < 0:
                    trace = np.concatenate((np.zeros(-shift), trace[:shift]))
        aligned.append(trace[wstart:wend if wend != 0 else None])

    return np.asarray(aligned)


# Per-trace pre-processing:
# 1. z-score normalization
def pre_process(trace, norm):
    if norm:
        mu = np.average(trace)
        std = np.std(trace)
        if std != 0:
            trace = (trace - mu) / std
    return trace

# Smart loading of the traces from files
# 1. Discard empty traces (errors occurred during collection)
# 1. Apply pre-processing techniques
# 2. Keep all the traces in a batch or average them (if they were collected with
#    the keep-all option.
def generic_load(data_path,name,number,wstart=0,wend=0, average=True,
        norm=False, norm2=False, mimo=""):
    """
    Function that loads plainext, key(s), and (raw) traces.
    """

    if mimo != "":
        trace_name = name + "_" + mimo
    else:
        trace_name = name

    if number == 0:
        number = count_traces(data_path, trace_name)

    p = load_all(path.join(data_path, 'pt_%s.txt' % name), number)
    k = load_all(path.join(data_path, 'key_%s.txt' % name), number)
    fixed_key = len(k) == 1
    fixed_plaintext = len(p) == 1

    plaintexts = []
    keys = []
    traces = []

    for i in range(number):
        # read average or raw traces from file
        raw_traces = np.load(
                path.join(data_path, 'avg_%s_%d.npy' % (trace_name, i))
        )

        if np.shape(raw_traces) == () or not raw_traces.any():
            # empty trace
            continue

        # one trace per row, even if there is only one (the average)
        raw_traces = np.atleast_2d(raw_traces)
        raw_traces = raw_traces[:, wstart:wend if wend != 0 else None]

        if average:
            raw_traces = [np.average(raw_traces, axis=0)]

        for trace in raw_traces:
            if not trace.any():
                continue
            traces.append(pre_process(trace, norm))
            plaintexts.append(p[0] if fixed_plaintext else p[i])
            keys.append(k[0] if fixed_key else k[i])

    traces = np.asarray(traces)

    # Apply z-score normalization on the set
    if norm2:
        mu = np.average(traces, axis=0)
        std = np.std(traces, axis=0)
        traces = (traces - mu) / std

    return fixed_key, plaintexts, keys, traces
