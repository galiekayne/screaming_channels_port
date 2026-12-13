# Design: Port automation, SNR, plotting, and fixed key/plaintext into the port

Date: 2026-12-13
Status: Awaiting approval

## Intent and the why

`screaming_channels_port` is now the canonical repo (Python 3 + SoapySDR). The
user has several tools in their other fork (`galiekayne/Screaming-Channels`,
still Python 2 / GNU Radio) that they want replicated into the port, modernized
to Python 3 and the port's SoapySDR/CLI conventions:

1. **Trace plotting** (`plot_trace.py`)
2. **SNR comparison** (`snr_compare.py`)
3. **Automation** (`automation.py`, `automation_compare.py`) — batch
   collect+attack sweeps
4. **Fixed key / fixed plaintext** collection, suppliable both as a CLI hex
   string and from a file, for key and plaintext alike.

These support the user's real measurement workflow (power-level sweeps, SNR
analysis of CW-on vs CW-off, repeatable fixed-input captures).

## Goals

- Port all four into `screaming_channels_port` on Python 3, using the port's
  existing `load.py`, `analyze.py`, `attack.py`, `sdr.py` and config/trace
  formats.
- **Fixed key/plaintext:** `collect` accepts `--fixed-key`/`--fixed-plaintext`
  (32-char hex) **and** `--key-file`/`--plaintext-file` (path to a file holding
  16-byte hex). Precedence per value: **file > hex > random**. Add
  `fixed_plaintext` to the firmware config (backward-compatible default false);
  `fixed_key` already exists. A fixed value is sent to the device once instead
  of per trace.
- **SNR tool:** a `sc-snr` command computing per-sample SNR (Hamming-weight
  partitioned) for one or all key bytes, a waveform-SNR mode (for fixed
  key+plaintext), and optional overlay of two datasets; plotting optional.
- **Plot tool:** `plot_trace.py` under `experiments/`, overlays one or more
  `avg_*.npy` traces.
- **Automation:** a `sc-automate` command (and a compare variant) that sweeps
  power levels, collects via `sc-experiment`, and runs an attack grid — with the
  attack step calling the port's **`cra` / `tra_attack`** (not the absent
  pcc/pdf profile CLI). USB-reset recovery and `sudo` are Linux-only and
  guarded so the tool degrades gracefully elsewhere.
- Pure numeric/arg-building cores are factored out and unit-tested; the shipped
  attack path stays green.

## Non-goals

- Not building the pcc/pdf profile-based attack framework the other repo's
  automation referenced (user chose to adapt to `cra`/`tra`).
- Not changing the existing attacks' math or the SDR layer.
- Not firmware.
- Not a Windows port of the USB-reset/`sudo` recovery (Linux-only; guarded).

## Anti-goals

- Automation whose attack step silently fails because it calls a non-existent
  CLI.
- Breaking existing configs, traces, or the modernization's tests.
- A fixed-input mode that still randomizes, or that writes `pt_`/`key_` files
  incompatible with the attacks.

## Constraints

- Builds on `claude/wonderful-dirac-tkxayh` (the only branch with Py3 + SoapySDR);
  extends open PR #1 unless the user asks for a separate PR.
- No SDR/device/root in CI: automation's subprocess calls and USB reset are not
  executed in tests — only the argv builders and pure logic are tested.
- Fixed-input files hold one 16-byte value as hex (32 hex chars), matching the
  existing `pt_`/`key_` hex-line format.

## Approaches considered

There is essentially one sensible approach, because the user fixed the key
choices (both CLI+file for fixed input; adapt automation to `cra`/`tra`). The
remaining decisions are packaging/how, taken as my calls:

- **Packaging:** SNR and automation become package modules with console entry
  points (`sc-snr`, `sc-automate`), consistent with `sc-experiment`/`sc-attack`;
  `plot_trace.py` stays a standalone script under `experiments/` (it is trivial
  and matches the user's `python3 plot_trace.py …` habit). *(Alternative —
  everything as loose scripts — rejected: inconsistent with the port's packaged
  CLIs and harder to test.)*
- **Testability:** factor pure functions (`compute_snr`, `compute_waveform_snr`,
  fixed-input resolution, automation argv builders) out of the side-effecting
  shells (matplotlib `show`, `subprocess`, serial), and test those. *(Alternative
  — port scripts verbatim with top-level side effects — rejected: untestable and
  carries Python-2 idioms.)*

## How it gets built (decided)

- **Fixed key/plaintext** (`reproduce.py`): add `fixed_plaintext` to
  `FirmwareConfig` (with `setdefault`), add the four CLI options to `collect`,
  and a helper `resolve_fixed_value(hex_opt, file_opt) -> bytes|None` applying
  file>hex precedence and validating 32-hex/16-byte. When a value is fixed, the
  plaintext/key list holds one entry and it is sent to the device once; the
  `pt_`/`key_` files are written as today.
- **SNR** (`screamingchannels/snr_compare.py`, entry `sc-snr`): keep the pure
  `compute_snr`, `compute_waveform_snr`, and a known-key correlation helper;
  package-relative import of `load`; click CLI mirroring the other repo's
  options (`--data-path`, `--data-path2`, `--all-bytes`, `--num-traces`,
  `--start-point`, `--end-point`, labels); plotting behind the CLI.
- **Plot** (`experiments/plot_trace.py`): Python 3 script; factor
  `traces_for_plot(files) -> list[(label, ndarray)]` for testing; `plt.show()`
  in `__main__`.
- **Automation** (`screamingchannels/automation.py`, entry `sc-automate`;
  plus `automation_compare.py`): keep the configurable-at-top style, but build
  the attack command for the port's CLI — default `cra`
  (`sc-attack --data-path=DIR --num-traces=N [window] cra`), with `tra_attack
  <template>` selectable. `automation_compare` compares `cra` vs `tra_attack` on
  identical traces (the analogue of the old pcc/pdf compare; the `tra` side needs
  a template dir, else it runs `cra` only and says so). Factor
  `build_collect_cmd(...)` and `build_attack_cmd(...)`; guard `sudo` and the
  sysfs USB reset to Linux + root, no-op with a warning otherwise.
- **Packaging:** add `sc-snr` and `sc-automate` entry points to `pyproject.toml`.

## What's left to the builder

- Exact `sc-snr` option names/defaults where the other repo is silent — mirror
  it, pick sensible defaults.
- Whether `automation_compare` without a template runs `cra` twice with
  different windows or just once — builder's call; keep it honest (no fake
  second result).
- Test fixtures: synthetic traces for SNR (reuse the attack tests' leaky-trace
  generator pattern).
