#!/usr/bin/env python3
"""
Compare the port's two attacks (``cra`` vs ``tra_attack``) on identical traces.

This is the analogue of the old fork's ``pcc`` vs ``pdf`` comparison, adapted to
this port's CLI. For each collected run it runs ``cra`` and, when a template
directory is configured, ``tra_attack`` over the very same traces, writing each
attack's output next to the other so they can be compared honestly. With no
template it runs ``cra`` only and says so (no fabricated second result).

The pure argv planner :func:`attack_cmds_for_run` is unit-tested; the collect
and subprocess sweep are side effects reused from :mod:`screamingchannels.automation`.
"""

import os
import subprocess
import time
from datetime import datetime

import click

from . import automation
from .automation import (
    ATTACK_TIMEOUT,
    CONFIG_FILE,
    DEVICE,
    END_POINT,
    NUM_COLLECTION_TRACES,
    POWER_LEVELS,
    RADIO,
    START_POINT,
    TRACE_COUNTS,
    _sudo_prefix,
    build_attack_cmd,
    collect_traces,
    get_available_traces,
    set_power,
)

# Compare run defaults.
DATE = datetime.now().strftime('%Y%m%d')
REUSE_TRACE_DIR = None        # set to reuse an existing collection instead of collecting
TEMPLATE_DIR = None           # set to also run tra_attack; else cra only
BASE_TRACE_DIR = '../traces/'
RESULTS_DIR = '../results/%s_compare_results/' % DATE


def apply_settings(device, radio, config_file):
    """Push the CLI collection settings into the shared automation globals.

    collect_traces / build_collect_cmd read automation's module globals, so
    without this the compare run would always collect with automation's
    hardcoded defaults regardless of the CLI options.
    """
    automation.DEVICE = device
    automation.RADIO = radio
    automation.CONFIG_FILE = config_file


def compare_folders(power_level):
    """Build (and create) this compare run's own collection/results dirs.

    Unlike automation.create_folders, results land under the compare RESULTS_DIR
    so the "results in ..." message points at the directory actually written.
    """
    collection_dir = '%s%s_compare_TX_%s_%dTraces/' % (
        BASE_TRACE_DIR, DATE, power_level, NUM_COLLECTION_TRACES)
    results_subdir = '%s%s/' % (RESULTS_DIR, power_level)
    os.makedirs(collection_dir, exist_ok=True)
    os.makedirs(results_subdir, exist_ok=True)
    return collection_dir, results_subdir


def attack_cmds_for_run(data_path, num_traces, start_point, end_point,
                        template_dir=None):
    """Plan the attack commands for one trace set.

    Always includes a ``cra`` command; adds a ``tra_attack`` command only when
    ``template_dir`` is given. Returns a list of argv lists (no sudo).
    """
    cmds = [build_attack_cmd(data_path, num_traces, start_point, end_point,
                             algo="cra")]
    if template_dir:
        cmds.append(build_attack_cmd(data_path, num_traces, start_point, end_point,
                                     algo="tra", template_dir=template_dir))
    return cmds


def _run_one(cmd, result_file):
    print("  Running: %s -> %s" % (" ".join(cmd), result_file))
    with open(result_file, 'w') as f:
        try:
            subprocess.run(_sudo_prefix() + cmd, stdout=f, stderr=f, timeout=ATTACK_TIMEOUT)
        except subprocess.TimeoutExpired:
            print("  TIMEOUT: %s" % " ".join(cmd))


def run_compare(power_level, collection_dir, results_subdir, template_dir=None):
    """Run cra (and tra_attack if a template is given) over the same traces."""
    available = get_available_traces(collection_dir)
    if template_dir is None:
        print("  No template dir: running cra only for %s (no tra comparison)." % power_level)
    for num_traces in TRACE_COUNTS:
        if num_traces > available:
            print("Skipping %d - only %d traces available" % (num_traces, available))
            continue
        cmds = attack_cmds_for_run(collection_dir, num_traces,
                                   START_POINT, END_POINT, template_dir=template_dir)
        for cmd in cmds:
            algo = cmd[-1] if cmd[-1] == "cra" else "tra"
            result_file = os.path.join(
                results_subdir,
                'compare_%s_%s_%dtraces.txt' % (algo, power_level, num_traces))
            _run_one(cmd, result_file)


@click.command()
@click.option("--device", default=DEVICE, show_default=True)
@click.option("--radio", default=RADIO, show_default=True)
@click.option("--config-file", default=CONFIG_FILE, show_default=True)
@click.option("--template-dir", default=TEMPLATE_DIR,
              help="Template dir to also run tra_attack; omit to compare nothing (cra only).")
@click.option("--reuse-trace-dir", default=REUSE_TRACE_DIR,
              help="Reuse an existing collection directory instead of collecting.")
@click.option("--power-levels", default=",".join(POWER_LEVELS), show_default=True)
def main(device, radio, config_file, template_dir, reuse_trace_dir, power_levels):
    """Collect once per power level, then attack with cra and (optionally) tra."""
    apply_settings(device, radio, config_file)
    os.makedirs(RESULTS_DIR, exist_ok=True)
    levels = [p for p in power_levels.split(",") if p]

    for power_level in levels:
        print("\n%s\nComparing attacks at power %s\n%s" % ('#' * 50, power_level, '#' * 50))
        if reuse_trace_dir:
            collection_dir = reuse_trace_dir
            results_subdir = os.path.join(RESULTS_DIR, power_level) + '/'
            os.makedirs(results_subdir, exist_ok=True)
        else:
            collection_dir, results_subdir = compare_folders(power_level)
            set_power(device, power_level)
            time.sleep(2)
            collect_traces(power_level, collection_dir)
        run_compare(power_level, collection_dir, results_subdir, template_dir=template_dir)

    print("\n%s\nComparison complete! Results in %s\n%s" % ('=' * 50, RESULTS_DIR, '=' * 50))


if __name__ == '__main__':
    main()
