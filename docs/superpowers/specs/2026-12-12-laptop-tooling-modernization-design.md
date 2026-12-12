# Design: Modernize the Screaming Channels laptop tooling

Date: 2026-12-12
Status: Approved (approach + scope confirmed with user; firmware out of scope)

## Intent and the why

The Screaming Channels control-laptop tooling — trace collection
(`sc-experiment`) and the correlation/template attacks (`sc-attack`) — runs on
Python 2 and GNU Radio (gr-osmosdr / UHD). That foundation is end-of-life and
Linux-centric. The user wants to keep using this attack platform on current
hardware and a current OS: run it on **Windows**, and drive **modern SDRs** —
specifically the **HackRF Pro** and **BladeRF**, which do not work with the
current stack.

The single thing blocking both Windows and the modern SDRs is the same
component: GNU Radio + gr-osmosdr. osmosdr is old enough that the HackRF Pro is
likely too new for it to enumerate, and GNU Radio on Windows is painful. The
rest of the tooling (DSP in `analyze.py`, the AES attacks in `attack.py`) is
pure NumPy/SciPy and is independent of the radio.

## Goals

- All laptop-side Python runs on **Python 3** (target 3.9+, verified on 3.13).
- Trace **capture works through a single cross-platform SDR layer** built on
  **SoapySDR**, covering HackRF (incl. Pro), BladeRF, and the legacy USRPs.
- The tool **runs on Windows** (native, via the PothosSDR bundle), and continues
  to run on Linux/macOS.
- Existing **config JSON files and the on-disk trace format stay
  backward-compatible**, so the user's current configs, templates, and recorded
  traces keep working unchanged.
- The attack path (`cra`, `tra_create`, `tra_attack`) is **covered by automated
  tests** using the traces/templates already in the repo.
- A **hardware-free file-replay SDR source** exists so the whole pipeline can be
  exercised (and tested) without a radio.

## Non-goals

- **Firmware is out of scope.** It lives on the target device (nRF52832, nRF5
  SDK 14) and is unchanged. The serial API the tooling speaks to is treated as a
  fixed contract.
- Not changing the attack *algorithms* (CRA/TRA math stays equivalent; only the
  Python is modernized).
- Not redesigning the trace file format in this pass (see "Left to the builder"
  for an optional, deferred improvement).
- Not adding new attacks, new crypto targets, or a GUI.

## Anti-goals (would make this a failure even if it "works")

- Silently changing attack results — a modernized `cra`/`tra` must recover the
  same keys from the same traces as the Python 2 version.
- Breaking the user's existing recorded traces or templates.
- A "Windows port" that in practice only runs under WSL.
- Trading the GNU Radio dependency for an equally fragile per-OS mess.

## Constraints

- **No SDR or nRF board is attached to the build/CI environment.** RF capture
  therefore cannot be verified here; it is verified by the user on their Windows
  machine with the HackRF Pro / BladeRF. The design must make this split clean:
  everything *except* live RF is testable without hardware.
- SoapySDR's Python binding is a native module not installable from PyPI on all
  platforms; it comes from PothosSDR (Windows) or system packages
  (`soapysdr-module-*` on Linux). The tool must **degrade gracefully** when it is
  absent (attacks and file-replay still work; live capture reports a clear,
  actionable error).
- Serial behavior and device paths differ across OSes (`/dev/ttyACM*`,
  `/dev/tty.usbmodem*`, `COMx`).

## Approaches considered

**A. Keep GNU Radio, just port to Python 3 / newer GNU Radio.**
Smallest conceptual change, keeps the existing block graph. Rejected: it does
not solve Windows (GNU Radio on Windows is the core pain), HackRF Pro support
still depends on gr-osmosdr recognizing the device, and it keeps a very heavy
dependency for what is ultimately "stream IQ to a file."

**B. Replace the capture layer with a thin abstraction over SoapySDR. (Chosen.)**
SoapySDR is the current cross-vendor SDR API: one interface, vendor modules for
HackRF (incl. Pro via a current SoapyHackRF), BladeRF, and USRP, with first-class
Windows support through the prebuilt PothosSDR bundle. The tooling only needs a
single RX stream to a complex-float buffer, which Soapy does directly — the full
GNU Radio runtime is unnecessary. A small internal `SDRSource` interface lets us
add a file-replay implementation for hardware-free runs and testing.
Trade-off: the user installs PothosSDR/soapysdr once, and we own a little stream
plumbing that GNU Radio used to own.

**C. Direct per-device Python libraries (pyhackrf2, bladerf, etc.).**
Most control, no Soapy dependency. Rejected: one code path per device, no single
abstraction, drops the unified USRP story, and more native-binding surface to
maintain — the opposite of consolidation.

Chosen: **B**. It is the only option that directly serves "Windows + HackRF Pro +
BladeRF" while *reducing* dependency weight, and it keeps a clean seam for
hardware-free operation.

## How it gets built (decided)

- **Language/runtime:** Python 3 (3.9+ compatible, developed/verified on 3.13).
- **SDR:** SoapySDR via a new internal `sdr` module exposing an `SDRSource`
  interface with `SoapySource` (live) and `FileSource` (replay) implementations.
  `--radio` maps a friendly name (HackRF, bladeRF, USRP, USRP_mini, file) to the
  right Soapy driver args; gains/bandwidth come from config with sensible
  per-driver defaults carried over from the old osmosdr settings.
- **Capture output:** unchanged — interleaved `complex64` IQ written to the
  capture file, so `analyze.extract` is untouched in format.
- **Packaging:** `pyproject.toml` replacing `setup.py`; same console entry points
  `sc-experiment` and `sc-attack`; SoapySDR declared as an extra/optional with
  documented install instructions, since it is not a plain pip wheel.
- **Cross-platform fixes:** serial-port default becomes auto-detect with override;
  ykush reset shelling out stays but is guarded and optional; no hard-coded POSIX
  paths in the hot path.
- **Attacks/DSP:** straight Python 3 port, behavior-preserving.
- **Docs:** README updated for the Python 3 / SoapySDR / Windows install flow;
  the Python 2 and GNU Radio instructions replaced.

## What's left to the builder

- Exact SoapySDR gain-stage mapping per driver (HackRF has LNA/VGA/amp; BladeRF
  and USRP differ). Start from the old osmosdr values (`if_gain=44`, `bb_gain=40`,
  `bandwidth=3e6`) and expose them in config; pick reasonable per-driver defaults.
- Whether to add an **optional** consolidated single-file trace format (the README
  itself flags one-file-per-trace as clunky). Deferred; if added it must be
  opt-in and must not break the existing format.
- Minimum Python floor (3.9 vs 3.10) — pick based on the syntax actually needed.
- Test fixtures: which in-repo templates/traces to drive the attack tests from.
