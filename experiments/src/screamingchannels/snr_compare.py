#!/usr/bin/env python3
"""
SNR comparison tool for Screaming Channels traces.

Computes and plots the Signal-to-Noise Ratio (SNR) across trace sample points,
using the Hamming weight of the first AES S-box output as the partitioning
variable.  Can overlay two datasets (e.g. CW-on vs CW-off) for visual
comparison.

Usage examples
--------------
# Single dataset SNR (one byte):
  sc-snr --data-path ../traces/run01/

# All 16 key bytes summary:
  sc-snr --data-path ../traces/run01/ --all-bytes

# Compare two datasets (e.g. baseline vs CW injection), all bytes:
  sc-snr \
      --data-path  ../traces/baseline/ \
      --data-path2 ../traces/cw_on/   \
      --label1 "No CW" --label2 "CW On" \
      --all-bytes

# Limit traces / sample window:
  sc-snr --data-path ../traces/run01/ \
      --num-traces 500 --start-point 0 --end-point 400
"""

import click
import numpy as np
import os
from matplotlib import pyplot as plt

from .load import count_traces, load_all, load_traces


# AES S-box
sbox = (
    0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
    0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
    0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
    0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
    0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
    0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
    0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
    0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
    0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
    0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
    0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
    0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
    0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
    0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
    0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
    0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16,
)


def compute_waveform_snr(traces):
    """Per-sample waveform SNR: mean²/variance across repeated identical traces.

    Works with fixed key + fixed plaintext.  Higher = more consistent signal.
    Returns snr array of shape (T,).
    """
    signal = np.mean(traces, axis=0)
    noise_var = np.var(traces, axis=0)
    snr = signal ** 2 / (noise_var + 1e-12)
    return snr


def compute_snr(traces, plaintexts, key_byte, byte_index):
    """Compute SNR per sample point using HW of S-box output as class variable.

    Parameters
    ----------
    traces : np.ndarray, shape (N, T)
    plaintexts : list of lists, each inner list is 16 bytes
    key_byte : int, the known key byte value (0-255)
    byte_index : int, which AES byte position (0-15)

    Returns
    -------
    snr : np.ndarray, shape (T,)
    """
    # Partition traces into 9 groups by Hamming weight (0..8)
    hw_groups = [[] for _ in range(9)]
    for i in range(len(traces)):
        intermediate = sbox[plaintexts[i][byte_index] ^ key_byte]
        h = bin(intermediate).count("1")
        hw_groups[h].append(traces[i])

    means = []
    variances = []
    for group in hw_groups:
        if len(group) > 1:
            g = np.array(group)
            means.append(np.mean(g, axis=0))
            variances.append(np.var(g, axis=0))

    if len(means) < 2:
        print("WARNING: fewer than 2 HW classes populated for byte %d" % byte_index)
        return np.zeros(traces.shape[1])

    signal_var = np.var(np.array(means), axis=0)
    noise_var = np.mean(np.array(variances), axis=0)

    snr = signal_var / (noise_var + 1e-12)
    return snr


def compute_known_key_correlation(traces, plaintexts, key_byte, byte_index):
    """Compute Pearson correlation between traces and HW of correct S-box output.

    Returns the absolute correlation at each sample point — this is the same
    metric the CPA attack maximises, so comparing it between datasets tells you
    which has stronger leakage.
    """
    numtraces = len(traces)
    numpoints = traces.shape[1]

    hyp = np.array([bin(sbox[plaintexts[t][byte_index] ^ key_byte]).count("1")
                     for t in range(numtraces)], dtype=np.float64)

    meanh = np.mean(hyp)
    meant = np.mean(traces, axis=0, dtype=np.float64)

    sumnum = np.zeros(numpoints)
    sumden1 = np.zeros(numpoints)
    sumden2 = np.zeros(numpoints)
    for t in range(numtraces):
        hdiff = hyp[t] - meanh
        tdiff = traces[t] - meant
        sumnum += hdiff * tdiff
        sumden1 += hdiff * hdiff
        sumden2 += tdiff * tdiff

    denom = np.sqrt(sumden1 * sumden2)
    denom[denom == 0] = 1e-12
    corr = sumnum / denom
    return np.abs(corr)


def load_dataset(data_path, num_traces, start_point, end_point, name='',
                 key_file=None):
    """
    Load traces, plaintexts, and key from a collection directory.

    Empty traces (errors during collection) are discarded.
    """
    n = num_traces if num_traces > 0 else count_traces(data_path, name)
    traces = load_traces(os.path.join(data_path, 'avg_%s' % name), n,
                         start_point, end_point)
    usable = [i for i in range(n) if traces[i].any()]
    if not usable:
        raise click.ClickException("No usable trace in %s" % data_path)
    traces = traces[usable]

    # Both files are empty for background noise.
    plaintexts = load_all(os.path.join(data_path, 'pt_%s.txt' % name))
    keys = load_all(key_file or os.path.join(data_path, 'key_%s.txt' % name))
    key = keys[0] if keys else None
    if len(plaintexts) == 1:
        plaintexts = plaintexts * n
    plaintexts = [plaintexts[i] for i in usable] if plaintexts else None
    if plaintexts and len(keys) > 1:
        # The key changes for each trace. The S-box input is plaintext ^ key, so
        # we can move the difference to the plaintext and use only the first key.
        plaintexts = [[p ^ k ^ k0 for p, k, k0 in zip(pt, keys[i], key)]
                      for i, pt in zip(usable, plaintexts)]

    print("Loaded %d traces (%d sample points) from %s" % (
        traces.shape[0], traces.shape[1], data_path))
    return traces, plaintexts, key


@click.command()
@click.option("--data-path", required=True, type=click.Path(exists=True),
              help="Directory with traces (dataset 1 / only dataset).")
@click.option("--key-file", default=None,
              help="Path to key file (default: <data-path>/key_.txt).")
@click.option("--data-path2", default=None, type=click.Path(exists=True),
              help="Directory with traces for dataset 2 (optional comparison).")
@click.option("--key-file2", default=None,
              help="Path to key file for dataset 2.")
@click.option("--label1", default="Dataset 1", help="Legend label for dataset 1.")
@click.option("--label2", default="Dataset 2", help="Legend label for dataset 2.")
@click.option("--num-traces", default=0, help="Number of traces to use (0 = all).")
@click.option("--start-point", default=0, help="First sample point index.")
@click.option("--end-point", default=0, help="Last sample point index (0 = all).")
@click.option("--byte-index", default=0, help="Which key byte to analyse (0-15).")
@click.option("--all-bytes", is_flag=True, default=False,
              help="Analyse all 16 key bytes. Produces a summary table and combined plots.")
@click.option("--name", default="", help="Experiment name identifier.")
@click.option("--save", default=None, type=click.Path(),
              help="Save plot to file instead of showing interactively.")
@click.option("--waveform", is_flag=True, default=False,
              help="Waveform SNR mode: mean²/variance per sample. "
                   "Use with fixed key+plaintext to compare raw trace quality.")
def main(data_path, key_file, data_path2, key_file2,
         label1, label2, num_traces, start_point, end_point,
         byte_index, all_bytes, name, save, waveform):
    """Compute and compare SNR and known-key correlation across trace datasets."""

    # --- Load datasets ---
    traces1, pt1, key1 = load_dataset(data_path, num_traces, start_point,
                                      end_point, name, key_file)
    traces2, pt2, key2 = None, None, None
    if data_path2:
        traces2, pt2, key2 = load_dataset(data_path2, num_traces, start_point,
                                          end_point, name, key_file2)

    if waveform:
        _run_waveform(traces1, traces2, label1, label2, save)
        return

    for path, pt, key in ((data_path, pt1, key1), (data_path2, pt2, key2)):
        if path and (not pt or not key):
            raise click.UsageError("There are no plaintexts or keys in %s, only "
                                   "--waveform is possible" % path)

    if all_bytes:
        _run_all_bytes(traces1, pt1, key1, traces2, pt2, key2,
                       label1, label2, save)
    else:
        _run_single_byte(traces1, pt1, key1, traces2, pt2, key2,
                         byte_index, label1, label2, save)


def _run_waveform(traces1, traces2, label1, label2, save):
    """Compare raw trace quality between two datasets using waveform SNR."""
    snr1 = compute_waveform_snr(traces1)
    mean1 = np.mean(snr1)
    peak1 = np.max(snr1)
    print("\n=== %s ===" % label1)
    print("  Traces:       %d" % traces1.shape[0])
    print("  Mean wf-SNR:  %.4f" % mean1)
    print("  Peak wf-SNR:  %.4f  (at sample %d)" % (peak1, np.argmax(snr1)))

    snr2 = None
    if traces2 is not None:
        snr2 = compute_waveform_snr(traces2)
        mean2 = np.mean(snr2)
        peak2 = np.max(snr2)
        print("\n=== %s ===" % label2)
        print("  Traces:       %d" % traces2.shape[0])
        print("  Mean wf-SNR:  %.4f" % mean2)
        print("  Peak wf-SNR:  %.4f  (at sample %d)" % (peak2, np.argmax(snr2)))
        print("\n=== Comparison ===")
        print("  Mean wf-SNR improvement: %.2fx" % (mean2 / max(mean1, 1e-12)))
        print("  Peak wf-SNR improvement: %.2fx" % (peak2 / max(peak1, 1e-12)))

    fig, ax = plt.subplots(figsize=(12, 5))
    ax.plot(snr1, label=label1, alpha=0.8)
    if snr2 is not None:
        ax.plot(snr2, label=label2, alpha=0.8)
    ax.set_ylabel('Waveform SNR (mean²/variance)')
    ax.set_xlabel('Sample point')
    ax.set_title('Waveform SNR — trace consistency comparison')
    ax.legend()
    ax.grid(True, alpha=0.3)
    plt.tight_layout()

    if save:
        plt.savefig(save, dpi=150, bbox_inches='tight')
        print("\nPlot saved to %s" % save)
    else:
        plt.show()


def _run_single_byte(traces1, pt1, key1, traces2, pt2, key2,
                     byte_index, label1, label2, save):
    """Original single-byte analysis."""
    snr1 = compute_snr(traces1, pt1, key1[byte_index], byte_index)
    corr1 = compute_known_key_correlation(traces1, pt1, key1[byte_index], byte_index)

    print("\n=== %s ===" % label1)
    print("  Peak SNR:         %.4f  (at sample %d)" % (np.max(snr1), np.argmax(snr1)))
    print("  Peak correlation: %.4f  (at sample %d)" % (np.max(corr1), np.argmax(corr1)))

    snr2, corr2 = None, None
    if traces2 is not None:
        snr2 = compute_snr(traces2, pt2, key2[byte_index], byte_index)
        corr2 = compute_known_key_correlation(traces2, pt2, key2[byte_index], byte_index)

        print("\n=== %s ===" % label2)
        print("  Peak SNR:         %.4f  (at sample %d)" % (np.max(snr2), np.argmax(snr2)))
        print("  Peak correlation: %.4f  (at sample %d)" % (np.max(corr2), np.argmax(corr2)))

        print("\n=== Comparison ===")
        print("  SNR improvement:  %.2fx" % (np.max(snr2) / max(np.max(snr1), 1e-12)))
        print("  Corr improvement: %.2fx" % (np.max(corr2) / max(np.max(corr1), 1e-12)))

    fig, axes = plt.subplots(2, 1, figsize=(12, 8), sharex=True)

    axes[0].plot(snr1, label=label1, alpha=0.8)
    if snr2 is not None:
        axes[0].plot(snr2, label=label2, alpha=0.8)
    axes[0].set_ylabel('SNR')
    axes[0].set_title('Signal-to-Noise Ratio (byte %d)' % byte_index)
    axes[0].legend()
    axes[0].grid(True, alpha=0.3)

    axes[1].plot(corr1, label=label1, alpha=0.8)
    if corr2 is not None:
        axes[1].plot(corr2, label=label2, alpha=0.8)
    axes[1].set_ylabel('|Correlation|')
    axes[1].set_xlabel('Sample point')
    axes[1].set_title('Known-key Correlation (byte %d)' % byte_index)
    axes[1].legend()
    axes[1].grid(True, alpha=0.3)

    plt.tight_layout()
    if save:
        plt.savefig(save, dpi=150, bbox_inches='tight')
        print("\nPlot saved to %s" % save)
    else:
        plt.show()


def _run_all_bytes(traces1, pt1, key1, traces2, pt2, key2,
                   label1, label2, save):
    """Analyse all 16 key bytes: summary table + combined plots."""
    num_points = traces1.shape[1]
    has_ds2 = traces2 is not None

    # Collect per-byte metrics
    snr_all_1 = np.zeros((16, num_points))
    corr_all_1 = np.zeros((16, num_points))
    peak_snr_1 = np.zeros(16)
    peak_corr_1 = np.zeros(16)
    peak_snr_loc_1 = np.zeros(16, dtype=int)
    peak_corr_loc_1 = np.zeros(16, dtype=int)

    if has_ds2:
        num_points2 = traces2.shape[1]
        snr_all_2 = np.zeros((16, num_points2))
        corr_all_2 = np.zeros((16, num_points2))
        peak_snr_2 = np.zeros(16)
        peak_corr_2 = np.zeros(16)
        peak_snr_loc_2 = np.zeros(16, dtype=int)
        peak_corr_loc_2 = np.zeros(16, dtype=int)

    for b in range(16):
        snr_all_1[b] = compute_snr(traces1, pt1, key1[b], b)
        corr_all_1[b] = compute_known_key_correlation(traces1, pt1, key1[b], b)
        peak_snr_1[b] = np.max(snr_all_1[b])
        peak_corr_1[b] = np.max(corr_all_1[b])
        peak_snr_loc_1[b] = np.argmax(snr_all_1[b])
        peak_corr_loc_1[b] = np.argmax(corr_all_1[b])

        if has_ds2:
            snr_all_2[b] = compute_snr(traces2, pt2, key2[b], b)
            corr_all_2[b] = compute_known_key_correlation(traces2, pt2, key2[b], b)
            peak_snr_2[b] = np.max(snr_all_2[b])
            peak_corr_2[b] = np.max(corr_all_2[b])
            peak_snr_loc_2[b] = np.argmax(snr_all_2[b])
            peak_corr_loc_2[b] = np.argmax(corr_all_2[b])

    # --- Summary table ---
    print("\n" + "=" * 80)
    print("ALL-BYTES SUMMARY")
    print("=" * 80)

    if has_ds2:
        print("\n%-6s | %-28s | %-28s | %s" % (
            "Byte", label1, label2, "Improvement"))
        print("-" * 80)
        for b in range(16):
            snr_imp = peak_snr_2[b] / max(peak_snr_1[b], 1e-12)
            corr_imp = peak_corr_2[b] / max(peak_corr_1[b], 1e-12)
            print("  %2d   | SNR %.4f @%3d  Corr %.4f | SNR %.4f @%3d  Corr %.4f | SNR %.2fx  Corr %.2fx" % (
                b,
                peak_snr_1[b], peak_snr_loc_1[b], peak_corr_1[b],
                peak_snr_2[b], peak_snr_loc_2[b], peak_corr_2[b],
                snr_imp, corr_imp))

        print("-" * 80)
        avg_snr_imp = np.mean(peak_snr_2) / max(np.mean(peak_snr_1), 1e-12)
        avg_corr_imp = np.mean(peak_corr_2) / max(np.mean(peak_corr_1), 1e-12)
        print("  AVG  | SNR %.4f       Corr %.4f | SNR %.4f       Corr %.4f | SNR %.2fx  Corr %.2fx" % (
            np.mean(peak_snr_1), np.mean(peak_corr_1),
            np.mean(peak_snr_2), np.mean(peak_corr_2),
            avg_snr_imp, avg_corr_imp))
    else:
        print("\n%-6s | %-14s | %-14s | %-10s | %-10s" % (
            "Byte", "Peak SNR", "SNR @ sample", "Peak Corr", "Corr @ sample"))
        print("-" * 70)
        for b in range(16):
            print("  %2d   | %12.4f | %12d | %9.4f | %9d" % (
                b, peak_snr_1[b], peak_snr_loc_1[b],
                peak_corr_1[b], peak_corr_loc_1[b]))
        print("-" * 70)
        print("  AVG  | %12.4f | %12s | %9.4f | %9s" % (
            np.mean(peak_snr_1), "", np.mean(peak_corr_1), ""))

    # --- Combined SNR (sum across all bytes) ---
    combined_snr_1 = np.sum(snr_all_1, axis=0)
    combined_corr_1 = np.max(corr_all_1, axis=0)  # max envelope across bytes

    if has_ds2:
        combined_snr_2 = np.sum(snr_all_2, axis=0)
        combined_corr_2 = np.max(corr_all_2, axis=0)

    # --- Plotting ---
    fig, axes = plt.subplots(3, 1, figsize=(14, 12))

    # Plot 1: Combined SNR (sum of all 16 bytes)
    axes[0].plot(combined_snr_1, label=label1, alpha=0.8)
    if has_ds2:
        axes[0].plot(combined_snr_2, label=label2, alpha=0.8)
    axes[0].set_ylabel('SNR (summed)')
    axes[0].set_title('Combined SNR across all 16 key bytes')
    axes[0].legend()
    axes[0].grid(True, alpha=0.3)

    # Plot 2: Max correlation envelope across all bytes
    axes[1].plot(combined_corr_1, label=label1, alpha=0.8)
    if has_ds2:
        axes[1].plot(combined_corr_2, label=label2, alpha=0.8)
    axes[1].set_ylabel('max |Correlation|')
    axes[1].set_title('Known-key correlation envelope (max across 16 bytes)')
    axes[1].legend()
    axes[1].grid(True, alpha=0.3)

    # Plot 3: Per-byte peak SNR bar chart
    x = np.arange(16)
    width = 0.35
    if has_ds2:
        axes[2].bar(x - width/2, peak_snr_1, width, label=label1, alpha=0.8)
        axes[2].bar(x + width/2, peak_snr_2, width, label=label2, alpha=0.8)
    else:
        axes[2].bar(x, peak_snr_1, width, label=label1, alpha=0.8)
    axes[2].set_ylabel('Peak SNR')
    axes[2].set_xlabel('Key byte index')
    axes[2].set_title('Peak SNR per key byte')
    axes[2].set_xticks(x)
    axes[2].legend()
    axes[2].grid(True, alpha=0.3, axis='y')

    plt.tight_layout()

    if save:
        plt.savefig(save, dpi=150, bbox_inches='tight')
        print("\nPlot saved to %s" % save)
    else:
        plt.show()


if __name__ == '__main__':
    main()
