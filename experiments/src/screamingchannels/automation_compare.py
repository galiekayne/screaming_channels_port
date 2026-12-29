#!/usr/bin/env python3
"""
Compare attack algorithms on identical traces (sc-automate-compare).

Phase 1 - collect all the runs back-to-back (minimises RF variation).
Phase 2 - for each run, attack with each algorithm (PCC then PDF).
"""

import click

from .automation import experiment_options, make_settings, run_experiment


@click.command()
@experiment_options(algos="pcc,pdf", num_runs=5)
def main(**options):
    """Collect all the runs, then attack each of them with several algorithms."""
    run_experiment(make_settings(options), collect_first=True)


if __name__ == '__main__':
    main()
