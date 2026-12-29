#!/usr/bin/env python3
"""
Unattended experiments: collect traces and attack them (sc-automate).

For each run and each transmission power of the target: set the power, collect
the traces with sc-experiment, and attack them with sc-attack for an increasing
number of traces. The profile must already exist (see "sc-attack profile").

automation_compare.py (sc-automate-compare) is the variant that attacks the same
traces with more than one algorithm.
"""

import dataclasses
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from typing import Optional

import click
import serial

from .load import count_traces
from .reproduce import Radio, resolve_device

POWER_LABELS = {
    '0': '+4 dBm', '1': '0 dBm', '2': '-4 dBm', '3': '-8 dBm',
    '4': '-12 dBm', '5': '-16 dBm', '6': '-20 dBm', '7': '-30 dBm',
}
ALGOS = ('pcc', 'pdf', 'cra')


@dataclasses.dataclass
class Settings:
    """Everything that can be changed in an automated experiment."""
    config_file: Optional[str]
    profile_dir: Optional[str] = None
    device: str = '/dev/ttyACM0'
    radio: str = 'USRP_mini'
    radio_address: Optional[str] = None
    algos: tuple = ('pcc',)
    variable: str = 'p_xor_k'
    num_runs: int = 10
    power_levels: tuple = ('3',)
    trace_counts: tuple = (1000, 2000, 3000, 4000, 5000)
    start_point: int = 0
    end_point: int = 500
    norm: bool = True
    bruteforce: bool = True
    fixed_key: Optional[str] = None
    key_file: Optional[str] = None
    fixed_plaintext: Optional[str] = None
    plaintext_file: Optional[str] = None
    plot: bool = False
    label: str = 'PB_' + datetime.now().strftime('%Y%m%d')
    base_trace_dir: str = '../traces'
    results_dir: str = '../results'
    reuse_trace_dir: Optional[str] = None
    collection_timeout: int = 7200      # seconds; kills a hung collection
    attack_timeout: int = 28800         # seconds
    sudo: bool = False

    def num_collection_traces(self):
        with open(self.config_file) as f:
            return int(json.load(f)['collection']['num_points'])

    def collection_dir(self, power_level, run_id):
        if self.reuse_trace_dir:
            return self.reuse_trace_dir
        return os.path.join(self.base_trace_dir, '%s_run%02d_TX_%s_%dTraces' % (
            self.label, run_id, power_level, self.num_collection_traces()))

    def results_root(self):
        return os.path.join(self.results_dir, '%s_attack_results' % self.label)

    def results_subdir(self, algo, power_level, run_id):
        parts = [self.results_root()]
        if len(self.algos) > 1:
            parts.append(algo)
        return os.path.join(*parts, 'run%02d_%s' % (run_id, power_level))


# Commands

def _tool(settings, module):
    """
    Command for one of our tools.

    Use this same Python, because sudo and Windows might not find the scripts.
    """
    prefix = ['sudo'] if settings.sudo else []
    return prefix + [sys.executable, '-m', 'screamingchannels.' + module]


def build_collect_cmd(settings, collection_dir):
    cmd = _tool(settings, 'reproduce')
    cmd += ['--radio=%s' % settings.radio, '--device=%s' % settings.device]
    if settings.radio_address:
        cmd.append('--radio-address=%s' % settings.radio_address)
    cmd.append('collect')
    if settings.plot:
        cmd.append('--plot')
    for option in ('fixed_key', 'key_file', 'fixed_plaintext', 'plaintext_file'):
        value = getattr(settings, option)
        if value:
            cmd.append('--%s=%s' % (option.replace('_', '-'), value))
    return cmd + [settings.config_file, collection_dir]


def build_attack_cmd(settings, algo, num_traces, collection_dir):
    cmd = _tool(settings, 'attack')
    if settings.norm:
        cmd.append('--norm')
    cmd += ['--data-path=%s' % collection_dir,
            '--start-point', str(settings.start_point),
            '--end-point', str(settings.end_point),
            '--num-traces=%d' % num_traces]
    if settings.bruteforce:
        cmd.append('--bruteforce')
    if algo == 'cra':
        return cmd + ['cra']
    return cmd + ['attack', settings.profile_dir,
                  '--attack-algo', algo, '--variable', settings.variable]


# Target device

def usb_reset_dut(device):
    """Reset the USB device behind the serial port, as if it were replugged.

    It uses sysfs, so it works only on Linux and as root.
    """
    if not sys.platform.startswith('linux'):
        print("  WARNING: USB reset is only possible on Linux. Replug the target.")
        return
    try:
        interface = os.path.realpath(
            '/sys/class/tty/%s/device' % os.path.basename(device))
        authorized = os.path.join(os.path.dirname(interface), 'authorized')
        print("  USB reset: toggling %s" % authorized)
        with open(authorized, 'w') as f:
            f.write('0')
        time.sleep(1)
        with open(authorized, 'w') as f:
            f.write('1')
        time.sleep(4)  # wait for re-enumeration and firmware boot
        print("  USB reset complete.")
    except OSError as e:
        print("  WARNING: USB reset failed (%s). Manual intervention may be needed." % e)


def set_power(device, power_level, retries=3):
    """Send power level command to device via serial, with USB-reset recovery.

    The firmware protocol is:
      1. Send 'p' to enter power-setting mode, read the response
      2. Send a digit '0'-'7' to select the TX power level, read the response
    """
    for attempt in range(1, retries + 1):
        try:
            with serial.Serial(resolve_device(device), 115200, timeout=2) as ser:
                ser.write(b'p')
                resp1 = ser.readline()  # consume firmware prompt before sending digit
                ser.write(power_level.encode())
                resp2 = ser.readline()  # consume firmware acknowledgement
                while ser.in_waiting:
                    ser.read(ser.in_waiting)
            if resp1 or resp2:
                print("Set power to level %s (%s)" % (power_level, POWER_LABELS[power_level]))
                print("  Device responses: %r / %r" % (resp1.strip(), resp2.strip()))
                return True
            print("  set_power attempt %d: no response from DUT (firmware wedged?)" % attempt)
        except (serial.SerialException, OSError) as e:
            print("  set_power attempt %d failed: %s" % (attempt, e))

        if attempt < retries:
            print("  Attempting USB reset to recover DUT...")
            usb_reset_dut(device)

    print("  ERROR: Failed to set power to level %s after %d attempts." % (power_level, retries))
    return False


# Steps

def run_logged(cmd, log_file, timeout):
    """Run a command, with its output in a file. Return its exit code, or None
    if it was killed because of the timeout."""
    with open(log_file, 'w') as f:
        if cmd[0] == 'sudo':
            # A normal user cannot kill a process of root, so do it inside sudo.
            # The exit code is 124, or 137 if the process ignored SIGTERM.
            cmd = ['sudo', 'timeout', '--kill-after=10', str(timeout)] + cmd[1:]
            code = subprocess.run(cmd, stdout=f, stderr=f).returncode
            return None if code in (124, 137, -9) else code
        try:
            return subprocess.run(cmd, stdout=f, stderr=f, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            return None


def remove_traces(collection_dir):
    for f in glob.glob(os.path.join(glob.escape(collection_dir), '*.npy')):
        os.remove(f)


def collect_traces(settings, power_level, collection_dir, retries=2):
    """Collect, with timeout and USB-reset recovery. Return True on success."""
    os.makedirs(collection_dir, exist_ok=True)
    log_file = os.path.join(collection_dir, 'collection_log.txt')
    print("Collecting %d traces at power %s -> %s" % (
        settings.num_collection_traces(), power_level, collection_dir))

    for attempt in range(1, retries + 1):
        # Each attempt has new keys and plaintexts: do not mix their traces.
        # (run_experiment has checked that there are no older traces here.)
        remove_traces(collection_dir)
        if set_power(settings.device, power_level):
            time.sleep(2)  # let the device settle
            code = run_logged(build_collect_cmd(settings, collection_dir),
                              log_file, settings.collection_timeout)
            if code == 0:
                print("  Collection complete.")
                return True
            print("  WARNING: collection %s (attempt %d), check %s" % (
                "timed out" if code is None else "failed", attempt, log_file))
        if attempt < retries:
            print("  Attempting USB reset to recover DUT...")
            usb_reset_dut(settings.device)

    print("  ERROR: Collection failed after %d attempts." % retries)
    return False


def summarize_attack(output):
    """The interesting part of the output of sc-attack, in one line."""
    if 'KEY FOUND' in output:
        return '*** KEY FOUND ***'
    match = re.search(r'NUMBER OF CORRECT BYTES: (\d+)', output)
    if match:
        if match.group(1) == '16':
            return '*** KEY FOUND *** (all the bytes are correct)'
        return match.group(0)
    return 'no result, check the log'


def attack_traces(settings, algo, power_level, collection_dir, results_subdir):
    """Attack with an increasing number of traces."""
    os.makedirs(results_subdir, exist_ok=True)
    available = count_traces(collection_dir)
    for num_traces in settings.trace_counts:
        if num_traces > available:
            print("  Skipping %d - only %d traces available" % (num_traces, available))
            continue
        log_file = os.path.join(results_subdir, 'attack_%s_%s_%dtraces.txt' % (
            algo, power_level, num_traces))
        code = run_logged(build_attack_cmd(settings, algo, num_traces, collection_dir),
                          log_file, settings.attack_timeout)
        if code is None:
            result = 'TIMEOUT, killed after %d s' % settings.attack_timeout
        else:
            with open(log_file, errors='replace') as f:
                result = summarize_attack(f.read())
        print("  [%s] %d traces: %s -> %s" % (algo, num_traces, result, log_file))


def run_experiment(settings, collect_first=False):
    """
    Run the whole experiment.

    With collect_first, collect the traces of all the runs before attacking any
    of them, to minimize the variation of the radio environment.
    """
    steps = [(run_id, power_level) for run_id in range(1, settings.num_runs + 1)
             for power_level in settings.power_levels]

    if not settings.reuse_trace_dir:
        for run_id, power_level in steps:
            collection_dir = settings.collection_dir(power_level, run_id)
            if count_traces(collection_dir) > 0:
                raise click.UsageError(
                    "%s already has traces. Choose another --label, or attack "
                    "them with --reuse-trace-dir." % collection_dir)

    os.makedirs(settings.results_root(), exist_ok=True)
    progress_log = os.path.join(settings.results_root(), 'progress.log')

    def progress(text):
        with open(progress_log, 'a') as f:
            f.write("%s at %s\n" % (text, datetime.now()))

    def collect(run_id, power_level):
        print("\n%s\n[COLLECT] run %d/%d, power %s" % (
            '#' * 50, run_id, settings.num_runs, power_level))
        collection_dir = settings.collection_dir(power_level, run_id)
        if settings.reuse_trace_dir:
            print("Reusing the traces in %s" % collection_dir)
            return
        ok = collect_traces(settings, power_level, collection_dir)
        progress("[collect] run%02d %s %s" % (run_id, power_level, "done" if ok else "FAILED"))

    def attack(run_id, power_level):
        for algo in settings.algos:
            print("\n[ATTACK %s] run %d/%d, power %s" % (
                algo, run_id, settings.num_runs, power_level))
            attack_traces(settings, algo, power_level,
                          settings.collection_dir(power_level, run_id),
                          settings.results_subdir(algo, power_level, run_id))
            progress("[%s] run%02d %s done" % (algo, run_id, power_level))

    if collect_first:
        for step in steps:
            collect(*step)
        for step in steps:
            attack(*step)
    else:
        for step in steps:
            collect(*step)
            attack(*step)

    print("\n%s\nAll runs complete! Results saved to: %s" % (
        '=' * 50, settings.results_root()))


# Command line

def _csv(choices=None, convert=str):
    def callback(_ctx, _param, value):
        try:
            values = tuple(convert(v.strip()) for v in value.split(',') if v.strip())
        except ValueError:
            raise click.BadParameter("expected a comma-separated list of numbers")
        for v in values:
            if choices is not None and v not in choices:
                raise click.BadParameter("%s is not one of %s" % (v, ", ".join(choices)))
        if not values:
            raise click.BadParameter("the list is empty")
        return values
    return callback


def _needs_sudo():
    """By default use sudo as a normal user on Linux, for radio and serial."""
    return (sys.platform.startswith('linux') and os.geteuid() != 0
            and shutil.which('sudo') is not None)


def experiment_options(algos, num_runs):
    """Options in common between sc-automate and sc-automate-compare."""
    path = click.Path(exists=True, dir_okay=False)
    folder = click.Path(exists=True, file_okay=False)
    options = [
        click.option("--config-file", type=path,
                     help="Configuration for sc-experiment. Its num_points is "
                          "the number of traces to collect."),
        click.option("--profile-dir", type=folder,
                     help="Profile made with 'sc-attack profile', for pcc and pdf."),
        click.option("--device", default=Settings.device, show_default=True,
                     help="Serial port of the target."),
        click.option("--radio", default=Settings.radio, show_default=True,
                     type=click.Choice([r.name for r in Radio if r != Radio.file])),
        click.option("--radio-address", help="Passed to sc-experiment."),
        click.option("--algos", default=algos, show_default=True, callback=_csv(ALGOS),
                     help="Attacks to run on each set of traces (%s)." % ", ".join(ALGOS)),
        click.option("--variable", default=Settings.variable, show_default=True,
                     help="Variable to attack with pcc and pdf."),
        click.option("--num-runs", default=num_runs, show_default=True,
                     help="Number of collections (each with a different random "
                          "key, unless you fix it)."),
        click.option("--power-levels", default=",".join(Settings.power_levels),
                     show_default=True, callback=_csv(tuple(POWER_LABELS)),
                     help="Transmission powers of the target, from 0 (+4 dBm) to 7 (-30 dBm)."),
        click.option("--trace-counts", show_default=True,
                     default=",".join(map(str, Settings.trace_counts)),
                     callback=_csv(convert=int), help="How many traces to attack with."),
        click.option("--start-point", default=Settings.start_point, show_default=True),
        click.option("--end-point", default=Settings.end_point, show_default=True),
        click.option("--norm/--no-norm", default=True, show_default=True,
                     help="Normalize the traces."),
        click.option("--bruteforce/--no-bruteforce", default=True, show_default=True,
                     help="Key enumeration, if the attack does not find the full key."),
        click.option("--fixed-key", help="Same key (32 hex characters) for all the runs."),
        click.option("--key-file", type=path, help="Read the key from a file."),
        click.option("--fixed-plaintext",
                     help="Same plaintext (32 hex characters) for all the traces."),
        click.option("--plaintext-file", type=path,
                     help="Read the plaintexts from a file, one per line."),
        click.option("--plot/--no-plot", default=False, show_default=True,
                     help="Show each point during the collection (it waits for you "
                          "to close the plot)."),
        click.option("--label", default=Settings.label, show_default=True,
                     help="Prefix of the folders for traces and results."),
        click.option("--base-trace-dir", default=Settings.base_trace_dir, show_default=True),
        click.option("--results-dir", default=Settings.results_dir, show_default=True),
        click.option("--reuse-trace-dir", type=folder,
                     help="Attack the traces in this folder instead of collecting."),
        click.option("--collection-timeout", default=Settings.collection_timeout,
                     show_default=True, help="Seconds."),
        click.option("--attack-timeout", default=Settings.attack_timeout,
                     show_default=True, help="Seconds."),
        click.option("--sudo/--no-sudo", default=None,
                     help="Run the tools with sudo [default: only on Linux, "
                          "if you are not root]."),
    ]

    def decorator(f):
        for option in reversed(options):
            f = option(f)
        return f
    return decorator


def make_settings(options):
    """Check the options before starting something that takes hours."""
    if options['sudo'] is None:
        # No need for special permissions when there is no hardware involved.
        options['sudo'] = _needs_sudo() and not options['reuse_trace_dir']
    settings = Settings(**options)
    if settings.reuse_trace_dir:
        if settings.num_runs != 1:
            print("Reusing traces: only one run")
            settings.num_runs = 1
        settings.power_levels = settings.power_levels[:1]
    elif not settings.config_file:
        raise click.UsageError("--config-file is needed to collect traces")
    if set(settings.algos) & {'pcc', 'pdf'} and not settings.profile_dir:
        raise click.UsageError("--profile-dir is needed for pcc and pdf")
    return settings


@click.command()
@experiment_options(algos="pcc", num_runs=10)
def main(**options):
    """Collect traces and attack them, for several runs and power levels."""
    run_experiment(make_settings(options))


if __name__ == '__main__':
    main()
