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

## Fixed key / fixed plaintext collection

`collect` can hold the AES key and/or the plaintext fixed across a run — useful
for repeatable captures, waveform SNR, and template building. Each value can be
given inline as 32 hex chars or read from a file (one 16-byte value as 32 hex
chars). Precedence per value is **file > hex > random**, and supplying either a
hex value or a file makes that value fixed regardless of the config flags:

```
sc-experiment --radio=file --replay-file=capture.cf32 collect \
    --fixed-key=000102030405060708090a0b0c0d0e0f \
    --plaintext-file=pt.hex \
    config/example_collection_plot.json OUTDIR
```

You can also set `fixed_key` / `fixed_plaintext` to `true` in the config's
`firmware` section to fix a value that is randomized once. When a value is
fixed, a single entry is written to `pt_`/`key_` and sent to the device once.

## SNR comparison (`sc-snr`)

`sc-snr` computes per-sample SNR (Hamming-weight partitioned on the first S-box
output) and known-key correlation, and can overlay two datasets (e.g. CW-off vs
CW-on). A waveform-SNR mode (mean²/variance) is meant for fixed key + fixed
plaintext captures.

```
sc-snr --data-path TRACES/ --all-bytes
sc-snr --data-path baseline/ --data-path2 cw_on/ --label1 "No CW" --label2 "CW On"
sc-snr --data-path fixed/ --waveform
```

Run `sc-snr --help` for the full option list.

## Plotting traces (`plot_trace.py`)

`plot_trace.py` overlays the magnitude of one or more `avg_*.npy` traces:

```
python3 plot_trace.py OUTDIR/avg__0.npy OUTDIR/avg__1.npy
```

## Automation (`sc-automate`)

`sc-automate` sweeps TX power levels, collects with `sc-experiment`, and runs an
attack grid with **this port's own attacks** — `cra` by default, or
`tra_attack` with `--algo=tra --template-dir=…`. (The old fork's `pcc`/`pdf`
profile attacks do not exist here.) `automation_compare` runs `cra` and, when a
template is supplied, `tra_attack` over the same traces for comparison.

```
sc-automate --device=/dev/ttyACM0 --radio=USRP_mini --power-levels=3 --config-file=config/collect.json
```

The TX power control, the `sudo` prefix and the sysfs USB-reset recovery are
**Linux + root only**; elsewhere they are skipped with a warning (run the
collect/attack steps with elevated privileges manually). Run `sc-automate --help`
for options.

## Firmware

The target firmware (nRF52832) is unchanged; see the `../firmware` directory.
The tooling speaks the same serial API as before.

A full example command: `sc-experiment cw_with_regswitch --plot`.
