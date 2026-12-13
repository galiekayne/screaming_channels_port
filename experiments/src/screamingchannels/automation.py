#!/usr/bin/env python3
"""
Power-sweep automation for Screaming Channels (Python 3 / port edition).

Sweeps a set of TX power levels: for each, collects traces with
``sc-experiment`` and then runs an attack grid with ``sc-attack`` using the
port's own attacks (``cra`` by default, or ``tra_attack`` with a template).

The old fork drove ``pcc``/``pdf`` profile attacks that do not exist in this
port; this harness targets the port's CLI instead.

The argv builders (:func:`build_collect_cmd`, :func:`build_attack_cmd`) and the
trace counter (:func:`get_available_traces`) are pure and unit-tested. The
subprocess sweep, the ``sudo`` prefix and the sysfs USB reset are side effects,
guarded to Linux + root, and exercised only on real hardware.
"""

import glob
import os
import platform
import subprocess
import time
from datetime import datetime

import click

# --- Configuration (edit these for a run) ----------------------------------

NUM_RUNS = 10                 # number of runs (each a fresh random key)
POWER_LEVELS = ['3']          # firmware TX power level digits to sweep
TRACE_COUNTS = [1000, 2000, 3000, 4000, 5000]  # attack-grid trace counts

DEVICE = '/dev/ttyACM0'
RADIO = 'USRP_mini'
CONFIG_FILE = 'config/PB_profile_build_26-03-12.json'
TEMPLATE_DIR = None           # set to a template dir to run tra_attack instead of cra
ATTACK_ALGO = 'cra'           # 'cra' or 'tra'
DATE = datetime.now().strftime('%Y%m%d')
BASE_TRACE_DIR = '../traces/'
RESULTS_DIR = '../results/%s_attack_results/' % DATE
NUM_COLLECTION_TRACES = 5000
START_POINT = 0
END_POINT = 500

COLLECTION_TIMEOUT = 7200     # 2 hours; kills a hung sc-experiment collect
ATTACK_TIMEOUT = 28800        # 8 hours

POWER_LABELS = {
    '0': '+4 dBm', '1': '0 dBm', '2': '-4 dBm', '3': '-8 dBm',
    '4': '-12 dBm', '5': '-16 dBm', '6': '-20 dBm', '7': '-30 dBm',
}


# --- Pure helpers (unit-tested) ---------------------------------------------

def build_collect_cmd(radio, device, config_file, collection_dir,
                      plot=False, fixed_key=None):
    """Build the argv for a ``sc-experiment ... collect`` run (no sudo).

    ``plot`` defaults to False: an automated sweep must not pass ``--plot``, or
    collection trips the ``num_traces_per_point <= 200`` assert and blocks on a
    per-point ``plt.show()`` waiting for a human.
    """
    cmd = [
        'sc-experiment',
        '--radio=%s' % radio,
        '--device=%s' % device,
        'collect',
    ]
    if plot:
        cmd.append('--plot')
    if fixed_key is not None:
        cmd.append('--fixed-key=%s' % fixed_key)
    cmd.append(config_file)
    cmd.append(collection_dir)
    return cmd


def build_attack_cmd(data_path, num_traces, start_point, end_point,
                     algo="cra", template_dir=None):
    """Build the argv for a ``sc-attack`` run against the port's CLI (no sudo).

    ``algo="cra"`` runs the correlation attack; ``algo="tra"`` runs
    ``tra_attack`` and requires ``template_dir`` (else ValueError, so the
    harness never emits a broken command).
    """
    cmd = [
        'sc-attack',
        '--data-path=%s' % data_path,
        '--num-traces=%d' % num_traces,
        '--start-point', str(start_point),
        '--end-point', str(end_point),
    ]
    if algo == "cra":
        cmd.append('cra')
    elif algo == "tra":
        if not template_dir:
            raise ValueError("tra attack requires a template_dir")
        cmd.append('tra_attack')
        cmd.append(template_dir)
    else:
        raise ValueError("unknown attack algo %r (expected 'cra' or 'tra')" % algo)
    return cmd


def get_available_traces(collection_dir):
    """Count the ``avg_*.npy`` traces already collected in a directory."""
    return len(glob.glob(os.path.join(collection_dir, 'avg_*.npy')))


# --- Side-effecting shell (Linux + root; not unit-tested) -------------------

def _is_linux_root():
    return platform.system() == "Linux" and hasattr(os, "geteuid") and os.geteuid() == 0


def _sudo_prefix():
    """['sudo'] on Linux+root, else [] with a warning the caller can heed."""
    if _is_linux_root():
        return ['sudo']
    print("  NOTE: not Linux+root; running without sudo (elevate manually if needed).")
    return []


def usb_reset_dut(device):
    """Reset the USB device behind ``device`` via sysfs authorized toggle.

    Linux + root only (equivalent to unplugging/replugging the DUT); a no-op
    with a warning elsewhere.
    """
    if not _is_linux_root():
        print("  WARNING: USB reset requires Linux + root; skipping.")
        return
    tty_name = os.path.basename(device)
    sysfs_tty = '/sys/class/tty/%s/device' % tty_name
    try:
        usb_interface = os.path.realpath(sysfs_tty)
        usb_device_dir = os.path.dirname(usb_interface)
        authorized = os.path.join(usb_device_dir, 'authorized')
        print("  USB reset: toggling %s" % authorized)
        with open(authorized, 'w') as f:
            f.write('0')
        time.sleep(1)
        with open(authorized, 'w') as f:
            f.write('1')
        time.sleep(4)
        print("  USB reset complete.")
    except Exception as e:
        print("  WARNING: USB reset failed (%s). Manual intervention may be needed." % e)


def set_power(device, power_level, retries=3):
    """Send the TX power level to the device over serial, with USB-reset recovery."""
    import serial
    import serial.serialutil
    for attempt in range(1, retries + 1):
        try:
            with serial.Serial(device, 115200, timeout=2) as ser:
                ser.write(b'p')
                resp1 = ser.readline()
                ser.write(power_level.encode())
                resp2 = ser.readline()
                while ser.in_waiting:
                    ser.read(ser.in_waiting)
            if resp1 or resp2:
                print("Set power to level %s (%s)"
                      % (power_level, POWER_LABELS.get(power_level, '?')))
                return
            print("  set_power attempt %d: no response from DUT (firmware wedged?)" % attempt)
        except (serial.serialutil.SerialException, OSError) as e:
            print("  set_power attempt %d failed: %s" % (attempt, e))
        if attempt < retries:
            print("  Attempting USB reset to recover DUT...")
            usb_reset_dut(device)
    print("  ERROR: Failed to set power to level %s after %d attempts." % (power_level, retries))


def collect_traces(power_level, collection_dir, retries=2):
    """Run a collection with timeout and USB-reset recovery."""
    cmd = _sudo_prefix() + build_collect_cmd(RADIO, DEVICE, CONFIG_FILE, collection_dir)
    print("\n%s\nCollecting traces at power %s -> %s\n%s"
          % ('=' * 50, power_level, collection_dir, '=' * 50))
    log_file = os.path.join(collection_dir, 'collection_log.txt')
    for attempt in range(1, retries + 1):
        with open(log_file, 'w') as f:
            try:
                result = subprocess.run(cmd, stdout=f, stderr=f, timeout=COLLECTION_TIMEOUT)
            except subprocess.TimeoutExpired:
                print("  WARNING: collection timed out (attempt %d)" % attempt)
                if attempt < retries:
                    usb_reset_dut(DEVICE)
                    set_power(DEVICE, power_level)
                    time.sleep(2)
                continue
        if result.returncode != 0:
            print("  WARNING: collection may have failed (attempt %d); see %s" % (attempt, log_file))
            if attempt < retries:
                usb_reset_dut(DEVICE)
                set_power(DEVICE, power_level)
                time.sleep(2)
        else:
            print("Collection complete for %s" % power_level)
            return
    print("  ERROR: Collection failed for %s after %d attempts." % (power_level, retries))


def run_attack(power_level, num_traces, collection_dir, results_subdir):
    """Run one attack (cra or tra_attack) and record its output."""
    cmd = _sudo_prefix() + build_attack_cmd(
        collection_dir, num_traces, START_POINT, END_POINT,
        algo=ATTACK_ALGO, template_dir=TEMPLATE_DIR)
    result_file = os.path.join(results_subdir,
                               'attack_%s_%dtraces.txt' % (power_level, num_traces))
    print("  Running attack: %s | %d traces -> %s" % (power_level, num_traces, result_file))
    with open(result_file, 'w') as f:
        try:
            subprocess.run(cmd, stdout=f, stderr=f, timeout=ATTACK_TIMEOUT)
        except subprocess.TimeoutExpired:
            print("  TIMEOUT: attack at %s/%d traces killed" % (power_level, num_traces))


def run_attack_grid(power_level, collection_dir, results_subdir):
    available = get_available_traces(collection_dir)
    for num_traces in TRACE_COUNTS:
        if num_traces > available:
            print("Skipping %d - only %d traces available" % (num_traces, available))
            continue
        run_attack(power_level, num_traces, collection_dir, results_subdir)


def create_folders(power_level, run_id=None):
    if run_id is not None and NUM_RUNS > 1:
        collection_dir = '%s%s_run%02d_TX_%s_%dTraces/' % (
            BASE_TRACE_DIR, DATE, run_id, power_level, NUM_COLLECTION_TRACES)
        results_subdir = '%srun%02d_%s/' % (RESULTS_DIR, run_id, power_level)
    else:
        collection_dir = '%s%s_attack_TX_%s_%dTraces/' % (
            BASE_TRACE_DIR, DATE, power_level, NUM_COLLECTION_TRACES)
        results_subdir = '%s%s/' % (RESULTS_DIR, power_level)
    os.makedirs(collection_dir, exist_ok=True)
    os.makedirs(results_subdir, exist_ok=True)
    print("Created folders:\n  %s\n  %s" % (collection_dir, results_subdir))
    return collection_dir, results_subdir


@click.command()
@click.option("--device", default=DEVICE, show_default=True)
@click.option("--radio", default=RADIO, show_default=True)
@click.option("--config-file", default=CONFIG_FILE, show_default=True)
@click.option("--template-dir", default=TEMPLATE_DIR,
              help="Template directory for tra_attack; required with --algo=tra.")
@click.option("--algo", type=click.Choice(["cra", "tra"]), default=ATTACK_ALGO,
              show_default=True, help="Which port attack to run per grid point.")
@click.option("--num-runs", default=NUM_RUNS, show_default=True)
@click.option("--power-levels", default=",".join(POWER_LEVELS), show_default=True,
              help="Comma-separated firmware power-level digits.")
def main(device, radio, config_file, template_dir, algo, num_runs, power_levels):
    """Sweep power levels: collect traces then run the attack grid for each."""
    global DEVICE, RADIO, CONFIG_FILE, TEMPLATE_DIR, ATTACK_ALGO, NUM_RUNS, POWER_LEVELS
    DEVICE = device
    RADIO = radio
    CONFIG_FILE = config_file
    TEMPLATE_DIR = template_dir
    ATTACK_ALGO = algo
    NUM_RUNS = num_runs
    POWER_LEVELS = [p for p in power_levels.split(",") if p]

    if ATTACK_ALGO == "tra" and not TEMPLATE_DIR:
        raise click.UsageError("--algo=tra requires --template-dir")

    os.makedirs(RESULTS_DIR, exist_ok=True)
    progress_log = os.path.join(RESULTS_DIR, 'progress.log')

    for run_id in range(1, NUM_RUNS + 1):
        if NUM_RUNS > 1:
            print("\n%s\nRUN %d/%d\n%s" % ('*' * 50, run_id, NUM_RUNS, '*' * 50))
        for power_level in POWER_LEVELS:
            print("\n%s\nStarting power level: %s\n%s" % ('#' * 50, power_level, '#' * 50))
            collection_dir, results_subdir = create_folders(power_level, run_id)
            set_power(DEVICE, power_level)
            time.sleep(2)
            run_start = time.time()
            collect_traces(power_level, collection_dir)
            print("\nRunning attack grid for %s..." % power_level)
            run_attack_grid(power_level, collection_dir, results_subdir)
            run_elapsed = time.time() - run_start
            with open(progress_log, 'a') as f:
                f.write("run%02d %s completed at %s (%.0fs)\n"
                        % (run_id, power_level, datetime.now(), run_elapsed))
            print("Completed %s (run %d, %.0fs)" % (power_level, run_id, run_elapsed))

    print("\n%s\nAll runs complete! Results in %s\n%s" % ('=' * 50, RESULTS_DIR, '=' * 50))


if __name__ == '__main__':
    main()
