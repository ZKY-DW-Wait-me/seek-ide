[![IDE Build 🔥](https://github.com/kendryte/canmv_ide/actions/workflows/main.yml/badge.svg?branch=k230)](https://github.com/kendryte/canmv_ide/actions/workflows/main.yml)
[![GitHub release (latest SemVer)](https://img.shields.io/github/v/release/kendryte/canmv_ide?sort=semver)](https://github.com/kendryte/canmv_ide/releases)

# CanMV IDE K230

CanMV IDE K230 is the desktop IDE for Canaan Kendryte K230 boards. It is a
CanMV/OpenMV fork of [Qt Creator](https://github.com/qt-creator/qt-creator) 10.0.1,
with the OpenMV camera plugin adapted for K230. The IDE version is read from
`qt-creator/cmake/QtCreatorIDEBranding.cmake` (currently **4.0.9**).

> **Upstream acknowledgement:** this project is derived from
> [OpenMV IDE](https://github.com/openmv/openmv-ide) and
> [OpenMV's Qt Creator fork](https://github.com/openmv/qt-creator). The old
> `README.md` in this repository was the upstream OpenMV README. The `k230`
> branch is the CanMV K230 implementation: always use the pinned
> `qt-creator` submodule commit recorded by this repository's gitlink and in
> [`.gitmodules`](.gitmodules), not upstream OpenMV `master`.

The detailed baseline (commits, toolchain versions, artifacts, licenses and
unverified/BLOCKED items) is recorded in
[`docs/build-manifest.md`](docs/build-manifest.md).

## Repository layout

| Path | Purpose |
|---|---|
| `make.py` | Primary build and packaging driver (Windows, Linux, macOS; legacy `--rpi`). |
| `package.ps1` | Manual Windows repackaging helper that reuses an already configured build tree. |
| `qt-creator/` | Submodule `kendryte/canmv_ide_qt_creator` (Qt Creator 10.0.1 base + CanMV/OpenMV plugin). Pinned by gitlink. |
| `.github/workflows/` | CI/build matrix, stable/development releases, commit-message check, changelog categories. |
| `docs/build-manifest.md` | Build baseline, toolchain, artifacts, licenses, verification status and BLOCKED items; final post-fix build in §10. |
| `docs/fix-report.md` | Stability-fix report: findings, changes, actual commands/results, artifacts, residual risks, rollback and follow-ups. |
| `scripts/` | Unified lint/verification entry points (`lint.py`, `cpp_tests.py`, `verify.py`, suppressions). |
| `tests/` | Pure-Python offline USBDBG reference model (45 cases). **Not production C++/Qt tests.** |
| `tests/cpp/` | Production C++ Qt Test target: compiles the real transport/IO/decoder against fake transports (no hardware). |
| `LICENSE` | MIT license for this outer repository. |

The planning and review documents that govern this work (`FromGPT/CanMV_K230_IDE_调研与修复大纲.md`
and `FromGPT/DeepSeek_执行任务书.md`) live in the project workspace next to
this repository and are not tracked by this git repository.

## Baseline

| Item | Value |
|---|---|
| Outer repository | `kendryte/canmv_ide`, branch `k230`, commit `9a80ffeca788fca9dfac061d0abe3b34aab22848` |
| Submodule | `kendryte/canmv_ide_qt_creator`, gitlink `47e7d55b6916fb9abb490fe85815c3c2c242c783` |
| IDE version | `4.0.9` (from `qt-creator/cmake/QtCreatorIDEBranding.cmake`; Qt Creator base 10.0.1) |
| Baseline toolchain (Windows) | Qt 6.5.3 `mingw_64`, MinGW-w64 11.2.0, CMake 3.30.5, Ninja 1.12.1, Qt IFW 4.7 |
| Baseline build command | `python make.py --no-sign-application --no-sign-installer` |

See [`docs/build-manifest.md`](docs/build-manifest.md) for exact versions,
installation paths, the T00 baseline build result (run by the project Lead) and
the verification status. **No hardware test result is claimed by this README.**

> **Status: candidate build, not accepted as stable.** R1–R4, the R3 follow-up
> and N1/N2 are implemented and covered by production C++ Qt Tests with fake
> transports; real-board/UI acceptance remains **BLOCKED**. The candidate will
> now enter full GUI and real K230 acceptance; no further feature work is
> planned in this round.

## Building on Windows

### Prerequisites

The build uses the Qt 6.5.3 MinGW 64-bit SDK. The baseline machine installs
the Qt SDK with `aqtinstall` under `D:\QT`; a Qt Online Installer layout works
too as long as the version/tool directories share one Qt root. Required
components:

- Qt 6.5.3, architecture `mingw_64` (`win64_mingw`), with the base SDK plus
  modules `qtimageformats`, `qtserialport`, `qt5compat`
- MinGW-w64 11.2.0 (Qt's `win64_mingw` toolchain, e.g. aqt tool `tools_mingw90`,
  installed as `mingw1120_64`)
- CMake 3.30.x (aqt `tools_cmake`, installed as `CMake_64`)
- Ninja 1.12.x (aqt `tools_ninja`, installed as `Ninja`)
- Qt Installer Framework 4.7 (aqt `tools_ifw`, package `qt.tools.ifw.47`)
- Python 3, Git, PowerShell 7 (or Windows PowerShell 5.1)

Expected layout (with `D:\QT` as the Qt root):

```text
D:\QT\
  6.5.3\mingw_64\
  Tools\mingw1120_64\
  Tools\CMake_64\
  Tools\Ninja\
  Tools\QtInstallerFramework\4.7\
```

`make.py` finds Qt from `qmake.exe` on `PATH`, or — when qmake is not on `PATH`
— auto-detects the standard layout under `QTDIR`, `QT_ROOT_DIR`, `D:\QT`,
`C:\Qt` and `~/Qt`. From the Qt root it looks for the version directory, the
matching `mingw*` toolchain and the sibling `Tools` directories (`mingw*`,
`CMake*`, `Ninja`, `QtInstallerFramework/<version>`). On the baseline machine
(`D:\QT`) no `PATH` change is required. To force a specific Qt installation,
add its `bin` directory to `PATH` for the build shell:

```powershell
$env:PATH = "D:\QT\6.5.3\mingw_64\bin;$env:PATH"
```

MinGW/CMake/Ninja/IFW are discovered automatically; you do not need to add
every tool directory to `PATH`. If a required component is missing, `make.py`
exits with an explicit error instead of failing with a cryptic
`FileNotFoundError`/`TypeError`.

### Checkout

```powershell
git clone --recursive https://github.com/kendryte/canmv_ide.git
cd canmv_ide
git checkout k230

# For an existing checkout where the submodule was not initialized:
git submodule update --init --recursive

# Current candidate submodule commit (verify it matches the outer commit's gitlink):
git submodule status
# 2164036b3cacec4ef7cecd434884c1a51a77dfcd qt-creator (detached at N1 follow-up 3)
```

The **Baseline** table below records the original T00 pin (`47e7d55`); the
current candidate adds S01–S09 + R1–R4 + R3 follow-up + N1/N1 follow-up + N2
(`2164036b`).

The `qt-creator` submodule is required: `make.py` reads the IDE version from
`qt-creator/cmake/QtCreatorIDEBranding.cmake` and configures the build from
`qt-creator/`. If the submodule directory is empty, `make.py` tells you how to
initialize it.

The `qt-creator` repository declares nested submodules (`qlitehtml`, `qbs`,
`perfparser`, `googletest`). They are optional for the default build: Qbs is
off (`BUILD_QBS=OFF`), `perfparser` is added only when present, `qlitehtml` is
disabled in this fork, and tests are off (`WITH_TESTS=OFF`). `git submodule
update --init --recursive` initializes them as well and is harmless.

### Build

From the repository root:

```powershell
python make.py --no-sign-application --no-sign-installer
```

This is the baseline unsigned local build: it configures a Ninja/Release build
of `qt-creator` with the MinGW compilers and Qt 6.5.3, builds the IDE, stages
it into `build\install`, and creates the Windows installer. First builds take a
long time; no prebuilt dependencies are downloaded by `make.py`.

Outputs (version read from the branding file, currently `4.0.9`):

| Path | Description |
|---|---|
| `build\canmv-ide-windows-4.0.9.exe` | Windows offline installer (Qt Installer Framework). |
| `build\canmv-ide-windows-4.0.9-installer-archive.7z` | Intermediate payload (`bin`, `lib`, `share`) embedded in the installer. |
| `build\install\` | Staged installation tree. |

Notes:

- `--no-sign-application --no-sign-installer` skips code signing. Signing is
  optional and needs Windows SDK/DigiCert credentials; it is not required for a
  local build.
- The installer name produced by `make.py` is `canmv-ide-windows-<version>`.
  CI uploads and release assets use the same `canmv-ide-*` naming.
- `package.ps1` can add the Qt translations to the staged tree and repackage an
  existing build (see below). `make.py` itself does not copy the Qt SDK
  translations; this difference is inherited from the existing scripts and is
  recorded in `docs/build-manifest.md`.

### Options

| Option | Effect |
|---|---|
| `--no-build-application` | Skip configuring/building/installing the IDE. |
| `--no-sign-application` | Skip signing the application (Windows/macOS). |
| `--no-build-installer` | Skip installer creation. |
| `--no-sign-installer` | Skip signing the installer (Windows/macOS). |
| `--rpi [QTDIR]` | Legacy upstream Raspberry Pi cross-build path (Linux only). |

All existing options keep their previous behavior. `--help` prints the exact
argument list.

### Manual repackaging with `package.ps1`

`package.ps1` is a manual helper for repackaging an already configured build
tree. It runs `cmake --install`, `cmake --install --component Dependencies`,
copies `<QtDir>\translations` into `install\share\qtcreator\translations`,
archives `bin lib share` with `archivegen`, and calls
`qt-creator\scripts\packageIfw.py` with IFW's `binarycreator`.

```powershell
# Check the resolved version/Qt/IFW/CMake/Python/build paths without changing anything:
.\package.ps1 -DryRun

# Repackage build\ (run from the repository root or from build\):
.\package.ps1

# Explicit paths / name matching make.py:
.\package.ps1 -QtDir 'D:\QT\6.5.3\mingw_64' -IfwDir 'D:\QT\Tools\QtInstallerFramework\4.7'
.\package.ps1 -OutputName 'canmv-ide-windows-4.0.9'
```

Auto-detection, in order:

- **Version:** last `set(IDE_VERSION "...")` in
  `qt-creator/cmake/QtCreatorIDEBranding.cmake` (override: `-Version`).
- **Qt:** `-QtDir`, `QTDIR`/`QT_ROOT_DIR`, `qmake` on `PATH`, then Qt 6.5.x
  `mingw_64` under `D:\QT` or `C:\Qt` (baseline: `D:\QT\6.5.3\mingw_64`).
- **IFW:** `-IfwDir`, `IFDIR`/`IFW_DIR`, `binarycreator` on `PATH`, then
  `QtInstallerFramework` directories under `<QtRoot>\Tools` (baseline:
  `D:\QT\Tools\QtInstallerFramework\4.7`).
- **Build tree:** `-BuildDir`, the current directory if it contains
  `CMakeCache.txt`, otherwise `<repo>\build`.

`archivegen` is taken from the resolved IFW directory. The default installer
base name is `canmv-ide-<version>` (the historical `package.ps1` behavior, for
example `build\canmv-ide-4.0.9.exe`); pass `-OutputName` to match `make.py`'s
`canmv-ide-windows-<version>` convention. `package.ps1` exits with an explicit
error when the submodule, Qt, IFW, CMake, Python or build tree is missing.

## Other platforms

- **Linux:** CI runs `python make.py --no-build-installer` on `ubuntu-22.04`
  and uploads `build/canmv-ide-linux-x86_64-<version>.tar.gz` (with its
  `README.txt`/`setup.sh`). A full IFW installer (`.run`) additionally needs
  IFW/`archivegen`; `make.py` supports it when `--no-build-installer` is not
  passed. The CI job installs the same Qt 6.5.3 `gcc_64` SDK and dependencies
  through `install-qt-action`.
- **macOS:** `python make.py` builds a DMG (`build/canmv-ide-mac-<version>.dmg`).
  Signing/notarization need Apple credentials. The macOS steps are kept in the
  workflow but are not enabled in the default CI matrix.
- **Raspberry Pi:** the upstream `--rpi` cross-build path is retained for
  compatibility but is not part of the K230 CI baseline; its artifact name is
  still the upstream `openmv-ide-linux-arm64-<version>.tar.gz`. Do not treat
  that legacy path as a supported CanMV K230 deliverable.

## Command-line options and K230 limitations

This K230 build keeps the upstream OpenMV command line for compatibility, but
two feature groups are disabled at compile time in
`qt-creator/src/plugins/openmv/openmvplugin.h`:

- `OPENMV_BOOTLOADER_UPDATE_ENABLED 0` — bootloader/DFU/firmware update and
  flash erase are disabled. No "bricked board" recovery/flash flow is offered.
- `OPENMV_CAM_REGISTRATION_ENABLED 0` — OpenMV camera registration (cloud
  `-form_key`) is disabled.

| Option | Behaviour in this K230 build |
|---|---|
| `-auto_update <release\|development\|path>` | Parsed and validated for CLI compatibility, but **not supported**: a warning is logged and only a normal connection is attempted. No firmware download, flash or DFU update is performed. |
| `-auto_erase` | Parsed, but **not supported**: a warning is logged; flash erase is not performed; normal connection only. |
| `-form_key <key>` | Parsed, but **not supported**: a warning is logged; camera registration is not performed (registration is disabled) and normal connection is unaffected. |
| `-auto_bootloader` | **Does not exist** in this build; it is not a recognized option. |
| `-auto_connect` | Controls the Auto Reconnect mode (the upstream `-auto_connect` switch); it does **not** apply `-auto_update` and does not trigger a firmware update or erase. |

Details:

- Existing upstream argument validation is unchanged: a missing or invalid
  value for `-auto_update`/`-form_key` still reports an error and exits.
- When `-auto_update` and/or `-auto_erase` are supplied, the connect flow logs
  the warning, clears the bootloader/DFU/flash-update flags, and continues as a
  normal connection (it does not start a flash operation).
- If no port is found, the connection attempt ends with the normal "no cameras
  found" diagnostics; the upstream "is it bricked?" bootloader/DFU recovery
  prompt is not offered by this build.
- `-form_key` is parsed for compatibility, but registration is disabled, so no
  registration request is made.
- The option descriptions in `OpenMV.json.in` are inherited from upstream
  OpenMV and may describe legacy behaviour; use the table above for this
  build's behaviour.
- **BLOCKED (no hardware):** bootloader/DFU/firmware flashing, flash erase and
  bricked-board recovery are disabled in this build and are not hardware
  verified. Do not use this build to update or recover firmware. Camera
  registration is disabled as well and is not verifiable here.

## Continuous integration and releases

[`main.yml`](.github/workflows/main.yml) runs:

- on pushes to `k230` and tags matching `v*.*.*`, and on pull requests to `k230`;
- a build matrix with `ubuntu-22.04` (Linux, `--no-build-installer`, uploads
  `canmv-ide-linux`) and `windows-latest` (Windows, uploads `canmv-ide-windows`);
- the Windows job builds a **signed** installer only when all `SM_*` signing
  secrets are configured. Otherwise (for example fork pull requests) it runs
  `python make.py --no-sign-application --no-sign-installer` and uploads
  unsigned artifacts, so the job does not fail on missing certificates;
- artifacts are uploaded as `canmv-ide-<host>` from
  `build/canmv-ide-*.<suffix>`; the release jobs download `canmv-ide-*`,
  merge them into `artifact/`, attach `artifact/*` to the release, and delete
  the workflow artifacts afterwards;
- **stable release:** created as a draft on `v*` tag pushes;
- **development release:** refreshed on pushes to `k230` (the `development`
  release is replaced). Tag pushes never create the development release;
- macOS and Raspberry Pi steps are kept in the workflow but are not in the
  default matrix; enable them only after validating their signing/toolchains.

[`commit.yml`](.github/workflows/commit.yml) checks commit message format and
length for pull requests targeting `k230` (and `master`, kept for upstream
compatibility). [`changelog.json`](.github/workflows/changelog.json) uses the
`CanMV` category (`canmv`/`openmv` labels) alongside `QtCreator` and
`Resources`.

The CI workflow has **not been executed against GitHub in this baseline
environment**; the YAML was parsed locally and the commands/paths were checked
against `make.py` and `package.ps1` output conventions. See
[`docs/build-manifest.md`](docs/build-manifest.md) for the residual risks.

## Verification and testing

There is no test hardware in the baseline environment. Hardware-dependent
behavior (connect, image preview, run/stop, file upload, reconnect, exit during
transfer, bootloader/DFU/firmware flashing, flash erase, bricked-board recovery
and camera registration) is **BLOCKED**, not passed; bootloader/DFU update and
camera registration are disabled in this build anyway (see the CLI section).
See the acceptance matrix in [`docs/build-manifest.md`](docs/build-manifest.md).
Do not mark a hardware item as passed without a run log.

Useful offline checks (no real hardware; `verify.py` builds/runs the C++ test
target but does not build the IDE):

```powershell
git submodule status                              # submodule at pinned commit
python scripts\verify.py                          # lint + Python model + production C++ Qt Tests
python scripts\verify.py --skip-cpp-tests         # no Qt toolchain: skip C++ test build
python scripts\cpp_tests.py                       # only build/run tests/cpp (20 functional tests; Totals 22)
python tests\run_tests.py                         # only the 45-case Python reference model
python -m py_compile make.py                      # build-script syntax
python make.py --help                             # CLI compatibility
pwsh -NoProfile -File .\package.ps1 -DryRun       # resolve packaging config
# YAML/JSON parse checks for .github/workflows/*, then an IDE build:
python make.py --no-sign-application --no-sign-installer
```

After a successful build, the remaining non-hardware smoke test is launching
`build\bin\canmvide.exe` (or `build\install\bin\canmvide.exe` after install/
packaging) and checking that the UI starts; record the actual command and output
before calling it verified. The T00 baseline compile result and the final
candidate build/installer record are in
[`docs/build-manifest.md`](docs/build-manifest.md) (§10); a compile success is
not a hardware or UI smoke test. The actual fix/verification commands and logs
are recorded in [`docs/fix-report.md`](docs/fix-report.md). In short:

- `tests/` (45 cases) is a **pure-Python reference model**; it does not load Qt
  or production C++ and is **not** a production regression gate.
- `tests/cpp/` (20 functional test functions; QtTest totals 22 passed including
  `initTestCase`/`cleanupTestCase`) compiles the production transport / IO
  parser / decoder / shutdown gate / connect open flow and drives them through
  fake transports; it is the R1–R4 + R3 follow-up + N1/N1 follow-up regression
  suite, but still not hardware acceptance. `scripts/cpp_tests.py` requires
  **this run's QtTest result file** (`build/tests-cpp/qt-test-results.txt`) and
  verifies Totals plus all 20 key tests actually PASS; missing/unparseable
  Totals or missing key tests FAIL the run.
- Shutdown has **no hard upper bound**: `OpenMVShutdownGate` delays completion
  until every owned worker thread has actually exited and shows a notice after
  1.5s; a stuck worker can keep shutdown pending (never `QThread::terminate`).
  If an in-progress operation has not emitted `workingDone` yet (for example a
  modal connect/save dialog), the gate has not started and even the 1.5s notice
  will not appear until that operation unwinds.
- Serial `overallTimer` is a **read-phase timeout**, not an end-to-end command
  transaction deadline; start/stop remain synchronous control flow with bounded
  wait helpers, not a complete asynchronous state machine. See the review items
  R5 and `docs/fix-report.md` for the remaining event-reentrancy caveats.
- After a desync, a plain close/open is never treated as synchronization. If the
  firmware does not answer `USBDBG_QUERY_STATUS (0x8D)`, normal opens keep
  failing and `syncRequired` stays set; reconnecting the cable or power-cycling
  alone is **not** proof of alignment. The only continuation is the explicit,
  operator-confirmed **unverified legacy recovery** action in the Connect dialog
  (power-cycle the board off/on, close other serial users, accept the warning);
  it opens one unverified session. The authorization is consumed at the start
  of each `open()` attempt, so it never carries over to a later open; only a
  probe result with the port still open, not cancelled and with no marker
  observed (`NoMarker`) is eligible for the fallback. Probe write failure,
  transport loss and cancellation are hard failures (no legacy success). A
  later written-then-closed failure re-requires sync. Upgrading the firmware is
  recommended.
- The connect open/retry/recovery control flow is the production
  `OpenMVConnectOpenFlow` class: every open request is identity-tagged and
  strictly single-in-flight. A wait-budget timeout does **not** retry or queue
  another open; the flow keeps waiting up to the settle window for the same
  in-flight operation, uses its late result only if the request id matches, and
  fails without queuing a new open (and without handshaking) if it never
  settles. A later flow waits for any still-running prior open and ignores its
  stale result. Phase-1 (post-confirmation) failures return their original error
  and never proceed to the handshake.

## Project constraints

This work follows the constraints in the review/execution plan
(`FromGPT/CanMV_K230_IDE_调研与修复大纲.md` and `FromGPT/DeepSeek_执行任务书.md`,
workspace-only documents). In particular:

- Preserve the legacy OpenMV USB debug wire format; do not change it
  arbitrarily. Cancellation must respect frame boundaries.
- Do not automatically flash firmware, modify boot scripts, delete board files,
  or execute user hardware-control programs during tests.
- Do not use `QThread::terminate` as the default recovery mechanism; never
  touch `QPixmap` from non-GUI threads.
- Do not register MCP/external clients or change user-wide configuration in
  this phase; keep the work to the local IDE workflow.
- Do not claim a test passed without actually running it and keeping a log.
  With no hardware, mark the item **BLOCKED**.
- Keep changes scoped: one state/protocol contract per pull request, no
  wholesale formatting/renaming of `openmvpluginconnect.cpp`, and no new UI in
  reliability fixes.
- Do not treat a single build without warnings as proof that a defect does not
  exist; use appropriate static analysis and tests as well.

## Licenses

- **This outer repository** (`make.py`, `package.ps1`, CI, docs): MIT, see
  [`LICENSE`](LICENSE) (Copyright (c) 2013-2023 OpenMV).
- **`qt-creator` submodule:** GNU GPL version 3 annotated with The Qt Company
  GPL Exception 1.0, see `qt-creator/LICENSE.GPL3-EXCEPT`; based on Qt Creator
  10.0.1 (Copyright The Qt Company) with OpenMV/Canaan modifications.
- **QCustomPlot 2.1.1** (bundled at `qt-creator/src/plugins/openmv/qcustomplot`):
  GPL-3.0, see `GPL.txt` there.
- **Qt 6.5.3** and **Qt Installer Framework 4.7**: GPLv3 or commercial terms;
  redistributing built binaries/installers requires complying with the
  applicable Qt license. This is not legal advice.
- **MinGW-w64 / GCC 11.2 runtime** redistributed with the build: GPLv3 with the
  GCC Runtime Library Exception.
- The Qt Creator fork bundles third-party helper binaries/resources (for
  example `ffmpeg`, `dfu-util`, DfuSe tools, `blhost`/`sdphost`, `bossac`,
  `picotool`, `pydfu`, WINC1500 firmware) under
  `qt-creator/share/qtcreator`; see their own license files and the
  "Licenses and Attributions" section of `qt-creator/README.md`.

See [`docs/build-manifest.md`](docs/build-manifest.md) for the dependency and
license table and the gaps that still need a legal review before distributing
modified builds. The top-level MIT license does not cover the whole product.

## Contributing and upstream

Issues and pull requests for the K230 IDE belong to
[`kendryte/canmv_ide`](https://github.com/kendryte/canmv_ide) (outer repository:
build, packaging, CI) and
[`kendryte/canmv_ide_qt_creator`](https://github.com/kendryte/canmv_ide_qt_creator)
(Qt Creator/OpenMV plugin sources). The upstream projects are
[`openmv/openmv-ide`](https://github.com/openmv/openmv-ide),
[`openmv/qt-creator`](https://github.com/openmv/qt-creator),
[`qt-creator/qt-creator`](https://github.com/qt-creator/qt-creator) and
[`openmv/openmv`](https://github.com/openmv/openmv).

Commit subjects are expected to follow `<scope>: <description>.` (checked by
`commit.yml`, max 78 characters). Keep one logical change per pull request and
include the commands and logs actually run, plus any unverified/BLOCKED items.
