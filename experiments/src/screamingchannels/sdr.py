#!/usr/bin/env python3
"""
Cross-platform SDR capture layer for Screaming Channels.

This module replaces the old GNU Radio / gr-osmosdr capture graph with a thin
abstraction over SoapySDR, the vendor-neutral SDR API. SoapySDR supports the
HackRF (including the HackRF Pro), the BladeRF and the USRP family through a
single interface, and it works on Windows (via the PothosSDR bundle),
Linux and macOS.

Importing this module never requires SoapySDR to be installed: the attacks and
the file-replay source work without it. Only live capture (SoapySource) needs
SoapySDR, and it raises SDRUnavailableError with install guidance when it is
missing.
"""

import shutil
import threading

import numpy as np

try:
    import SoapySDR
    from SoapySDR import SOAPY_SDR_RX, SOAPY_SDR_CF32
except ImportError:  # SoapySDR is optional; see module docstring.
    SoapySDR = None
    SOAPY_SDR_RX = None
    SOAPY_SDR_CF32 = None


_SOAPY_INSTALL_HINT = (
    "SoapySDR is not installed. Live SDR capture needs it. On Windows install "
    "the PothosSDR bundle (https://github.com/pothosware/PothosSDR); on Linux "
    "install soapysdr-tools and the driver module for your radio "
    "(soapysdr-module-hackrf / -bladerf / -uhd). Attacks and --radio=file "
    "replay work without SoapySDR."
)

# Friendly radio name -> SoapySDR driver key.
_DRIVER_MAP = {
    "HackRF": "hackrf",
    "bladeRF": "bladerf",
    "USRP": "uhd",
    "USRP_mini": "uhd",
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


class SoapySource(SDRSource):
    """
    Live capture source built on SoapySDR.

    Streams CF32 samples from the device in a background thread and appends them
    as complex64 to the capture file, mirroring the start()/stop()/wait()
    lifecycle the old GNU Radio top block provided.
    """

    def __init__(self, driver, frequency, sampling_rate, outfile,
                 config=None, channel=0):
        if SoapySDR is None:
            raise SDRUnavailableError(_SOAPY_INSTALL_HINT)

        config = config or {}
        self._outfile = outfile
        self._channel = channel
        self._stop_event = threading.Event()
        self._thread = None

        args = dict(config.get("device_args", {}))
        args["driver"] = driver
        # USRP network address, carried over from the old --radio-address option.
        if driver == "uhd" and config.get("radio_address"):
            args["addr"] = config["radio_address"]

        self._device = SoapySDR.Device(args)
        self._device.setSampleRate(SOAPY_SDR_RX, channel, sampling_rate)
        self._device.setFrequency(SOAPY_SDR_RX, channel, frequency)

        bandwidth = config.get("bandwidth", 3e6)
        try:
            self._device.setBandwidth(SOAPY_SDR_RX, channel, bandwidth)
        except Exception:
            pass  # not all drivers expose bandwidth

        # The USRP has multiple RX ports; the old UHD path used TX/RX, and the
        # SoapySDR default (RX2) would capture from the wrong port.
        if driver == "uhd":
            try:
                self._device.setAntenna(SOAPY_SDR_RX, channel,
                                        config.get("antenna", "TX/RX"))
            except Exception:
                pass

        self._apply_gains(driver, config, channel)

    # Per-driver default gains, seeded from the values the old osmosdr path used
    # (HackRF if_gain=44 / bb_gain=40, i.e. high LNA + VGA with the amp off).
    _DEFAULT_ELEMENT_GAINS = {
        "hackrf": {"LNA": 40, "VGA": 40, "AMP": 0},
    }
    _DEFAULT_OVERALL_GAIN = {"hackrf": 40, "bladerf": 40, "uhd": 40}

    def _apply_gains(self, driver, config, channel):
        self._device.setGainMode(SOAPY_SDR_RX, channel, False)

        # Explicit per-element gains, e.g. {"LNA": 32, "VGA": 40, "AMP": 0}.
        gains = config.get("gains")
        if gains:
            for element, value in gains.items():
                self._device.setGain(SOAPY_SDR_RX, channel, element, value)
            return

        # Explicit single overall gain.
        if "gain" in config:
            self._device.setGain(SOAPY_SDR_RX, channel, config["gain"])
            return

        # Per-driver defaults: per-element where we know them (HackRF), else a
        # single overall gain.
        element_defaults = self._DEFAULT_ELEMENT_GAINS.get(driver)
        if element_defaults:
            for element, value in element_defaults.items():
                self._device.setGain(SOAPY_SDR_RX, channel, element, value)
        else:
            overall = self._DEFAULT_OVERALL_GAIN.get(driver, 40)
            self._device.setGain(SOAPY_SDR_RX, channel, overall)

    def _run(self):
        stream = self._device.setupStream(SOAPY_SDR_RX, SOAPY_SDR_CF32,
                                          [self._channel])
        self._device.activateStream(stream)
        buff = np.zeros(4096, dtype=np.complex64)
        try:
            with open(self._outfile, "ab") as f:
                while not self._stop_event.is_set():
                    sr = self._device.readStream(stream, [buff], len(buff))
                    n = sr.ret
                    if n > 0:
                        buff[:n].tofile(f)
        finally:
            self._device.deactivateStream(stream)
            self._device.closeStream(stream)

    def start(self):
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()

    def wait(self):
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def reset_trace(self):
        open(self._outfile, "wb").close()

    def close(self):
        self.stop()
        self.wait()


def make_source(radio, frequency, sampling_rate, outfile, config=None):
    """
    Build an SDRSource for the given radio name.

    radio is one of "HackRF", "bladeRF", "USRP", "USRP_mini" (live, via
    SoapySDR) or "file" (replay, requires config["replay_file"]).
    """
    config = config or {}

    if radio == "file":
        replay_file = config.get("replay_file")
        if not replay_file:
            raise ValueError("radio='file' requires config['replay_file']")
        return FileSource(replay_file, outfile)

    driver = _DRIVER_MAP.get(radio)
    if driver is None:
        raise ValueError("Unsupported radio type: %r" % (radio,))

    return SoapySource(driver, frequency, sampling_rate, outfile, config)
