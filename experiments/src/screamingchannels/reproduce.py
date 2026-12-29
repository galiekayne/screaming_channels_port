#!/usr/bin/env python3
"""
Collect screaming-channel traces and reproduce our experiments (sc-experiment).
"""

import click
import collections
import enum
import json
import logging
import os
from os import path, system
import subprocess
import sys
import tempfile
import time

import numpy as np
import serial
import serial.tools.list_ports

from . import analyze
from .sdr import SDRUnavailableError, hackrf_gains, make_source

logging.basicConfig()
l = logging.getLogger('reproduce')

Radio = enum.Enum("Radio", "USRP USRP_mini USRP_B210 USRP_B210_MIMO HackRF bladeRF PlutoSDR file")
FirmwareMode = collections.namedtuple(
    "FirmwareMode",
    [
        "mode_command",         # command for entering the test mode
        "repetition_command",   # command for triggering repeated execution (or None)
        "action_command",       # command for starting (single or repeated) action
        "have_keys",            # whether the test mode works with keys
    ])


# These are the firmware modes we support; they can be selected with the "mode"
# key in the "firmware" section of the config file.
TINY_AES_MODE = FirmwareMode(
    have_keys=True, mode_command='n', repetition_command='n', action_command='r')
HW_CRYPTO_MODE = FirmwareMode(
    have_keys=True, mode_command='u', repetition_command='n', action_command='r')
HW_CRYPTO_KEYGEN_MODE = FirmwareMode(
    have_keys=True, mode_command='u', repetition_command='n', action_command='r')
HW_CRYPTO_ECB_MODE = FirmwareMode(
    have_keys=True, mode_command='U', repetition_command='n', action_command='r')
MASK_AES_MODE = FirmwareMode(
    have_keys=True, mode_command='w', repetition_command='n', action_command='r')
MASK_AES_MODE_SLOW = FirmwareMode(
    have_keys=True, mode_command='w', repetition_command=None, action_command='e')
TINY_AES_MODE_SLOW = FirmwareMode(
    have_keys=True, mode_command='n', repetition_command=None, action_command='e')
HW_CRYPTO_MODE_SLOW = FirmwareMode(
    have_keys=True, mode_command='u', repetition_command=None, action_command='e')
POWER_ANALYSIS_MODE = FirmwareMode(
    have_keys=False, mode_command='v', repetition_command=None, action_command='s')


# The config file's "firmware" section.
FirmwareConfig = collections.namedtuple(
    "FirmwareConfig",
    [
        # Algorithm to attack: tinyaes[_slow], hwcrypto[_slow], power; slow
        # modes use individual serial commands to trigger.
        "mode",
        # True to use a fixed key or False to vary it for each point.
        "fixed_key",
        # True to use a fixed plaintext or False to vary it for each point.
        "fixed_plaintext",
        # Fixed vs Fixed mode: alternate between two fixed p,k pairs
        # which show large distance according to the leak model
        "fixed_vs_fixed",
        # True to modulate data or False to use just the carrier.
        "modulate",

        # Mode-specific options

        # True to disable radio (conventional attack mode). Defaults at false
        # for compatibility
        "conventional",
        # If a masked version of AES is used, this decides which mode
        "mask_mode",
        # The sleep time between individual encryptions in slow mode collections
        "slow_mode_sleep_time",
    ])


# The config file's "collection" section.
CollectionConfig = collections.namedtuple(
    "CollectionConfig",
    [
        # Frequency to tune to, in Hz.
        "target_freq",
        # Sampling rate, in Hz.
        "sampling_rate",
        # How many different plaintext/key combinations to record.
        "num_points",
        # How many traces to use.
        "num_traces_per_point",
        # Multiplier to account for traces dropped due to signal processing
        "traces_per_point_multiplier",
        # Lower cut-off frequency of the band-pass filter.
        "bandpass_lower",
        # Upper cut-off frequency of the band-pass filter.
        "bandpass_upper",
        # Cut-off frequency of the low-pass filter.
        "lowpass_freq",
        # How much to drop at the start of the trace, in seconds.
        "drop_start",
        # How much to include before the trigger, in seconds.
        "trigger_offset",
        # True for triggering on a rising edge, False otherwise.
        "trigger_rising",
        # Length of the signal portion to keep, in seconds, starting at
        # trigger - trigger_offset.
        "signal_length",
        # Name of the template to load, or None.
        "template_name",
        # Traces with a lower correlation will be discarded.
        "min_correlation",
        # HackRF front-end amplifier (AMP): 0 is off, 14 is on.
        "hackrf_gain",
        # HackRF baseband gain (VGA), 0 to 62 dB in steps of 2.
        "hackrf_gain_bb",
        # HackRF IF gain (LNA), 0 to 40 dB in steps of 8.
        "hackrf_gain_if",
        # Gain.
        "plutosdr_gain",
        # Gain
        "usrp_gain",
        # Gain (not in the original configs, which did not set it).
        "bladerf_gain",
        # Keep all the traces of each point, instead of their average.
        "keep_all",
        # Channel transmitted by the target, in MHz above 2400 MHz.
        "channel"
    ])


# Defaults for the options that were added over time, so that all the existing
# configuration files keep working.
FIRMWARE_DEFAULTS = {
    "conventional": False,
    "mask_mode": 0,
    "slow_mode_sleep_time": 0.001,
    "fixed_vs_fixed": False,
    "fixed_plaintext": False,
}
COLLECTION_DEFAULTS = {
    "traces_per_point_multiplier": 1.2,
    "hackrf_gain": 0,
    "hackrf_gain_bb": 44,
    "hackrf_gain_if": 40,
    "plutosdr_gain": 64,
    "usrp_gain": 40,
    "bladerf_gain": 40,
    "keep_all": False,
    "channel": 0,
}

FIRMWARE_MODES = {
    "tinyaes": TINY_AES_MODE,
    "tinyaes_slow": TINY_AES_MODE_SLOW,
    "maskaes": MASK_AES_MODE,
    "maskaes_slow": MASK_AES_MODE_SLOW,
    "hwcrypto": HW_CRYPTO_MODE,
    "hwcrypto_keygen": HW_CRYPTO_KEYGEN_MODE,
    "hwcrypto_ecb": HW_CRYPTO_ECB_MODE,
    "hwcrypto_slow": HW_CRYPTO_MODE_SLOW,
    "power": POWER_ANALYSIS_MODE,
}


def load_config(config):
    """
    Parse a JSON configuration file into (FirmwareConfig, CollectionConfig).
    """
    def section(name, cls, defaults):
        try:
            values = dict(defaults, **cfg_dict[name])
        except KeyError:
            raise click.UsageError("The config file has no '%s' section" % name)
        unknown = sorted(set(values) - set(cls._fields))
        missing = sorted(set(cls._fields) - set(values))
        if unknown or missing:
            raise click.UsageError(
                "Problem in the '%s' section of the config file. Unknown: %s. "
                "Missing: %s." % (name, ", ".join(unknown) or "none",
                                  ", ".join(missing) or "none"))
        return cls(**values)

    try:
        cfg_dict = json.load(config)
    except ValueError as e:
        raise click.UsageError("The config file is not valid JSON: %s" % e)

    firmware_config = section("firmware", FirmwareConfig, FIRMWARE_DEFAULTS)
    if firmware_config.mode not in FIRMWARE_MODES:
        raise click.UsageError("Unsupported firmware mode '%s'. Choose from: %s"
                               % (firmware_config.mode, ", ".join(FIRMWARE_MODES)))
    collection_config = section("collection", CollectionConfig, COLLECTION_DEFAULTS)
    template = collection_config.template_name
    if template and not path.isfile(template):
        raise click.UsageError(
            "Template %s not found; the path is relative to the current "
            "directory (%s)." % (template, os.getcwd()))
    return firmware_config, collection_config


# Global settings, for simplicity
DEVICE = None
BAUD = None
OUTFILE = None
RADIO = None
RADIO_ADDRESS = None
REPLAY_FILE = None
GAIN = None
BANDWIDTH = None
COMMUNICATE_SLOW = None
YKUSH_PORT = None


class EnumType(click.Choice):
    """Teach click how to handle enums."""
    def __init__(self, enumcls):
        self._enumcls = enumcls
        click.Choice.__init__(self, enumcls.__members__)

    def convert(self, value, param, ctx):
        value = click.Choice.convert(self, value, param, ctx)
        return self._enumcls[value]


@click.group()
@click.option("-d", "--device", default="/dev/ttyACM0", show_default=True,
              help="The serial dev path of device tested for screaming channels")
@click.option("-b", "--baudrate", default=115200, show_default=True,
              help="The baudrate of the serial device")
@click.option("-y", "--ykush-port", default=0, show_default=True,
              help="If set, use given ykush-port to power-cycle the device")
@click.option("-s", "--slowmode", is_flag=True, show_default=True,
              help=("Enables slow communication mode for targets with a small"
                    "serial rx-buffer"))
@click.option("-r", "--radio", default="USRP", type=EnumType(Radio), show_default=True,
              help="The type of SDR to use (or 'file' for hardware-free replay).")
@click.option("--radio-address", default="10.0.3.40",
              help="Address of the radio (X.X.X.X for USRP, ip:X.X.X.X or usb:X.X.X for PlutoSDR).")
@click.option("--replay-file", default=None, type=click.Path(),
              help="IQ capture file to replay when --radio=file.")
@click.option("--gain", default=None, type=float,
              help="Overall SDR RX gain in dB (overrides the gains in the config file).")
@click.option("--bandwidth", default=None, type=float,
              help="SDR RX analog bandwidth in Hz (overrides the default of each radio).")
@click.option("-l", "--loglevel", default="INFO", show_default=True,
              help="The loglevel to be used ([DEBUG|INFO|WARNING|ERROR|CRITICAL])")
@click.option("-o", "--outfile", default=path.join(tempfile.gettempdir(), "time"), type=click.Path(), show_default=True,
              help="The file to write the SDR capture to.")
def cli(device, baudrate, ykush_port, slowmode, radio, radio_address,
        replay_file, gain, bandwidth, outfile, loglevel, **kwargs):
    """
    Reproduce screaming channel experiments with vulnerable devices.

    This script assumes that the device has just been plugged in (or is in an
    equivalent state), that it is running our modified firmware, and that an SDR
    is available. It will carry out the chosen experiment, producing a trace and
    possibly other artifacts. Make sure that the "--outfile" option points to a
    file that doesn't exist or can be safely overwritten.

    Call any experiment with "--help" for details. You most likely want to use
    "collect".
    """
    global DEVICE, OUTFILE, RADIO, RADIO_ADDRESS, REPLAY_FILE, GAIN, BANDWIDTH, BAUD
    global COMMUNICATE_SLOW, YKUSH_PORT
    DEVICE = device
    BAUD = baudrate
    OUTFILE = outfile
    RADIO = radio
    RADIO_ADDRESS = radio_address
    REPLAY_FILE = replay_file
    GAIN = gain
    BANDWIDTH = bandwidth
    COMMUNICATE_SLOW = slowmode
    YKUSH_PORT = ykush_port

    l.setLevel(loglevel)


def resolve_device(requested):
    """
    Resolve the serial device path, cross-platform.

    If the requested path exists, use it. Otherwise (e.g. a POSIX default on
    Windows, where ports are named COMx), try to auto-detect a serial port. If
    none is found, return the requested path so the caller gets a clear error
    from pyserial.
    """
    if requested and os.path.exists(requested):
        return requested
    ports = list(serial.tools.list_ports.comports())
    # The names of the ports on Windows are not files.
    if requested and requested.lower() in [p.device.lower() for p in ports]:
        return requested
    if ports:
        # The target is on USB (it has a vendor id), unlike a built-in port.
        chosen = ([p for p in ports if p.vid is not None] or ports)[0].device
        l.warning("Serial device %s not found; using detected port %s", requested, chosen)
        return chosen
    return requested


def _radio_gains(collection_config=None, conventional=False):
    """
    Gains for the selected radio: from --gain, or else from the config file.
    """
    if GAIN is not None:
        return GAIN

    if collection_config is not None:
        cfg = collection_config._asdict()
    else:
        cfg = COLLECTION_DEFAULTS

    if RADIO == Radio.HackRF:
        if conventional:
            return hackrf_gains(cfg["hackrf_gain"], 25, 27)
        return hackrf_gains(cfg["hackrf_gain"], cfg["hackrf_gain_if"],
                            cfg["hackrf_gain_bb"])
    if RADIO == Radio.bladeRF:
        return cfg["bladerf_gain"]
    if RADIO == Radio.PlutoSDR:
        return cfg["plutosdr_gain"]
    return cfg["usrp_gain"]


def _make_source(frequency=2.464e9, sampling_rate=5e6, collection_config=None,
                 conventional=False):
    """Build the capture source from the global radio settings."""
    gains = _radio_gains(collection_config, conventional)
    if RADIO != Radio.file:
        l.info("Tuning %s to %.4f GHz, %.2f MS/s, gain %s", RADIO.name,
               frequency / 1e9, sampling_rate / 1e6, gains)
    try:
        return make_source(RADIO.name, frequency, sampling_rate, OUTFILE,
                           radio_address=RADIO_ADDRESS, gains=gains,
                           bandwidth=BANDWIDTH, replay_file=REPLAY_FILE)
    except (SDRUnavailableError, ValueError) as e:
        raise click.ClickException(str(e))


def _plot_outfile():
    """
    Plot the recorded data.
    """
    from matplotlib import pyplot as plt

    data = np.fromfile(OUTFILE, dtype=np.complex64)
    plt.plot(np.absolute(data))
    plt.show()


def resolve_values(what, hex_opt, file_opt, num_points):
    """
    Read the keys or plaintexts chosen by the user, if any.

    They come from a string of 32 hex characters (hex_opt) or from a file with
    one such string per line (file_opt, which wins). The result is a list with
    either one value, to be used for all the points, or num_points values, one
    for each point. It is None if the user did not choose.
    """
    if file_opt is not None:
        with open(file_opt) as f:
            lines = [line.strip() for line in f if line.strip()]
        source = "%s file %s" % (what, file_opt)
        if len(lines) != 1 and len(lines) < num_points:
            raise click.UsageError(
                "The %s has %d lines. Use one line for a fixed value, or at "
                "least num_points (%d) lines for a sequence."
                % (source, len(lines), num_points))
        lines = lines[:num_points] if len(lines) > 1 else lines
    elif hex_opt is not None:
        lines = [hex_opt.strip()]
        source = "fixed %s" % what
    else:
        return None

    values = []
    for line in lines:
        try:
            value = bytes.fromhex(line)
        except ValueError:
            raise click.UsageError("The %s is not valid hex: %r" % (source, line))
        if len(value) != 16:
            raise click.UsageError(
                "The %s must have 32 hex characters (16 bytes) per value, got %r"
                % (source, line))
        values.append(value)
    return values


def _write_hex(filename, values):
    """Write keys or plaintexts to a file, one per line."""
    with open(filename, 'w') as f:
        f.write('\n'.join(v.hex() for v in values))


def _encode_for_device(data):
    """
    Encode the given bytes in our special format (space-separated decimals).
    """
    return " ".join(str(data_byte) for data_byte in data).encode("ascii")


def _send_parameter(ser, command, param):
    """
    Send a parameter (key or plaintext) to the target device.

    The function assumes that we've already entered tiny_aes mode.
    """
    command_line = command.encode("ascii") + _encode_for_device(param) + b'\r\n'
    l.debug('Sending command:  %s\n', command_line)
    if not COMMUNICATE_SLOW:
        ser.write(command_line)
    else:
        for p in command_line.split(b' '):
            ser.write(p + b' ')
            time.sleep(.05)

    # Quick and dirty fix
    # Error: on the pca10040 the UART sometimes hangs for unknown reasons
    # Fix: wait for a timeout and then just skip to the next trace to collect
    l.debug('Waiting check\n')
    x = ser.readline()
    if len(x) == 0:
        l.warning("nothing received on timeout, skipping this trace")
        return
    check = bytes(int(word) for word in x.split())
    if check != param:
        print("ERROR\n%s\n%s" % (_encode_for_device(param),
                                 _encode_for_device(check)))
        ser.write(b'q')
        sys.exit(1)
    l.debug('Check done\n')


def _send_key(ser, key):
    _send_parameter(ser, 'k', key)


def _send_plaintext(ser, plaintext):
    _send_parameter(ser, 'p', plaintext)


def _send_init(ser, init):
    _send_parameter(ser, 'i', init)


def save_raw(capture_file, target_path, index, name):
    data = np.fromfile(capture_file, dtype=np.complex64)
    np.save(path.join(target_path, "raw_%s_%d.npy" % (name, index)), data)


def combine_mimo(trace_1, trace_2):
    """
    Combine what two antennas received, with maximal ratio and equal gain.

    Each input is a trace, or a list of traces. Return the two averages.
    """
    def ratio(trace):
        std = np.std(trace)
        return trace * np.average(trace) / std if std != 0 else trace

    pairs = list(zip(np.atleast_2d(trace_1), np.atleast_2d(trace_2)))
    maximal_ratio = [ratio(t1) + ratio(t2) for t1, t2 in pairs]
    equal_gain = [t1 + t2 for t1, t2 in pairs]
    return np.average(maximal_ratio, axis=0), np.average(equal_gain, axis=0)


@cli.command()
@click.argument("config", type=click.File())
@click.argument("target-path", type=click.Path(exists=True, file_okay=False))
@click.option("--name", default="",
              help="Identifier for the experiment (obsolete; only for compatibility).")
@click.option("--average-out", type=click.Path(dir_okay=False),
              help="File to write the average to (i.e. the template candidate).")
@click.option("--plot/--no-plot", default=False, show_default=True,
              help="Plot the results of trace collection.")
@click.option("--max-power/--no-max-power", default=False, show_default=True,
              help="Set the output power of the device to its maximum.")
@click.option("--raw/--no-raw", default=False, show_default=True,
              help="Save the raw IQ data.")
@click.option("--fixed-key", default=None,
              help="Use this key (32 hex characters) for all the points.")
@click.option("--key-file", default=None, type=click.Path(exists=True, dir_okay=False),
              help="Read the key from a file with 32 hex characters per line: one "
                   "line for a fixed key, or one line per point (wins over --fixed-key).")
@click.option("--fixed-plaintext", default=None,
              help="Use this plaintext (32 hex characters) for all the points.")
@click.option("--plaintext-file", default=None, type=click.Path(exists=True, dir_okay=False),
              help="Read the plaintexts from a file with 32 hex characters per line: "
                   "one line for a fixed plaintext, or one line per point (wins over "
                   "--fixed-plaintext).")
def collect(config, target_path, name, average_out, plot, max_power, raw,
            fixed_key, key_file, fixed_plaintext, plaintext_file):
    """
    Collect traces for an attack.

    The config is a JSON file containing parameters for trace analysis; see the
    definitions of FirmwareConfig and CollectionConfig for descriptions of each
    parameter.
    """
    firmware_config, collection_config = load_config(config)
    firmware_mode = FIRMWARE_MODES[firmware_config.mode]

    # Signal post-processing will drop some traces when their quality is
    # insufficient, so let's collect more traces than requested to make sure
    # that we have enough in the end.
    num_traces_per_point = int(collection_config.num_traces_per_point * collection_config.traces_per_point_multiplier)

    # number of points
    num_points = int(collection_config.num_points)

    # What the user chooses on the command line wins over the config file.
    user_plaintexts = resolve_values("plaintext", fixed_plaintext, plaintext_file,
                                     num_points)
    user_keys = resolve_values("key", fixed_key, key_file, num_points)
    if firmware_config.fixed_vs_fixed and (user_plaintexts or user_keys):
        raise click.UsageError(
            "The fixed_vs_fixed mode chooses its own keys and plaintexts")
    if user_keys and not firmware_mode.have_keys:
        raise click.UsageError("Mode %s does not use a key" % firmware_config.mode)

    # Generate the plaintexts
    plaintext_is_fixed = firmware_config.fixed_plaintext
    if firmware_config.fixed_vs_fixed:
        plaintexts = [b'\x00'*16] * num_points
    elif user_plaintexts:
        plaintexts = user_plaintexts
        plaintext_is_fixed = len(user_plaintexts) == 1
    else:
        plaintexts = [os.urandom(16)
                      for _trace in range(1 if plaintext_is_fixed else num_points)]
    if plaintext_is_fixed:
        # Sent only once, but there is still one line per trace in the file.
        plaintexts = plaintexts[:1] * num_points
    _write_hex(path.join(target_path, 'pt_%s.txt' % name), plaintexts)

    # Generate the key(s)
    key_is_fixed = firmware_config.fixed_key
    if firmware_mode.have_keys:
        if firmware_config.fixed_vs_fixed:
            keys = [b'\x00'*16 if i%2==0 else b'\x30'*16 for i in range(num_points)]
        elif user_keys:
            keys = user_keys
            key_is_fixed = len(user_keys) == 1
        else:
            keys = [os.urandom(16)
                    for _key in range(1 if key_is_fixed else num_points)]
        _write_hex(path.join(target_path, 'key_%s.txt' % name), keys)

    # If requested, reset target
    if YKUSH_PORT != 0:
        l.debug('Resetting device using ykush port %d', YKUSH_PORT)
        system("ykushcmd -d %d" % YKUSH_PORT)
        system("ykushcmd -u %d" % YKUSH_PORT)
        time.sleep(3)

    num_empty = 0
    with _open_serial_port() as ser:
        if YKUSH_PORT != 0:
            print(ser.readline())

        if max_power:
            l.debug('Setting power to the maximum')
            ser.write(b'p0')
            ser.readline()
            ser.readline()

        if firmware_config.conventional:
            l.debug('Starting conventional mode, the radio is off')
        else:
            l.debug('Selecting channel')
            ser.write(b'a')
            print(ser.readline())
            ser.write(b'%02d\n' % collection_config.channel)
            print(ser.readline())
            if firmware_config.modulate:
                l.debug('Starting modulated wave')
                ser.write(b'o')     # start modulated wave
                print(ser.readline())
            else:
                l.debug('Starting continuous wave')
                ser.write(b'c')     # start continuous wave

        l.debug('Entering test mode')
        ser.write(firmware_mode.mode_command.encode("ascii"))  # enter test mode
        print(ser.readline())

        if firmware_mode.repetition_command:
            l.debug('Setting trace repitions')
            ser.write(b'n%d\r\n' % num_traces_per_point)
            print(ser.readline())

        if firmware_mode.have_keys and key_is_fixed:
            # The key never changes, so we can just set it once and for all.
            _send_key(ser, keys[0])

        if plaintext_is_fixed:
            # The plaintext never changes, so we can just set it once and for all.
            _send_plaintext(ser, plaintexts[0])

        if firmware_config.mode in ('maskaes', 'maskaes_slow'):
            l.debug('Setting masking mode to %d', firmware_config.mask_mode)
            ser.write(b'%d\r\n' % firmware_config.mask_mode)
            print(ser.readline())

        l.debug('Starting SDR capture')
        radio = _make_source(collection_config.target_freq,
                             collection_config.sampling_rate,
                             collection_config,
                             firmware_config.conventional)
        try:
            with click.progressbar(range(num_points)) as bar:
                for index in bar:
                    if firmware_mode.have_keys and not key_is_fixed:
                        _send_key(ser, keys[index])

                    if not plaintext_is_fixed:
                        if firmware_config.mode == "hwcrypto_keygen":
                            _send_init(ser, plaintexts[index])
                        else:
                            _send_plaintext(ser, plaintexts[index])

                    radio.start()
                    time.sleep(0.03)

                    if RADIO in (Radio.USRP_mini, Radio.USRP_B210, Radio.USRP_B210_MIMO):
                        time.sleep(0.08)

                    if firmware_mode.repetition_command:
                        # The test mode supports repeated actions.
                        l.debug('Start repetitions')
                        ser.write(firmware_mode.action_command.encode("ascii"))
                        ser.readline() # wait until done
                    else:
                        for _iteration in range(num_traces_per_point):
                            time.sleep(firmware_config.slow_mode_sleep_time)
                            ser.write(firmware_mode.action_command.encode("ascii")) # single action

                    time.sleep(0.09)
                    if RADIO == Radio.USRP_mini:
                        time.sleep(0.09)

                    radio.stop()
                    radio.wait()

                    trace = analyze.extract(OUTFILE, collection_config, average_out, plot)

                    def save(what, data):
                        np.save(path.join(target_path, "avg_%s_%d.npy" % (what, index)), data)

                    if RADIO == Radio.USRP_B210_MIMO:
                        trace_2 = analyze.extract(OUTFILE+"_2", collection_config, average_out, plot)
                        mr, eg = combine_mimo(trace, trace_2)
                        save(name+"_ch1", np.average(np.atleast_2d(trace), axis=0))
                        save(name+"_ch2", np.average(np.atleast_2d(trace_2), axis=0))
                        save(name+"_mr", mr)
                        save(name+"_eg", eg)
                        if raw:
                            save_raw(OUTFILE, target_path, index, name+"_ch1")
                            save_raw(OUTFILE+"_2", target_path, index, name+"_ch2")
                    else:
                        save(name, trace)
                        if raw:
                            save_raw(OUTFILE, target_path, index, name)

                    if not np.any(trace):
                        num_empty += 1
                    radio.reset_trace()
        finally:
            radio.close()
            ser.write(b'q')     # quit tiny_aes mode
            print(ser.readline())
            ser.write(b'e')     # turn off continuous wave

    if num_empty > 0:
        l.warning("%d points out of %d have no usable trace (they were saved as "
                  "zeros and the attacks will skip them)", num_empty, num_points)


@cli.command()
@click.argument("config", type=click.File())
@click.argument("target-path", type=click.Path(exists=True, file_okay=False))
@click.option("--name", default="",
              help="Identifier for the experiment (obsolete; only for compatibility).")
@click.option("--num-traces", default=500, show_default=True,
              help="How many background traces to save.")
def background(config, target_path, name, num_traces):
    """
    Capture background noise, without the target device.

    Record with the same radio settings as "collect", and cut the recording into
    traces of the same length. They can be compared with real traces, for example
    with "sc-snr --waveform".
    """
    _firmware_config, collection_config = load_config(config)
    rate = collection_config.sampling_rate
    trace_length = int(collection_config.signal_length * rate)
    drop = int(collection_config.drop_start * rate)

    radio = _make_source(collection_config.target_freq, rate, collection_config)
    with radio:
        # Some margin, the radio might be slow to start.
        time.sleep(1.5 * (drop + num_traces * trace_length) / rate)

    data = np.absolute(np.fromfile(OUTFILE, dtype=np.complex64)[drop:])
    available = len(data) // trace_length
    if available < num_traces:
        l.warning("Only enough samples for %d traces", available)
    for i in range(min(available, num_traces)):
        np.save(path.join(target_path, "avg_%s_%d.npy" % (name, i)),
                data[i*trace_length:(i+1)*trace_length])

    # There are no plaintexts and keys, but the other tools expect the files.
    _write_hex(path.join(target_path, 'pt_%s.txt' % name), [])
    _write_hex(path.join(target_path, 'key_%s.txt' % name), [])
    print("Saved %d background traces to %s" % (min(available, num_traces), target_path))


@cli.command("eddystone_unlock_collect")
@click.argument("config", type=click.File())
@click.argument("target-path", type=click.Path(exists=True, file_okay=False))
@click.option("--name", default="",
              help="Identifier for the experiment (obsolete; only for compatibility).")
@click.option("--average-out", type=click.Path(dir_okay=False),
              help="File to write the average to (i.e. the template candidate).")
@click.option("--plot/--no-plot", default=False, show_default=True,
              help="Plot the results of trace collection.")
@click.option("--mac-address", default="d4:37:ce:01:da:52", show_default=True,
              help="Bluetooth address of the beacon.")
def eddystone_unlock_collect(config, target_path, name, average_out, plot, mac_address):
    """
    Collect traces for an attack on Eddystone unlock (Linux only).

    The config is a JSON file containing parameters for trace analysis; see the
    definitions of FirmwareConfig and CollectionConfig for descriptions of each
    parameter.

    This function runs eddystone.py, which talks to the beacon over BLE, and
    synchronizes with it through ZMQ sockets.
    """
    try:
        import zmq
    except ImportError:
        raise click.ClickException(
            "This experiment needs pyzmq and gatt: pip install pyzmq gatt")

    firmware_config, collection_config = load_config(config)

    # server
    context = zmq.Context()
    socket = context.socket(zmq.REP)
    socket.bind("tcp://127.0.0.1:7777")

    # start the ble dongle
    ble = subprocess.Popen([sys.executable, "-m", "screamingchannels.eddystone",
                            mac_address])

    def receive():
        # Do not wait forever if the other process has died.
        while not socket.poll(1000):
            if ble.poll() is not None:
                raise click.ClickException("The BLE process stopped unexpectedly")
        return socket.recv()

    try:
        print(receive())

        # Simulate the legitimate user:
        # 1. Generate a random key
        # 2. Connect to the device, unlock it, and write the new key
        socket.send(b'set new key')
        new_key = receive()
        print(new_key)
        _write_hex(path.join(target_path, 'key_%s.txt' % name), [new_key])

        # The attacker:
        # 1. Connect to the device
        # 2. Read the unlock characteristic to get the challenge and trigger
        #    encryptions (with known plaintext) that you collect with the radio.
        socket.send(b'reconnect')
        print(receive())

        # number of points
        num_points = int(collection_config.num_points)

        l.debug('Starting SDR capture')
        radio = _make_source(collection_config.target_freq,
                             collection_config.sampling_rate,
                             collection_config,
                             firmware_config.conventional)
        cnt = 0
        try:
            with open(path.join(target_path, 'pt_%s.txt' % name), 'w') as f, \
                    click.progressbar(range(num_points)) as bar:
                for _index in bar:
                    radio.start()
                    time.sleep(0.01)

                    if RADIO in (Radio.USRP_B210, Radio.USRP_B210_MIMO):
                        time.sleep(0.02)

                    socket.send(b'start')
                    challenge = receive()

                    time.sleep(0.07)
                    radio.stop()
                    radio.wait()

                    trace = analyze.extract(OUTFILE, collection_config, average_out, plot)
                    radio.reset_trace()

                    if np.any(trace):
                        np.save(path.join(target_path, "avg_%s_%d.npy" % (name, cnt)), trace)
                        f.write(bytes(challenge).hex()+"\n")
                        cnt += 1
        finally:
            radio.close()

        # Disconnect and set the old default key
        socket.send(b'quit')
        receive()
        ble.wait(timeout=30)
    finally:
        if ble.poll() is None:
            ble.terminate()
        context.destroy(linger=0)


@cli.command("cw_with_regswitch")
@click.option("--plot/--no-plot", default=False, show_default=True,
              help="Whether to plot the data after recording.")
def cw_with_regswitch(plot):
    """Continuous wave with register switching.

    While producing a continuous wave at baseband, enable a timer interrupt that
    repeatedly switches a register. Then disable the interrupt, and finally shut
    down the continuous wave.

    """
    with _open_serial_port() as ser:
        with _make_source():
            time.sleep(1)
            ser.write(b'c')     # start continuous wave
            time.sleep(1)
            ser.write(b'y')     # enable timer
            time.sleep(1)
            ser.write(b'z')     # disable timer
            time.sleep(1)
            ser.write(b'e')     # disable continuous wave
            time.sleep(1)

    if plot:
        _plot_outfile()

@cli.command()
@click.option("--plot/--no-plot", default=False, show_default=True,
              help="Whether to plot the data after recording.")
def hwencryption(plot):
    """
    Hardware encryption with continuous wave.
    """
    with _open_serial_port() as ser:
        with _make_source():
            time.sleep(0.05)
            ser.write(b'c')
            time.sleep(0.05)
            ser.write(b'l')     # start hwecryption+continuous wave
            time.sleep(0.05)
            ser.write(b'e')     # end
            time.sleep(0.05)

    if plot:
        _plot_outfile()


@cli.command("create_waterfall")
@click.argument("output_file", type=click.Path(dir_okay=False, writable=True))
def create_waterfall(output_file):
    """
    Create the waterfall diagram of AES for the paper.

    The single argument is the output file; it will be overwritten.
    """
    sampling_rate = 5e6

    with _open_serial_port() as ser:
        time.sleep(0.15)
        with _make_source(2.528e9, sampling_rate):
            ser.write(b'o')     # start modulated carrier
            time.sleep(0.011)
            ser.write(b'nn15\r\nr')  # start AES
            time.sleep(0.008)

        ser.write(b'q')         # leave AES mode
        ser.write(b'e')         # stop carrier

    from matplotlib import pyplot as plt

    data = np.fromfile(OUTFILE, dtype=np.complex64)

    data = np.abs(data[22000:])
    plt.specgram(data, NFFT=512, Fs=sampling_rate/1000, noverlap=511, cmap='plasma')
    plt.xlabel('Time (ms)')
    plt.ylabel('Baseband frequency (kHz)')
    plt.savefig(output_file, bbox_inches='tight')
    plt.show()


def _open_serial_port():
    device = resolve_device(DEVICE)
    l.debug("Opening serial port %s", device)
    return serial.Serial(device, BAUD, timeout=5)


if __name__ == "__main__":
    cli()
