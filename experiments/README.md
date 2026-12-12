# Experiments with BLE Nano 2 #

This directory contains scripts to collect traces and run the attacks. The
laptop-side tooling runs on **Python 3** and uses **SoapySDR** for radio
capture (replacing the old Python 2 / GNU Radio stack), so it works on
**Windows, Linux and macOS** and drives the HackRF (including the HackRF Pro),
the BladeRF and the USRP family through one interface.

## Install

From this `experiments/src` directory:

```
pip install -e .
```

This installs the `sc-experiment` (collection) and `sc-attack` (attacks)
commands. After installation, run `sc-experiment --help` and `sc-attack --help`
for usage information. (In editable installs the scripts might not be on your
`PATH`; on Linux that is typically `~/.local/bin`.)

### SoapySDR (only needed for live capture)

`sc-attack` and the `--radio=file` replay mode work with no SDR installed. To
capture from a real radio you need SoapySDR plus the driver module for your
device. SoapySDR is a native module, so it is installed outside pip:

- **Windows:** install the [PothosSDR bundle](https://github.com/pothosware/PothosSDR),
  which ships SoapySDR and the HackRF / BladeRF / USRP driver modules prebuilt.
- **Linux:** install `soapysdr-tools` and the driver module(s) for your radio,
  e.g. `soapysdr-module-hackrf`, `soapysdr-module-bladerf`,
  `soapysdr-module-uhd`.
- **macOS:** `brew install soapysdr` and the relevant `soapy*` modules.

Check that your radio is visible with `SoapySDRUtil --find`.

## Hardware-free replay

You can exercise the whole collection pipeline without a radio by replaying a
previously recorded IQ capture (interleaved `complex64`):

```
sc-experiment --radio=file --replay-file=/path/to/capture.cf32 \
    --device=/dev/ttyACM0 collect config/example_collection_plot.json OUTDIR
```

## Radios

Select the radio with `--radio`: `HackRF`, `bladeRF`, `USRP`, `USRP_mini`, or
`file` for replay. The HackRF Pro and BladeRF are driven through SoapySDR. For a
networked USRP, pass its address with `--radio-address`.

## Firmware

The target firmware (nRF52832) is unchanged; see the `../firmware` directory.
The tooling speaks the same serial API as before.

A full example command: `sc-experiment cw_with_regswitch --plot`.
