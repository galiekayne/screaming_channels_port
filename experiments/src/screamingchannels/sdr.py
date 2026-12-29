#!/usr/bin/env python3
"""
Cross-platform SDR capture layer for Screaming Channels.

This module replaces the old GNU Radio / gr-osmosdr capture graph with a thin
abstraction over SoapySDR, the vendor-neutral SDR API. SoapySDR supports the
HackRF (including the HackRF Pro), the BladeRF, the PlutoSDR and the USRP family
through a single interface, and it works on Windows (via conda-forge),
Linux and macOS.

Importing this module never requires SoapySDR to be installed: the attacks and
the file-replay source work without it. Only live capture (SoapySource) needs
SoapySDR, and it raises SDRUnavailableError with install guidance when it is
missing.
"""

import logging
import shutil
import threading

import numpy as np

try:
    import SoapySDR
    from SoapySDR import (SOAPY_SDR_RX, SOAPY_SDR_CF32, SOAPY_SDR_OVERFLOW,
                          SOAPY_SDR_TIMEOUT)
except ImportError:  # SoapySDR is optional; see module docstring.
    SoapySDR = None
    SOAPY_SDR_RX = None
    SOAPY_SDR_CF32 = None
    SOAPY_SDR_OVERFLOW = -4
    SOAPY_SDR_TIMEOUT = -1

l = logging.getLogger("reproduce")


_SOAPY_INSTALL_HINT = (
    "SoapySDR is not installed; live SDR capture needs it. The easiest way on "
    "Windows, Linux and macOS is conda: 'conda install -c conda-forge soapysdr "
    "soapysdr-module-hackrf' (or -bladerf, -plutosdr, -uhd). Attacks and "
    "--radio=file replay work without SoapySDR."
)

# Friendly radio name -> SoapySDR driver key.
_DRIVER_MAP = {
    "HackRF": "hackrf",
    "bladeRF": "bladerf",
    "PlutoSDR": "plutosdr",
    "USRP": "uhd",
    "USRP_mini": "uhd",
    "USRP_B210": "uhd",
    "USRP_B210_MIMO": "uhd",
}


class SDRUnavailableError(RuntimeError):
    """Raised when a live SDR backend is requested but cannot be used."""


class SDRSource:
    """Base interface for a capture source writing complex64 IQ to a file."""

    def start(self):
        raise NotImplementedError

    def stop(self):
        raise NotImplementedError

    def wait(self):
        """Block until the current capture has finished writing."""
        pass

    def reset_trace(self):
        """Truncate the capture file so the next capture starts clean."""
        raise NotImplementedError

    def close(self):
        pass

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *args):
        self.stop()
        self.close()


class FileSource(SDRSource):
    """
    Hardware-free capture source that replays an existing complex64 IQ file.

    Used for `--radio=file` and for testing the pipeline without an SDR. On
    start() it copies the replay file into the capture file verbatim, so
    analyze.extract sees identical bytes.
    """

    def __init__(self, replay_file, outfile):
        self._replay_file = replay_file
        self._outfile = outfile

    def start(self):
        shutil.copyfile(self._replay_file, self._outfile)

    def stop(self):
        pass

    def reset_trace(self):
        open(self._outfile, "wb").close()


def _nearest_step(value, step, maximum):
    """Closest gain that the hardware supports (0, step, ..., maximum)."""
    return min(max(int(value / step + 0.5), 0) * step, maximum)


def hackrf_gains(gain, gain_if, gain_bb):
    """
    Translate the HackRF gains used in our config files into SoapySDR elements.

    The names come from gr-osmosdr: hackrf_gain (RF) is the front-end amplifier,
    which is either off (0) or on (14 dB); hackrf_gain_if is the LNA, in 8 dB
    steps; hackrf_gain_bb is the VGA, in 2 dB steps. Like gr-osmosdr, use the
    closest supported value (the driver alone would round down).
    """
    return {
        "AMP": _nearest_step(gain, 14, 14),
        "LNA": _nearest_step(gain_if, 8, 40),
        "VGA": _nearest_step(gain_bb, 2, 62),
    }


class SoapySource(SDRSource):
    """
    Live capture source built on SoapySDR.

    Streams CF32 samples from the device in a background thread and writes them
    as complex64 to the capture file, one file per channel. The gains are either
    a number (overall gain) or a dictionary (gain of each element).
    """

    # Number of samples per read.
    _CHUNK = 65536
    # How long to wait for the first samples, in seconds.
    _START_TIMEOUT = 5

    def __init__(self, driver, frequency, sampling_rate, outfiles, gains=40,
                 bandwidth=None, antenna=None, device_args=None):
        if SoapySDR is None:
            raise SDRUnavailableError(_SOAPY_INSTALL_HINT)

        self._outfiles = outfiles
        self._channels = list(range(len(outfiles)))
        self._stop_event = threading.Event()
        self._streaming = threading.Event()
        self._thread = None
        self._error = None
        self._stream = None

        args = dict(device_args or {})
        args["driver"] = driver
        try:
            self._device = SoapySDR.Device(args)
        except RuntimeError as e:
            raise SDRUnavailableError(
                "Cannot open the radio (%s): %s. Check that it is connected and "
                "that 'SoapySDRUtil --find' lists it."
                % (", ".join("%s=%s" % a for a in args.items()), e)) from e

        for channel in self._channels:
            self._configure(channel, frequency, sampling_rate, gains, bandwidth,
                            antenna)
        self._stream = self._device.setupStream(
            SOAPY_SDR_RX, SOAPY_SDR_CF32, self._channels)

        # Do not append to what is left of a previous experiment.
        self.reset_trace()

    def _configure(self, channel, frequency, sampling_rate, gains, bandwidth,
                   antenna):
        device = self._device
        device.setSampleRate(SOAPY_SDR_RX, channel, sampling_rate)
        device.setFrequency(SOAPY_SDR_RX, channel, frequency)
        if antenna is not None:
            device.setAntenna(SOAPY_SDR_RX, channel, antenna)
        if bandwidth is not None:
            device.setBandwidth(SOAPY_SDR_RX, channel, bandwidth)

        # Automatic gain control would distort the amplitude, i.e., the leak.
        if device.hasGainMode(SOAPY_SDR_RX, channel):
            device.setGainMode(SOAPY_SDR_RX, channel, False)
        if isinstance(gains, dict):
            for element, value in gains.items():
                device.setGain(SOAPY_SDR_RX, channel, element, value)
        else:
            device.setGain(SOAPY_SDR_RX, channel, gains)

    def _run(self):
        buffers = [np.zeros(self._CHUNK, dtype=np.complex64)
                   for _ in self._channels]
        files = []
        try:
            files = [open(name, "ab") for name in self._outfiles]
            self._device.activateStream(self._stream)
            try:
                while not self._stop_event.is_set():
                    ret = self._device.readStream(self._stream, buffers,
                                                  self._CHUNK).ret
                    if ret > 0:
                        for f, buff in zip(files, buffers):
                            buff[:ret].tofile(f)
                        self._streaming.set()
                    elif ret == SOAPY_SDR_OVERFLOW:
                        l.warning("Overflow: the computer is too slow for this "
                                  "sampling rate, samples were lost")
                    elif ret not in (0, SOAPY_SDR_TIMEOUT):
                        raise RuntimeError("SoapySDR read error %d" % ret)
            finally:
                self._device.deactivateStream(self._stream)
        except Exception as e:  # reported by start() or wait()
            self._error = e
        finally:
            for f in files:
                f.close()
            self._streaming.set()

    def _check(self):
        if self._error is not None:
            error, self._error = self._error, None
            raise RuntimeError("SDR capture failed: %s" % error) from error

    def start(self):
        """Start capturing; return once the samples are actually flowing."""
        self._stop_event.clear()
        self._streaming.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        started = self._streaming.wait(self._START_TIMEOUT)
        if not started:
            self.stop()
            self.wait()
            raise RuntimeError("The radio is not sending any samples")
        if self._error is not None:
            self.wait()

    def stop(self):
        self._stop_event.set()

    def wait(self):
        if self._thread is not None:
            self._thread.join()
            self._thread = None
        self._check()

    def reset_trace(self):
        for name in self._outfiles:
            open(name, "wb").close()

    def close(self):
        self.stop()
        try:
            self.wait()
        finally:
            if self._stream is not None:
                self._device.closeStream(self._stream)
                self._stream = None


def make_source(radio, frequency, sampling_rate, outfile, radio_address=None,
                gains=40, bandwidth=None, replay_file=None):
    """
    Build an SDRSource for the given radio name.

    radio is a name in _DRIVER_MAP (live, via SoapySDR) or "file" (replay of
    replay_file). radio_address is only used for the radios that need one.
    """
    if radio == "file":
        if not replay_file:
            raise ValueError("radio='file' requires a replay file")
        return FileSource(replay_file, outfile)

    if radio not in _DRIVER_MAP:
        raise ValueError("Unsupported radio type: %r" % (radio,))
    driver = _DRIVER_MAP[radio]

    outfiles = [outfile]
    antenna = None
    device_args = {}
    if radio == "USRP_B210_MIMO":
        outfiles.append(outfile + "_2")
        antenna = "RX2"
        default_bandwidth = sampling_rate / 2
    elif driver == "uhd":
        antenna = "TX/RX"
        default_bandwidth = None    # chosen by UHD
    else:
        default_bandwidth = 3e6

    # Only the network USRP has an address, the others are on USB.
    if radio == "USRP" and radio_address:
        device_args["addr"] = radio_address
    # The default address is for the USRP, a PlutoSDR one has a prefix.
    if radio == "PlutoSDR" and (radio_address or "").startswith(("ip:", "usb:")):
        device_args["uri"] = radio_address

    return SoapySource(driver, frequency, sampling_rate, outfiles, gains=gains,
                       bandwidth=bandwidth or default_bandwidth,
                       antenna=antenna, device_args=device_args)
