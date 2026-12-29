# Experiments

This directory contains scripts to collect traces and run the attacks.

The code on the laptop runs on **Python 3** and uses **SoapySDR** to control the
radio. It works on **Windows, Linux and macOS** with the HackRF (also the HackRF
Pro), the bladeRF, the USRP family, and the PlutoSDR. The firmware on the target
is the original one, and existing configurations, profiles, and traces still work.

| Command | What it does |
| --- | --- |
| `sc-experiment` | Collect traces (`collect`), and other experiments |
| `sc-attack` | Build profiles (`profile`) and attack (`attack`, `cra`, `tra_create`, `tra_attack`) |
| `sc-compare` | Compare profiles |
| `sc-snr` | Compute and compare the SNR of traces |
| `sc-automate` | Collect and attack unattended, for many runs and power levels |
| `sc-automate-compare` | The same, comparing attack algorithms on identical traces |
| `plot_trace.py` | Plot one or more traces |

All of them have `--help`. For a walkthrough, see the
[step-by-step guide](../docs/RUNNING.md).

## Install

### With conda (recommended, the only easy way on Windows)

Install [Miniforge](https://conda-forge.org/download/), open its prompt, and run
this from the `experiments` folder:

```
conda env create -f environment.yml
conda activate screaming
SoapySDRUtil --find
```

The last command should list your radio. On Windows, the HackRF and the bladeRF
might need the WinUSB driver, which you can install with
[Zadig](https://zadig.akeo.ie/). The USRP needs its firmware images: run
`uhd_images_downloader` once.

### With pip

```
cd src
pip install -e .
```

This is enough for the attacks and for replaying captures. To use a radio you
also need SoapySDR. On Debian and Ubuntu:

```
sudo apt install soapysdr-tools python3-soapysdr soapysdr-module-hackrf soapysdr-module-bladerf soapysdr-module-uhd
```

If you use a virtual environment, create it with `--system-site-packages`,
otherwise it does not see `python3-soapysdr`.

### Key enumeration (optional)

With `--bruteforce`, `sc-attack` looks for the remaining bits of the key using
[python_hel](https://github.com/giocamurati/python_hel), which works also with
Python 3. It has to be compiled; the [instructions](../docs/README.md#Native) are
for Linux. Without it, the attacks run and print their results, but the key
enumeration is skipped with a warning.

## Collecting traces

```
sc-experiment --radio=HackRF --device=/dev/ttyACM0 collect config/example_collection_plot.json OUTDIR --plot
```

On Windows the serial port is something like `--device=COM3`. If the port does not
exist, the first one that is found is used. Run the command from this folder,
because the paths of the templates in the configuration files are relative to it.

### Radio and gains

Choose the radio with `--radio`, and its gains in the `collection` section of the
configuration file:

| `--radio` | Gain (default) | Notes |
| --- | --- | --- |
| `HackRF` | `hackrf_gain` (0), `hackrf_gain_if` (40), `hackrf_gain_bb` (44) | See below |
| `USRP` | `usrp_gain` (40) | On the network, at `--radio-address` |
| `USRP_mini`, `USRP_B210` | `usrp_gain` (40) | On USB |
| `USRP_B210_MIMO` | `usrp_gain` (40) | Two antennas (ports RX2) |
| `PlutoSDR` | `plutosdr_gain` (64) | `--radio-address=ip:X.X.X.X` or `usb:X.X.X` |
| `bladeRF` | `bladerf_gain` (40) | |
| `file` | | Replays `--replay-file`, no radio needed |

For the HackRF, `hackrf_gain` is the amplifier (0 is off, 14 is on),
`hackrf_gain_if` is the LNA (0 to 40 dB in steps of 8), and `hackrf_gain_bb` is the
VGA (0 to 62 dB in steps of 2). Other values are rounded to the closest step, as
gr-osmosdr did: 35 and 39 mean 32 and 40.

`sc-experiment --gain` replaces the gains of the configuration file with a single
overall gain, and `--bandwidth` changes the analog filter.

`channel` is the channel on which the target transmits (2400 MHz + `channel`).
`target_freq` is where the radio listens, so change them together.

### Choosing keys and plaintexts

By default they are random, and `fixed_key` and `fixed_plaintext` in the
configuration file say whether they change for each point. You can choose them on
the command line, which wins over the configuration file:

```
sc-experiment ... collect --fixed-key=000102030405060708090a0b0c0d0e0f --plaintext-file=plaintexts.txt CONFIG OUTDIR
```

| Option | Value |
| --- | --- |
| `--fixed-key`, `--fixed-plaintext` | 32 hex characters |
| `--key-file`, `--plaintext-file` | File with 32 hex characters per line |

A file with one line gives a fixed value. A file with more lines gives a sequence,
one line per point, so it needs at least `num_points` lines. The `pt_.txt` and
`key_.txt` of a previous collection can be used to repeat it with the same inputs.

### Without hardware

`--radio=file --replay-file=capture.cf32` replays a recording (interleaved
complex64) for every point. The target is still needed on the serial port.

`sc-experiment ... background CONFIG OUTDIR` does the opposite: it records the
background noise without a target, to compare it with real traces.

## Attacking

Build a profile with a variable key, then use it on traces with a fixed key:

```
sc-attack --norm --data-path PROFILE_TRACES --start-point 0 --end-point 500 --num-traces 5000 profile PROFILE_DIR --variable p_xor_k --pois-algo r
sc-attack --norm --data-path ATTACK_TRACES --start-point 0 --end-point 500 --num-traces 1000 --bruteforce attack PROFILE_DIR --variable p_xor_k --attack-algo pcc
```

`--attack-algo` is `pcc` (profiled correlation) or `pdf` (template attack).

## SNR and plots

```
sc-snr --data-path TRACES --all-bytes
sc-snr --data-path BASELINE --data-path2 OTHER --label1 "No CW" --label2 "CW" --all-bytes
sc-snr --data-path TRACES --waveform
python plot_trace.py OUTDIR/avg__0.npy OUTDIR/avg__1.npy
```

`--waveform` is the consistency of the traces (mean²/variance), for traces with
both key and plaintext fixed. `--save plot.png` writes to a file.

## Unattended experiments

```
sc-automate --config-file config/my_attack.json --profile-dir profile/my_profile --num-runs 10 --power-levels 3 --trace-counts 1000,2000,5000
```

For each run and power level, it sets the power of the target, collects the traces
(`num_points` in the configuration file), and attacks them. Traces, logs, and
results go to `../traces` and `../results`. `sc-automate-compare` has the same
options, but it does all the collections first and then attacks each of them with
both `pcc` and `pdf`. With `--reuse-trace-dir` they attack existing traces.

It does not overwrite existing traces: to repeat an experiment on the same day,
choose another `--label`. If a collection fails, its partial traces are discarded
and it is repeated once.

On Linux, if you are not root, the tools run with `sudo` (see `--no-sudo`). If the
target stops answering, it is reset through the USB port: this works only on Linux
and as root, otherwise you have to replug it.

## Differences from the original Python 2 version

The attacks give the same results as the original, except for rounding; the tests
in `src/tests` check it. These problems of the original were fixed:

- `--num-traces 0` and `--end-point 0` mean "all", as documented.
- `attack --pois-algo` mixed up `--num-pois` and `--k-fold`.
- Traces collected with `keep_all` could not be loaded.
- Points without any trace no longer require a template, and the attacks skip them.
- A trace that alignment moves over the end of the capture is skipped, instead of
  discarding the whole point.

`pdf`, `cra`, and `tra_attack` are also much faster.

## Tests

```
cd src
pip install -e .[dev]
pytest
```
