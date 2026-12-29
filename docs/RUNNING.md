# Running the experiments, step by step

A short path from an empty computer to a recovered AES key, on Linux or Windows.
It follows the same order as the
[Screaming Channels site](https://eurecom-s3.github.io/screaming_channels/#Reproduce),
which has more background on each step, the hardware, and the papers.

1. [How to type the commands](#how-to-type-the-commands)
1. [Install](#install)
1. [Firmware](#firmware)
1. [Try the attack without hardware](#try-the-attack-without-hardware)
1. [Talk to the target (minicom)](#talk-to-the-target-minicom)
1. [The simplest experiment](#the-simplest-experiment)
1. [Collect a first trace](#collect-a-first-trace)
1. [Collect the two sets of traces](#collect-the-two-sets-of-traces)
1. [Profile and attack](#profile-and-attack)
1. [SNR, plots, and automation](#snr-plots-and-automation)
1. [When something goes wrong](#when-something-goes-wrong)

***Note:*** the target transmits. Follow your local regulations, keep the power
low, or connect the target to the radio with a cable and attenuators.

## How to type the commands

The `sc-*` commands are **the same on Linux and Windows**, with the same options.
Only these things change:

| | Linux | Windows |
| --- | --- | --- |
| Where to type | Any terminal | PowerShell, opened as described below |
| Serial port | `--device=/dev/ttyACM0` | `--device=COM3` (your number will differ) |
| Terminal for the target | `minicom` or `miniterm` | `miniterm` or PuTTY |
| Continue a command on the next line | `\` | `` ` `` (or keep it on one line) |

On Windows:

1. Open **Miniforge Prompt** from the Start menu.
1. Type `conda activate screaming` (after the [installation](#install)).
1. Type `powershell`. Now `ls`, `cp`, `mkdir`, `cd`, and paths with `/` work as they
   do on Linux, so you can copy the commands of this page as they are.

All the commands below are run **from the `experiments` folder**, because the
configuration files refer to the templates with a path relative to it. They use
`--radio=HackRF` and `/dev/ttyACM0`: replace them with your radio (`bladeRF`,
`USRP`, `USRP_mini`, `USRP_B210`, `PlutoSDR`) and your port.

To find the port of the target, on both systems:

```
python -m serial.tools.list_ports -v
```

## Install

Install [Git](https://git-scm.com/downloads) and
[Miniforge](https://conda-forge.org/download/). Then, in a terminal (Linux) or in the
Miniforge Prompt (Windows):

```
git clone -b master https://github.com/galiekayne/screaming_channels_port
cd screaming_channels_port/experiments
conda env create -f environment.yml
conda activate screaming
```

Repeat only `conda activate screaming` each time you open a new terminal.

Check that the tools and the radio are found:

```
sc-experiment --help
SoapySDRUtil --find
```

If the radio is not listed:

- **Windows:** the HackRF and the bladeRF may need the WinUSB driver, installed
  with [Zadig](https://zadig.akeo.ie/).
- **Linux:** try once with `sudo`. If that works you only lack the permission: install
  the udev rules of your radio (e.g., `sudo apt install hackrf`) and replug it.
- **USRP:** run `uhd_images_downloader` once.

The serial port needs a permission or a driver too:

- **Linux:** `sudo usermod -aG dialout $USER`, then log out and in again.
- **Windows:** the PCA10040 needs the
  [SEGGER J-Link software](https://www.segger.com/downloads/jlink/), which includes
  the driver of its serial port.

To install without conda, see [experiments/README.md](../experiments/README.md).

## Firmware

Skip this if your target already runs our firmware. It has not changed, so you do not
need to flash it again.

Compile it on Linux as described on the
[site](https://eurecom-s3.github.io/screaming_channels/#Firmware). To flash it, plug in
the board, which appears as a USB drive (`JLINK` for the PCA10040, `DAPLINK` for the
BLE Nano v2), and copy `_build/nrf52832_xxaa.hex` to that drive. This works on Windows
too.

## Try the attack without hardware

This checks the installation, and shows what a good result looks like. Download the
[small sample set](https://drive.google.com/drive/folders/1bJniDXOroLrWUvazbE5jFU0ETFYVx0Av?usp=sharing)
(56 MB), put it in the `experiments` folder, and extract it:

```
mkdir samples
mv sample_traces.tar.gz samples
cd samples
tar xvzf sample_traces.tar.gz
cd ..
```

Adjust the paths below if your copy is extracted to a different folder. First build a
profile, then attack:

```
sc-attack --plot --norm --data-path samples/hackrf_20cm/template_tx_500 --start-point 400 --end-point 700 --num-traces 5000 profile profiles/sample --pois-algo r --num-pois 2 --poi-spacing 1 --variable p_xor_k
sc-attack --norm --data-path samples/hackrf_20cm/attack_tx_500 --start-point 400 --end-point 700 --num-traces 400 attack profiles/sample --attack-algo pcc --variable p_xor_k
```

With `--plot`, close each window to continue. According to the site, this attack finds
8 bytes out of 16, and the others are among the first few guesses (`PGE` is 0 to 2).

## Talk to the target (minicom)

The target has a menu on its serial port, at **115200 baud, 8N1, no flow control**. You
do not need it to collect traces, because `sc-experiment` sends the commands itself,
but it is the quickest way to check that the target is alive, and to choose its power.

***Only one program can use the serial port.*** Quit the terminal before you run
`sc-experiment` or `sc-automate`.

### On Linux, with minicom

```
sudo apt install minicom
minicom -D /dev/ttyACM0 -b 115200
```

The keys of minicom start with **Ctrl+A**: press it, release it, and then press the
letter.

| Keys | |
| --- | --- |
| Ctrl+A, then X | Quit |
| Ctrl+A, then E | Show what you type (local echo) |
| Ctrl+A, then O | Settings |
| Ctrl+A, then Z | Help |

**If nothing happens when you type,** it is almost always the flow control: press
Ctrl+A, then O, choose *Serial port setup*, and press **F** until *Hardware Flow
Control* is *No*. Press Enter, and *Save setup as dfl* to keep it (saving needs
`sudo minicom -s`, if you do not have the permission).

### On Windows (or Linux), with miniterm

It is already installed, because it is part of pyserial:

```
python -m serial.tools.miniterm -e COM3 115200
```

`-e` shows what you type. Quit with **Ctrl+]**.

You can also use [PuTTY](https://www.putty.org/): connection type *Serial*, serial line
`COM3`, speed `115200`, and set *Connection > Serial > Flow control* to *None*.

### The menu

Press **`h`**: if the menu appears, the target works. Single letters act immediately,
without Enter. Numbers need Enter, except for the power.

| Type | What it does |
| --- | --- |
| `h` | Show the menu |
| `a`, then `00`, then Enter | Transmit on channel 00 (2400 MHz + the channel, 00 to 80) |
| `p`, then a digit | Power: `0` is +4 dBm, `1` is 0 dBm, `2` is -4 dBm, `3` is -8 dBm, ... `7` is -30 dBm |
| `s` | Show the current settings |
| `c` | Start a continuous wave |
| `o` | Start a modulated transmission (packets) |
| `e` | Stop the transmission |
| `n` | Enter the TinyAES mode |

Inside the TinyAES mode the letters have another meaning:

| Type | What it does |
| --- | --- |
| `k`, then 16 numbers, then Enter | Set the key, in decimal, separated by spaces |
| `p`, then 16 numbers, then Enter | Set the plaintext, in the same format |
| `n`, then `2000`, then Enter | Set the number of repetitions |
| `r` | Run the encryptions; it prints `Done` at the end |
| `q` | Go back to the main menu |

***Careful:*** press `q` only once. In the main menu, `q` means "start a modulated
transmission with encryption". If you are not sure of what is running, press `e`, or
press the reset button of the board.

Before you quit the terminal, leave the target in the main menu with the transmission
off: `q` if you are in the TinyAES mode, and then `e`.

## The simplest experiment

See the leak with your eyes, before collecting anything. You need a spectrum viewer:
`gqrx` on Linux, or [CubicSDR](https://cubicsdr.com/) on both systems.

1. Place the target at 10-20 cm from the antenna of the radio.
1. In the terminal of the target, type `a`, `00`, Enter, then `p`, `0`, and then `c`.
1. Tune the viewer to 2.400 GHz: you should see the carrier.
1. Tune it to **2.528 GHz** (the carrier plus twice the 64 MHz clock of the processor),
   and increase the gain. You should see a weaker copy.
1. Type `n`, then `n`, `2000`, Enter, then `r`. The signal at 2.528 GHz changes while
   the target encrypts. That is the leak.
1. Type `q` and then `e`. Close the terminal **and** the viewer, because the viewer
   keeps the radio busy.

## Collect a first trace

One point, with a plot, to check the settings:

```
mkdir ../traces
mkdir ../traces/first
sc-experiment --radio=HackRF --device=/dev/ttyACM0 collect config/example_collection_plot.json ../traces/first --plot
```

The figure shows the capture, its spectrogram, the aligned traces, and their average.
The red and green lines must enclose the beginning of each encryption, and the aligned
traces must overlap well.

If they do not, copy the configuration file and change these values:

| In the configuration file | |
| --- | --- |
| `hackrf_gain_if`, `hackrf_gain_bb`, `usrp_gain`, ... | Gain. Increase it if the signal is weak, decrease it if it is clipped |
| `channel` and `target_freq` | Where the target transmits, and where the radio listens. Change them together |
| `bandpass_lower`, `bandpass_upper` | The component of the spectrogram that is used as trigger |
| `drop_start` | Seconds to skip at the beginning |
| `trigger_offset`, `signal_length` | Move the red line, and the green line |
| `template_name` | Reference trace for the alignment, or `null` to use the first trace |

`--average-out my_template.npy` saves the average, which you can then use as
`template_name`. The power of the target is the one you chose in the terminal, or the
maximum with `--max-power` (after `collect`). The
[site](https://eurecom-s3.github.io/screaming_channels/#ConfigureTraceCollection) explains
the whole procedure with pictures.

## Collect the two sets of traces

The attack needs a **profiling set**, with variable keys, and an **attack set**, with a
fixed key. Use the same settings and the same position for both.

```
cp config/example_collection_attack.json config/my_profile.json
cp config/example_collection_attack.json config/my_attack.json
```

Edit the two files. Copy the values that you tuned in the previous step, and set:

| | `my_profile.json` | `my_attack.json` |
| --- | --- | --- |
| `fixed_key` | `false` | `true` |
| `num_points` | `5000` | `2000` |

Then collect (each command takes a long time):

```
mkdir ../traces/profile
mkdir ../traces/attack
sc-experiment --radio=HackRF --device=/dev/ttyACM0 collect config/my_profile.json ../traces/profile
sc-experiment --radio=HackRF --device=/dev/ttyACM0 collect config/my_attack.json ../traces/attack
```

Use an empty folder for each collection. A collection cannot be continued later, but
you can attack while it is still running.

By default the key and the plaintexts are random. To choose them, add one of these after
`collect`. The values are 32 hex characters:

```
--fixed-key 000102030405060708090a0b0c0d0e0f
--key-file key.txt
--fixed-plaintext 00112233445566778899aabbccddeeff
--plaintext-file plaintexts.txt
```

A file with one line is a fixed value. With more lines, each point uses the next one.
Do not fix the plaintext for an attack: it needs plaintexts that change.

## Profile and attack

```
sc-attack --plot --norm --data-path ../traces/profile profile profiles/mine --pois-algo r --variable p_xor_k
sc-attack --norm --data-path ../traces/attack attack profiles/mine --attack-algo pcc --variable p_xor_k
```

The first command plots `r`, with a clear peak for each byte where the key leaks. If there
is no peak, collect again with better settings. To ignore the rest of the trace, add
`--start-point` and `--end-point` around the peaks, **with the same values in both
commands**.

In the result, `NUMBER OF CORRECT BYTES: 16` means that the whole key was found. `PGE` is the
position of the correct value among the guesses for each byte, and 0 is the best.

More options:

- `--attack-algo pdf` uses a template attack instead of the correlation.
- `--bruteforce`, before `attack`, searches the remaining bits. It needs
  [HEL](README.md#Native), which has to be compiled on Linux. Without it, this
  step is skipped with a warning.
- `sc-attack --norm --data-path ../traces/attack cra` is the simple correlation attack, which needs
  no profile, but more traces.

Options such as `--norm`, `--data-path`, and `--num-traces` go **before** `profile` or
`attack`, the others go after. The same is true for `sc-experiment`: `--radio` and
`--device` go before `collect`.

## SNR, plots, and automation

```
sc-snr --data-path ../traces/attack --all-bytes
sc-snr --data-path ../traces/attack --data-path2 ../traces/other --label1 "Before" --label2 "After" --all-bytes
python plot_trace.py ../traces/attack/avg__0.npy ../traces/attack/avg__1.npy
```

Collect and attack 10 times, at two power levels, without supervision:

```
sc-automate --radio=HackRF --device=/dev/ttyACM0 --config-file config/my_attack.json --profile-dir profiles/mine --num-runs 10 --power-levels 0,3 --trace-counts 500,1000,2000
```

It attacks only the first 500 samples of each trace, unless you change `--end-point`. Use the
same `--start-point` and `--end-point` as in the profile. Results go to
`../results`, traces to `../traces`. `sc-automate-compare` has the same options, and
compares `pcc` with `pdf` on the same traces.

On Linux it uses `sudo` if you are not root. Add `--no-sudo` if your user can already
access the radio and the serial port.

## When something goes wrong

| What you see | What to do |
| --- | --- |
| `could not open port` or `Access is denied` | Close minicom, miniterm, or PuTTY. Check the port with `list_ports`, and the `dialout` group on Linux |
| `Cannot open the radio` | Close gqrx or CubicSDR, replug the radio, and check `SoapySDRUtil --find` |
| No menu with `h` | Wrong port, wrong speed, or flow control. Otherwise press the reset button of the board: the target might be waiting for the numbers of a key |
| The collection is stuck, or prints `nothing received on timeout` | Reset the target or replug it, and start again |
| `Warning! no trace found` | Weak signal or wrong trigger: go back to [the first trace](#collect-a-first-trace) |
| `Overflow` | Close other programs, use a USB 3 port, or decrease `sampling_rate` (the filters and the template then change too) |
| `Template ... not found` | Run the command from the `experiments` folder |
| `No trace has p_xor_k = ...` | Too few traces for the profile. Collect more, or use `--variable hw_sbox_out` in both `profile` and `attack` |
