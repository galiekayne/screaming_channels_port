#!/usr/bin/env python3

import binascii
import click
import collections
import enum
import json
import os
from os import path, system
import serial
import serial.tools.list_ports
import sys
import time
import logging

import numpy as np

from . import analyze
from .sdr import make_source

logging.basicConfig()
l = logging.getLogger('reproduce')

Radio = enum.Enum("Radio", "USRP USRP_mini HackRF bladeRF file")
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
        # True to modulate data or False to use just the carrier.
        "modulate",

        # Mode-specific options

        # If a masked version of AES is used, this decides which mode
        "mask_mode",
        # The sleep time between individual encryptions in slow mode collections
        "slow_mode_sleep_time",
        # True to use a fixed plaintext or False to vary it for each point.
        "fixed_plaintext",
    ],
    # Backward-compatible default so configs without the key still parse.
    defaults=(False,))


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
    ])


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
              help="Address of the radio (USRP only).")
@click.option("--replay-file", default=None, type=click.Path(),
              help="IQ capture file to replay when --radio=file.")
@click.option("--gain", default=None, type=float,
              help="Overall SDR RX gain in dB (overrides the per-driver default).")
@click.option("--bandwidth", default=None, type=float,
              help="SDR RX analog bandwidth in Hz (default 3e6).")
@click.option("-l", "--loglevel", default="INFO", show_default=True,
              help="The loglevel to be used ([DEBUG|INFO|WARNING|ERROR|CRITICAL])")
@click.option("-o", "--outfile", default="/tmp/time", type=click.Path(), show_default=True,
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
    if ports:
        chosen = ports[0].device
        l.info("Serial device %s not found; using detected port %s", requested, chosen)
        return chosen
    return requested


def _make_source(frequency, sampling_rate):
    """Build the capture source from the global radio settings."""
    config = {
        "radio_address": RADIO_ADDRESS,
        "replay_file": REPLAY_FILE,
    }
    if GAIN is not None:
        config["gain"] = GAIN
    if BANDWIDTH is not None:
        config["bandwidth"] = BANDWIDTH
    return make_source(RADIO.name, frequency, sampling_rate, OUTFILE, config)


def _plot_outfile():
    """
    Plot the recorded data.
    """
    from matplotlib import pyplot as plt

    with open(OUTFILE, "rb") as f:
        data = np.fromfile(f, dtype=np.complex64)

    plt.plot(np.absolute(data))
    plt.show()


def resolve_fixed_value(hex_opt, file_opt):
    """
    Resolve a fixed 16-byte value (key or plaintext) from CLI options.

    Precedence: a file (``file_opt``, containing 32 hex chars) wins over an
    inline hex string (``hex_opt``); if neither is given, returns None (meaning
    "not fixed by the user"). Raises click.UsageError on malformed input so the
    caller never sends a silently-wrong value to the device.
    """
    if file_opt is not None:
        with open(file_opt) as f:
            text = f.read().strip()
        source = "file %s" % file_opt
    elif hex_opt is not None:
        text = hex_opt.strip()
        source = "value"
    else:
        return None

    try:
        value = bytes.fromhex(text)
    except ValueError:
        raise click.UsageError(
            "Fixed %s is not valid hex: %r" % (source, text))
    if len(value) != 16:
        raise click.UsageError(
            "Fixed %s must be 16 bytes (32 hex chars), got %d bytes."
            % (source, len(value)))
    return value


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
    l.debug('Sending command:  %s\n' % command_line)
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
        l.debug("WARNING: nothing received on timeout, skipping this trace")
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


@cli.command()
@click.argument("config", type=click.File())
@click.argument("target-path", type=click.Path(exists=True, file_okay=False))
@click.option("--name", default="",
              help="Identifier for the experiment (obsolete; only for compatibility).")
@click.option("--average-out", type=click.Path(dir_okay=False),
              help="File to write the average to (i.e. the template candidate).")
@click.option("--plot/--no-plot", default=False, show_default=True,
              help="Plot the results of trace collection.")
@click.option("--fixed-key", default=None,
              help="Fixed AES key as 32 hex chars; implies a fixed key.")
@click.option("--key-file", default=None, type=click.Path(),
              help="File holding the fixed AES key as 32 hex chars (wins over --fixed-key).")
@click.option("--fixed-plaintext", default=None,
              help="Fixed plaintext as 32 hex chars; implies a fixed plaintext.")
@click.option("--plaintext-file", default=None, type=click.Path(),
              help="File holding the fixed plaintext as 32 hex chars (wins over --fixed-plaintext).")
def collect(config, target_path, name, average_out, plot,
            fixed_key, key_file, fixed_plaintext, plaintext_file):
    """
    Collect traces for an attack.

    The config is a JSON file containing parameters for trace analysis; see the
    definitions of FirmwareConfig and CollectionConfig for descriptions of each
    parameter.
    """
    # NO-OP defaults for mode dependent config options for backwards compatibility
    cfg_dict = json.load(config)
    cfg_dict["firmware"].setdefault(u'mask_mode', 0)
    cfg_dict["firmware"].setdefault(u'slow_mode_sleep_time', 0.001)
    cfg_dict["firmware"].setdefault(u'fixed_plaintext', False)
    cfg_dict["collection"].setdefault(u'traces_per_point_multiplier', 1.2)

    collection_config = CollectionConfig(**cfg_dict["collection"])
    firmware_config = FirmwareConfig(**cfg_dict["firmware"])

    if firmware_config.mode == "tinyaes":
        firmware_mode = TINY_AES_MODE
    elif firmware_config.mode == "tinyaes_slow":
        firmware_mode = TINY_AES_MODE_SLOW
    elif firmware_config.mode == "maskaes":
        firmware_mode = MASK_AES_MODE
    elif firmware_config.mode == "maskaes_slow":
        firmware_mode = MASK_AES_MODE_SLOW
    elif firmware_config.mode == "hwcrypto":
        firmware_mode = HW_CRYPTO_MODE
    elif firmware_config.mode == "hwcrypto_slow":
        firmware_mode = HW_CRYPTO_MODE_SLOW
    elif firmware_config.mode == "power":
        firmware_mode = POWER_ANALYSIS_MODE
    else:
        raise Exception("Unsupported mode %s; this is a bug!" % firmware_config.mode)

    assert (not plot) or (collection_config.num_traces_per_point <= 200), \
        "Plotting a lot of data might lock up the computer! Consider reducing " \
        "num_traces_per_point in the configuration file or enforce limits on resource consumption..."

    # Signal post-processing will drop some traces when their quality is
    # insufficient, so let's collect more traces than requested to make sure
    # that we have enough in the end.
    num_traces_per_point = int(collection_config.num_traces_per_point * collection_config.traces_per_point_multiplier)

    # number of points
    num_points = int(collection_config.num_points)

    # Resolve user-supplied fixed values (file > hex > not supplied). Supplying
    # a value makes it fixed regardless of the config flag; the config flag
    # alone means "fixed, with a value randomized once".
    user_plaintext = resolve_fixed_value(fixed_plaintext, plaintext_file)
    user_key = resolve_fixed_value(fixed_key, key_file)
    plaintext_is_fixed = user_plaintext is not None or firmware_config.fixed_plaintext
    key_is_fixed = user_key is not None or firmware_config.fixed_key

    # Generate the plaintexts. A fixed plaintext is held constant but still
    # collected num_points times, so pt_/avg_ stay aligned and a fixed-input run
    # yields enough traces for waveform SNR; the value is only *sent* once.
    if plaintext_is_fixed:
        fixed_pt = user_plaintext if user_plaintext is not None else os.urandom(16)
        plaintexts = [fixed_pt] * num_points
    else:
        plaintexts = [os.urandom(16) for _trace in range(num_points)]
    with open(path.join(target_path, 'pt_%s.txt' % name), 'w') as f:
        f.write('\n'.join(binascii.hexlify(p).decode() for p in plaintexts))

    # Generate the key(s). A fixed key is set once, so a single line suffices
    # (the attacks read one key); a varying key is one per point.
    if firmware_mode.have_keys:
        if key_is_fixed:
            keys = [user_key if user_key is not None else os.urandom(16)]
        else:
            keys = [os.urandom(16) for _key in range(num_points)]
        with open(path.join(target_path, 'key_%s.txt' % name), 'w') as f:
            f.write('\n'.join(binascii.hexlify(k).decode() for k in keys))

    # If requested, reset target
    if YKUSH_PORT != 0:
        l.debug('Resetting device using ykush port %d' % YKUSH_PORT)
        system("ykushcmd -d %d" % YKUSH_PORT)
        system("ykushcmd -u %d" % YKUSH_PORT)
        time.sleep(3)

    with _open_serial_port() as ser:
        if YKUSH_PORT != 0:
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
            # Likewise the plaintext: send it once, not per trace.
            _send_plaintext(ser, plaintexts[0])

        if firmware_config.mode == 'maskaes' or firmware_config.mode == 'maskaes_slow':
            l.debug('Setting masking mode to %d', firmware_config.mask_mode)
            ser.write(b'%d\r\n' % firmware_config.mask_mode)
            print(ser.readline())

        l.debug('Starting SDR capture')
        radio = _make_source(collection_config.target_freq,
                             collection_config.sampling_rate)
        with click.progressbar(plaintexts) as bar:
            for index, plaintext in enumerate(bar):
                if firmware_mode.have_keys and not key_is_fixed:
                    _send_key(ser, keys[index])

                if not plaintext_is_fixed:
                    _send_plaintext(ser, plaintext)

                radio.start()
                time.sleep(0.03)
                if RADIO == Radio.USRP_mini:
                    time.sleep(0.08)

                if firmware_mode.repetition_command:
                    # The test mode supports repeated actions.
                    l.debug('Start repetitions')
                    ser.write(firmware_mode.action_command.encode("ascii"))
                    ser.readline()  # wait until done
                else:
                    for _iteration in range(num_traces_per_point):
                        time.sleep(firmware_config.slow_mode_sleep_time)
                        ser.write(firmware_mode.action_command.encode("ascii"))

                time.sleep(0.09)

                radio.stop()
                radio.wait()

                trace = analyze.extract(OUTFILE, collection_config, average_out, plot)
                np.save(os.path.join(target_path, "avg_%s_%d.npy" % (name, index)), trace)
                radio.reset_trace()

        radio.close()
        ser.write(b'q')     # quit tiny_aes mode
        print(ser.readline())
        ser.write(b'e')     # turn off continuous wave


@cli.command()
@click.option("--plot/--no-plot", default=False, show_default=True,
              help="Whether to plot the data after recording.")
def cw_with_regswitch(plot):
    """Continuous wave with register switching.

    While producing a continuous wave at baseband, enable a timer interrupt that
    repeatedly switches a register. Then disable the interrupt, and finally shut
    down the continuous wave.

    """
    with _open_serial_port() as ser:
        with _make_source(2.464e9, 5e6):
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
        with _make_source(2.464e9, 5e6):
            time.sleep(0.05)
            ser.write(b'c')
            time.sleep(0.05)
            ser.write(b'l')     # start hwecryption+continuous wave
            time.sleep(0.05)
            ser.write(b'e')     # end
            time.sleep(0.05)

    if plot:
        _plot_outfile()


@cli.command()
@click.argument("output_file", type=click.File(mode='w'))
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

    with open(OUTFILE, "rb") as f:
        data = np.fromfile(f, dtype=np.complex64)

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
