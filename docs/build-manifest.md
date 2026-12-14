# CanMV IDE K230 — Build Manifest (T00 Baseline)

Date: 2026-12-14 (Asia/Shanghai)

This document records the reproducible baseline for the CanMV IDE K230 build:
pinned commits, toolchain, build commands, artifacts, licenses, CI design,
verification status and known BLOCKED items. The T00 baseline build result is
recorded in §3.2 (run by Lead); the final post-fix build, installer artifact and
checksums are recorded in §10. This document is **not** a claim that hardware
tests passed.

Scope of this change: outer-repository build scripts, CI and documentation
(`make.py`, `package.ps1`, `.github/workflows/*`, `README.md`, this manifest)
plus the `qt-creator` submodule stability fixes described in
`docs/fix-report.md`. The T00 baseline build is the Lead step; the final
post-fix build/artifact validation and the plugin fixes are covered by
`docs/fix-report.md` and §10.

The governing review and execution plan are the workspace-only documents
`../FromGPT/CanMV_K230_IDE_调研与修复大纲.md` and
`../FromGPT/DeepSeek_执行任务书.md` (outside this git repository, not modified).

## 1. Repository baseline

| Item | Value |
|---|---|
| Outer repository | `https://github.com/kendryte/canmv_ide`, branch `k230` |
| Outer commit | `9a80ffeca788fca9dfac061d0abe3b34aab22848` ("Bump ide version to v4.0.9", 2025-07-14) |
| Submodule | `qt-creator` → `https://github.com/kendryte/canmv_ide_qt_creator.git`, branch `k230` |
| Submodule gitlink / checkout | `47e7d55b6916fb9abb490fe85815c3c2c242c783` |
| IDE version | `4.0.9` |
| Version source | last `set(IDE_VERSION "...")` in `qt-creator/cmake/QtCreatorIDEBranding.cmake` |
| Qt Creator base | 10.0.1 (upstream version overridden by the CanMV/OpenMV block in the branding file) |
| Reference new-plugin baseline (not built here) | `kendryte/canmv-vscode-extension` @ `f75821a2f3cd747a806c403fbdb17384209813e0` |

Observed submodule state:

```text
$ git submodule status --recursive
 47e7d55b6916fb9abb490fe85815c3c2c242c783 qt-creator (heads/k230)
-f05f78ef33225823d348ee18f2fa464e95024dd2 qt-creator/src/libs/qlitehtml
-03e717b06ed5c0864618e763f08f91d9fc94b733 qt-creator/src/shared/qbs
-ac05977da7134f78d9b172271c524a32c3176464 qt-creator/src/tools/perfparser
-58d77fa8070e8cec2dc1ed015d66b454c8d78850 qt-creator/tests/unit/unittest/3rdparty/googletest
```

The nested `qt-creator` submodules are **not initialized** in the baseline
checkout and are not required by the default build:

- `qbs` is only added when `BUILD_QBS` is `ON` (default `OFF`; `BUILD_QBS` is
  defined in `qt-creator/src/shared/CMakeLists.txt` and `src/plugins/CMakeLists.txt`
  has `qbsprojectmanager` commented out).
- `perfparser` is added only if `src/tools/perfparser/CMakeLists.txt` exists.
- `qlitehtml` is disabled in this fork (`src/libs/CMakeLists.txt` has the
  qlitehtml block commented out; `src/plugins/help/CMakeLists.txt` depends on
  the target only if it exists).
- `googletest` is only used when `WITH_TESTS` is `ON` (default `OFF`).

`git submodule update --init --recursive` also initializes them and is harmless,
but only the pinned `qt-creator` commit is required for the baseline build.

## 2. Toolchain (baseline machine)

Observed on the baseline Windows machine used for this work. The Qt SDK was
installed with `aqtinstall` 3.3.0 under `D:\QT` (log: workspace
`../aqtinstall.log`, not tracked by this repository).

The T00 baseline build (Lead) ran with these exact toolchain versions; its log
is `canmv_ide/build/baseline-build.log` (gitignored; see §3.2).

| Component | Version | Location | Notes / verification |
|---|---|---|---|
| OS | Windows 11 Pro, 10.0.26200, x64 | — | `Get-CimInstance Win32_OperatingSystem` |
| Qt | 6.5.3 (`mingw_64`, `win64_mingw`) | `D:\QT\6.5.3\mingw_64` | `qmake.exe -v`: "Using Qt version 6.5.3 in D:/QT/6.5.3/mingw_64/lib" |
| Qt modules | base (`qtbase`, `qtsvg`, `qtdeclarative`, `qttools`, `qttranslations`, `d3dcompiler_47`, `opengl32sw`, MinGW runtime) + `qtimageformats`, `qtserialport`, `qt5compat` | same | from the aqt install log |
| Compiler | MinGW-w64 GCC/G++ 11.2.0 (`x86_64-posix-seh-rev3`) | `D:\QT\Tools\mingw1120_64` | `gcc.exe --version`; aqt tool package `qt.tools.win64_mingw900` 9.0.0-1 (use aqt tool variant `tools_mingw90`; the variant name `win64_mingw1120_64` does not exist) |
| CMake | 3.30.5 | `D:\QT\Tools\CMake_64` | `cmake.exe --version`; aqt `qt.tools.cmake` |
| Ninja | 1.12.1 | `D:\QT\Tools\Ninja` | `ninja.exe --version`; aqt `qt.tools.ninja` |
| Qt Installer Framework | 4.7.0 (package `qt.tools.ifw.47`) | `D:\QT\Tools\QtInstallerFramework\4.7` | directory is named `4.7` (not `4.7.0`); aqt reports `4.7.0-0-202402150941ifw-win-x86`; `binarycreator.exe`/`archivegen.exe` present; `binarycreator --version` prints usage only |
| Python | 3.13.11 | `C:\Users\zky_dw_\miniconda3\python.exe` (`python`) | used by `make.py` and `packageIfw.py` |
| Git | 2.50.1.windows.1 | PATH | needed for submodule checkout |
| PowerShell | 7.6.4 | PATH | `package.ps1` also targets Windows PowerShell 5.1 syntax |
| PyYAML | 6.0.3 | Python site-packages | validation only (YAML parse checks); not a runtime dependency |
| Signing tools / Windows SDK | not installed/used for the baseline | — | signed builds need Windows SDK `signtool` and DigiCert SSM secrets; baseline uses `--no-sign-application --no-sign-installer` |

Not installed / not used by the baseline: MSVC, qmake-based Qt Creator build,
32-bit toolchains, Linux/macOS/Raspberry Pi toolchains.

`make.py` discovers Qt from `qmake.exe` on `PATH`, and — when qmake is not on
`PATH` — falls back to the standard layout under `QTDIR`, `QT_ROOT_DIR`,
`D:\QT`, `C:\Qt` and `~/Qt`. It takes the Qt root from the qmake path and
expects `<QtRoot>/<version>/<arch>` plus sibling
`<QtRoot>/Tools/{mingw*, CMake*, Ninja, QtInstallerFramework/<version>}`.
`package.ps1` auto-detects the same layout independently and can also be given
explicit `-QtDir`/`-IfwDir`.

## 3. Build commands

### 3.1 Submodule

```powershell
git submodule update --init --recursive
git submodule status
# 47e7d55b6916fb9abb490fe85815c3c2c242c783 qt-creator (heads/k230)
```

If the submodule is missing, `make.py` exits with an explicit message
(`qt-creator submodule is not initialized ... git submodule update --init --recursive`)
instead of a `FileNotFoundError`.

### 3.2 Baseline Windows build (unsigned)

`make.py` uses `qmake.exe` on `PATH` when present and otherwise auto-detects
the standard layout under `QTDIR`/`QT_ROOT_DIR`/`D:\QT`/`C:\Qt`/`~/Qt`. On the
baseline machine (`D:\QT`) the command below works without changing `PATH`;
add the Qt bin directory only to force a specific Qt installation:

```powershell
$env:PATH = "D:\QT\6.5.3\mingw_64\bin;$env:PATH"
python make.py --no-sign-application --no-sign-installer
```

This is the T00 baseline build command. It configures `qt-creator` in
`build\` with the Ninja generator, Release build type, Qt 6.5.3, qmake and the
MinGW GCC/G++ compilers; builds all targets; installs into `build\install`
(twice: default component and `Dependencies`); archives `bin lib share` into
`build\canmv-ide-windows-<version>-installer-archive.7z`; and runs
`qt-creator\scripts\packageIfw.py` with the resolved IFW directory to produce
`build\canmv-ide-windows-<version>.exe`. Signing steps are skipped by the
`--no-sign-*` flags.

Expected commands inside the build (from `make.py`):

```text
cmake ../qt-creator -DCMAKE_GENERATOR:STRING=Ninja -DCMAKE_BUILD_TYPE:STRING=Release
      -DQT_QMAKE_EXECUTABLE:FILEPATH=<QtDir>/bin/qmake.exe
      -DCMAKE_PREFIX_PATH:PATH=<QtDir>
      -DCMAKE_C_COMPILER:FILEPATH=<MinGW>/bin/gcc.exe
      -DCMAKE_CXX_COMPILER:FILEPATH=<MinGW>/bin/g++.exe
cmake --build . --target all
cmake --install . --prefix install
cmake --install . --prefix install --component Dependencies
archivegen ../canmv-ide-windows-<version>-installer-archive.7z bin lib share
python -u ../qt-creator/scripts/packageIfw.py -i <IFW> -v <version>
       -a canmv-ide-windows-<version>-installer-archive.7z canmv-ide-windows-<version>
```

If Qt, MinGW or IFW cannot be located, `make.py` now exits with a clear error
before running CMake.

**Baseline build result (T00, run by Lead): PASSED.** Recorded from the Lead's
baseline run on the toolchain in §2:

- Log: `canmv_ide/build/baseline-build.log` (gitignored work-tree file).
- Targets: **648/648** built (Ninja), **0 errors**, **12 `warning:` lines**.
- Warning breakdown (from that log): **3 lines** are the upstream
  `QtCreatorPchGui` invalid-PCH warning
  (`...cmake_pch.hxx.gch: not used because 'QT_NEEDS_QMAIN' is defined
  [-Winvalid-pch]`); the remaining **9 lines** are OpenMV plugin warnings
  (`openmvpluginio.cpp` unused parameter, `openmvpluginfb.h/.cpp` reorder,
  `openmvpluginhistogram.cpp` unused functions, `openmvpluginconnect.cpp`
  unused parameters), reported as cleared by follow-up fixes.
- Build-tree outputs present in `build/`: `build/bin/canmvide.exe` and
  `build/lib/qtcreator/plugins/libOpenMV.dll`, plus the rest of the
  `bin/`/`lib/`/`share/` tree. Follow-up C++ fixes rebuild `libOpenMV.dll` (and
  potentially other outputs), so sizes/hashes can differ from the T00 baseline;
  final values are subject to Lead's wrap-up.
- No completed `build/install/` tree or `build/canmv-ide-*` installer/archive
  existed at the time of writing. The final installer/package build, the
  post-fix rebuild and the final artifact set are **subject to Lead's final
  wrap-up** (see §9); the figures above refer to the T00 baseline log and may
  be superseded by later rebuilds. This build was run by Lead, not by the
  infrastructure task.

### 3.3 Manual repackaging helper (Windows)

`package.ps1` reuses an already configured `build/` tree:

```powershell
# Resolve and print configuration without touching files:
.\package.ps1 -DryRun

# Install + translations + archive + IFW installer:
.\package.ps1
```

It runs from the repository root (auto-detecting `<repo>\build`) or from inside
a configured build directory (historical usage). It auto-detects:
version from the branding file; Qt 6.5.x `mingw_64` under `-QtDir`/`QTDIR`/
`QT_ROOT_DIR`/`qmake`/`D:\QT`/`C:\Qt`; IFW under `-IfwDir`/`IFDIR`/
`binarycreator`/`<QtRoot>\Tools\QtInstallerFramework`; CMake under `CMAKEDIR`/
`<QtRoot>\Tools\CMake*`/PATH; Python from `python`/`python3`/`py`.

Observed `-DryRun` output on the baseline machine:

```text
CanMV IDE K230 Windows packaging configuration
  Repository root : D:\vscode\project_canmv_ide\canmv_ide
  IDE version     : 4.0.9
  Qt directory    : D:\QT\6.5.3\mingw_64
  IFW directory   : D:\QT\Tools\QtInstallerFramework\4.7
  CMake           : D:\QT\Tools\CMake_64\bin\cmake.exe
  Python          : C:\Users\zky_dw_\miniconda3\python.exe
  Build directory : D:\vscode\project_canmv_ide\canmv_ide\build
  Installer       : D:\vscode\project_canmv_ide\canmv_ide\build\canmv-ide-4.0.9.exe
  Archive         : D:\vscode\project_canmv_ide\canmv_ide\build\canmv-ide-windows-4.0.9-installer-archive.7z
Dry run: no files were created or modified.
```

The real IDE repackaging path (cmake install of the IDE, translations copy,
`archivegen`, `binarycreator`) was **not executed** here because no completed
IDE install tree / final `build/canmv-ide-*` artifacts exist yet. The script
flow up to `archivegen`, the translations copy and the `packageIfw.py`
invocation arguments were exercised with a temporary fake CMake project and a
stub `packageIfw.py` (see §7.1); real IFW installer creation remains
unverified.

### 3.4 CI commands (reference, not executed here)

- Linux (`ubuntu-22.04`): `python make.py --no-build-installer` → uploads
  `build/canmv-ide-linux-x86_64-<version>.tar.gz`.
- Windows (`windows-latest`): signed `python make.py` when all `SM_*` signing
  secrets are present, otherwise
  `python make.py --no-sign-application --no-sign-installer` → uploads
  `build/canmv-ide-windows-<version>.exe`.
- macOS / Raspberry Pi steps remain in `main.yml` but are not in the default
  matrix. macOS would run `python make.py`; RPi would run
  `python make.py --rpi ~/qt-raspi`.

### 3.5 K230 build feature gates and CLI compatibility

The final K230 implementation disables two upstream feature groups at compile
time in `qt-creator/src/plugins/openmv/openmvplugin.h`:

- `OPENMV_BOOTLOADER_UPDATE_ENABLED 0` — no bootloader/DFU/firmware update, no
  flash erase, and no "bricked board" recovery/flash flow.
- `OPENMV_CAM_REGISTRATION_ENABLED 0` — no OpenMV camera registration
  (`-form_key` cloud request).

CLI behaviour (source: `openmvplugin.cpp` parsing/warnings and
`openmvpluginconnect.cpp` connect-flow reset/no-port return):

| Option | K230 behaviour |
|---|---|
| `-auto_update <release\|development\|path>` | Parsed and value-validated for CLI compatibility, then a warning is logged; the connect path clears the update/flash flags and attempts only a normal connection. No firmware download/flash/DFU occurs. |
| `-auto_erase` | Parsed; warning logged; flash erase not performed; normal connection only. |
| `-form_key <key>` | Parsed; warning logged ("... camera registration is disabled"); no registration request. |
| `-auto_bootloader` | Not present in the source or option metadata; does not exist in this build. |
| `-auto_connect` | Sets the Auto Reconnect mode; it does not apply `-auto_update` and does not trigger update/erase. |

- Missing/invalid arguments for `-auto_update`/`-form_key` keep the upstream
  validation errors (`Invalid argument`/`Missing argument`) and exit.
- When no port is found, the no-camera dialog is followed by the normal
  diagnostics and the connect flow ends; the upstream "is it bricked?" prompt
  and bootloader/DFU flash path are skipped.
- Upstream `OpenMV.json.in` descriptions describe the legacy OpenMV behaviour;
  the source-level gates and warnings above are authoritative for this build.
  Lead is updating `OpenMV.json.in` in parallel to mark these options
  unsupported.
- **Verification status:** bootloader/DFU/firmware flashing, flash erase,
  bricked-board recovery and camera registration have no hardware validation
  and are **BLOCKED** (§7.3). They are intentionally unsupported, not
  unverified-but-enabled features.

## 4. Core artifacts

Version below is `4.0.9` from the branding file; names follow the version at
build time.

| Artifact | Produced by | Notes |
|---|---|---|
| `build/canmv-ide-windows-<version>.exe` | `make.py` (Windows) via `packageIfw.py` + IFW `binarycreator` | Windows offline installer; the release asset for Windows. Signed only when signing is not disabled and credentials are present. |
| `build/canmv-ide-windows-<version>-installer-archive.7z` | `make.py` via IFW `archivegen` | Intermediate `bin`/`lib`/`share` payload embedded in the installer; not a release asset. |
| `build/install/` | `cmake --install` | Staged installation tree. |
| `build/bin/canmvide.exe`, `build/lib/qtcreator/plugins/libOpenMV.dll`, ... | `cmake --build` | Build-tree executables/plugins from the T00 baseline (§3.2); wrapped by the installer/archive during the final Lead wrap-up. |
| `build/canmv-ide-linux-x86_64-<version>.tar.gz` | `make.py --no-build-installer` (Linux/CI) | CI Linux artifact; contains `canmvide-ide/` with `README.txt` and `setup.sh`. |
| `build/canmv-ide-linux-x86_64-<version>.run` | `make.py` (Linux with installer) | IFW installer; not produced by the current CI job. |
| `build/canmv-ide-mac-<version>.dmg` | `make.py` (macOS) | Not produced by the default CI matrix. |
| `build/openmv-ide-linux-arm64-<version>.tar.gz` | `make.py --rpi` (legacy) | Legacy upstream naming and upstream `openmv-ide` setup script; not part of K230 CI. |
| `build/canmv-ide-<version>.exe` | `package.ps1` default output name | Manual repackaging helper naming; pass `-OutputName "canmv-ide-windows-<version>"` to match `make.py`. |

Naming conventions:

- `make.py` output names are the contract used by CI and releases
  (`canmv-ide-*`); CI was updated to these names rather than renaming outputs.
- `build/` is gitignored (`.gitignore`); artifacts are not committed.
- The installer package IDs/metadata inside `qt-creator/dist/installer/ifw`
  still use OpenMV names (`io.openmv.openmvide`, "OpenMV IDE Application",
  product text); this is inherited from the upstream installer templates and
  is not changed by this task.
- `make.py` does not copy the Qt SDK `translations` directory into the staged
  tree; `package.ps1` does. This difference is inherited from the existing
  scripts and was intentionally left unchanged to preserve build semantics. If
  Qt's own translations are required in a `make.py`-built installer, either
  repackage with `package.ps1` or update `make.py` in a separate, tested change.

## 5. CI / CD changes and rationale

Workflow changes in `.github/workflows/main.yml`:

1. **Build matrix:** `ubuntu-22.04` (Linux) and `windows-latest` (Windows).
   - `ubuntu-20.04` is retired (GitHub retired the image 2025-04-15:
     [changelog](https://github.blog/changelog/2025-01-15-github-actions-ubuntu-20-runner-image-brownout-dates-and-other-breaking-changes/)).
   - The Windows build steps existed but the matrix only contained Linux; a
     Windows entry was added so the existing steps are live.
   - macOS and Raspberry Pi steps are kept but not enabled: they need
     signing/toolchain validation and are outside the K230 baseline.
2. **Artifact paths and release assets:**
   - Upload glob fixed from `build/openmv-ide-*` to
     `build/canmv-ide-*.<suffix>` (actual outputs are `canmv-ide-*`).
   - Uploaded artifact names are `canmv-ide-linux` / `canmv-ide-windows`;
     release jobs download `canmv-ide-*` with `merge-multiple: true` into
     `artifact/` and attach `artifact/*` with `fail_on_unmatched_files: true`.
   - Artifact cleanup targets the actual names (`canmv-ide-*`), not the old
     `openmv-ide-*`.
3. **Conditions:**
   - `stable-release`: `push` of a tag whose ref starts with `refs/tags/v`
     (matches `v*.*.*`); creates a draft stable release.
   - `development-release`: `push` to `refs/heads/k230` only, so tag pushes never
     run it and the `development` release is refreshed on branch pushes.
   - Release jobs now request explicit permissions (`contents: write`,
     `pull-requests: read`, `actions: write`) so changelog generation, release
     creation and artifact cleanup work even when the repository default token
     is read-only.
4. **Windows signing is optional:** the build job detects whether all required
   `SM_*` secrets are configured (`WINDOWS_SIGNING`). With secrets it runs the
   certificate steps and `python make.py`; without secrets (e.g. fork pull
   requests) it runs `python make.py --no-sign-application --no-sign-installer`
   and skips the certificate steps. This mirrors the baseline build command and
   avoids failing fork PRs on missing certificates.
5. **Action versions:** the previous workflow used actions that are no longer
   runnable on current GitHub-hosted runners:

   | Action | Before | After | Reason |
   |---|---|---|---|
   | `actions/checkout` | v3 | v7 | Node 16 actions are end-of-life ([changelog](https://github.blog/changelog/2024-09-25-end-of-life-for-actions-node16/)); current Node 24 runtime |
   | `actions/upload-artifact` | v3 | v7 | v3 artifact actions were deprecated and shut down; v4+ required, immutable per-job names |
   | `actions/download-artifact` | v3 | v8 | same; uses `pattern` + `merge-multiple` |
   | `geekyeggo/delete-artifact` | v2 | v6 | supports `upload-artifact` v4+ artifacts; current runtime |
   | `mikepenz/release-changelog-builder-action` | v3 | v6 | current runtime; requires a checkout when `configuration` file is used and `#{{...}}` placeholders |
   | `softprops/action-gh-release` | v1 | v3 | current Node 24 runtime; inputs unchanged |
   | `digicert/ssm-code-signing` | v0.0.2 | v1.2.1 | current release of the signing action (only used when signing secrets exist) |
   | `dev-drprasad/delete-tag-and-release` | v0.2.1 | `gh release delete --cleanup-tag` | avoids an unmaintained action; `gh` is preinstalled on `ubuntu-latest` |

   `jurplel/install-qt-action@v3` is kept (Qt 6.5.3 installs with MinGW 11.2,
   CMake, Ninja and IFW 4.7), and the commit-message checker
   (`gsactions/commit-message-checker@v2`) is unchanged.
6. **Changelog categories:** `changelog.json` now uses the `## 🪄 CanMV`
   category with labels `canmv` and `openmv` (legacy), keeps
   `QtCreator`/`Resources`, extracts `^(canmv|openmv)` labels, and uses
   release-changelog-builder v6 syntax (`#{{CHANGELOG}}`, `#{{UNCATEGORIZED}}`,
   `#{{TITLE}}`, `sort` object).
7. **Release jobs checkout before downloading artifacts:** the v6 changelog
   action requires a checkout to discover `.github/workflows/changelog.json`;
   checkout also happens before download so `actions/checkout`'s clean step
   cannot delete the downloaded `artifact/` directory.
8. **Commit message check:** `commit.yml` now runs for pull requests to `k230`
   and `master` (the active branch was previously missing because only `master`
   was listed).

CI status: **not executed against GitHub in this environment.** The YAML was
parsed locally and the commands/paths were checked against `make.py` and
`package.ps1` naming, but no GitHub-hosted run, signing, release creation or
installer verification has been observed.

Residual CI risks (unverified):

- `install-qt-action@v3` pins `aqtversion: '==3.1.*'`; if the Qt online
  repository or aqt 3.1 stops resolving Qt 6.5.3 / `tools_ifw` / `tools_mingw90`,
  update the action/aqt version. (The baseline machine used aqt 3.3.0.)
- `tools_ifw` resolved to IFW 4.7 on the baseline machine; if the action
  resolves a different IFW version, `make.py`'s numeric version discovery still
  matches it, but the Windows installer would use that IFW version.
- The signed Windows path depends on DigiCert SSM secrets and the
  `digicert/ssm-code-signing@v1.2.1` action; it was not exercised here.
- `gsactions/commit-message-checker@v2` and `install-qt-action@v3` are older
  actions; they are kept because no newer version was validated locally.
- `macOS`/Raspberry Pi jobs remain unverified and are not in the matrix.
- The changelog category extraction depends on PR title prefixes
  (`canmv:`/`openmv:`/`qtcreator:`/`github:`); PRs without these prefixes are
  listed under "Misc Fixes".

## 6. Licenses and dependencies

This is an engineering inventory, **not legal advice**. Distribution of a
modified IDE or installer requires a license review before release.

| Component | Where | License / terms | Notes |
|---|---|---|---|
| Outer repository (`make.py`, `package.ps1`, CI, docs) | this repository | MIT (`LICENSE`, Copyright (c) 2013-2023 OpenMV) | Applies to the outer repo; does not cover the Qt Creator submodule or bundled third-party binaries. |
| Qt Creator / CanMV fork | `qt-creator/` submodule | GPL-3.0-only with The Qt Company GPL Exception 1.0 (`qt-creator/LICENSE.GPL3-EXCEPT`); commercial license available from The Qt Company | Based on Qt Creator 10.0.1; OpenMV/Canaan modifications are marked `OPENMV-DIFF` in the source. The installer ships this license (IFW package metadata). |
| QCustomPlot 2.1.1 | `qt-creator/src/plugins/openmv/qcustomplot/` | GPL-3.0 (`GPL.txt`; headers say GPLv3 or later) | OpenMV plugin histogram/plotting widget; part of the GPL-covered work. |
| Qt 6.5.3 libraries and plugins | Qt SDK, copied into installer payload | GPLv3 or commercial Qt license | Redistributed in the installer; GPLv3 obligations (or a commercial license) apply to distribution. |
| Qt Installer Framework 4.7 | build tool; runtime embedded in generated installers | GPLv3 or commercial Qt license | Used by `packageIfw.py` (`binarycreator`) and `archivegen`. |
| MinGW-w64 / GCC 11.2 runtime | `mingw1120_64`; runtime DLLs in the install tree | GPLv3 with GCC Runtime Library Exception | Compiler itself is a build tool; runtime libraries are redistributed with the app. |
| Qt Creator third-party components | `qt-creator/README.md` "Licenses and Attributions" | e.g. yaml-cpp MIT, KSyntaxHighlighting MIT, Clazy LGPL-2, plus others listed there | Not exhaustively audited here; consult the submodule README and source headers. |
| Bundled helper binaries/resources (upstream legacy payload) | `qt-creator/share/qtcreator/` (e.g. `ffmpeg`, `dfu-util`, `dfuse`, `blhost`, `sdphost`, `bossac`, `picotool`, `pydfu`, `firmware/`, `drivers/`) | Each component's own license files in its directory | `share/` is included by the installer archive. The payload still contains OpenMV-orientated firmware, drivers, `vcredist` redistributables, etc.; some are not used by K230 workflows. Their licenses/redistribution terms must be reviewed before releasing an installer. |
| Python 3 / PyYAML | build/validation environment only | PSF / MIT | Not redistributed. |
| `aqtinstall`, `install-qt-action`, GitHub Actions | CI/build environment only | their respective licenses | Not redistributed. |

License-related observations / gaps:

- The outer `MIT` license must not be read as covering the whole product.
  `qt-creator` is GPLv3-with-exception, and QCustomPlot is GPLv3.
- The IFW package ships `LICENSE.GPL3-EXCEPT`, but package metadata and product
  strings still refer to OpenMV (`io.openmv.openmvide`, "OpenMV IDE
  Application", etc.); the display names in the shipped license page/installer
  were not rebranded in this task.
- A complete third-party license audit of `qt-creator/` and
  `qt-creator/share/qtcreator/` (including firmware/driver binaries) has not
  been performed; this is a release-gating gap for distribution.
- No firmware is flashed and no board files are touched by the build; bundled
  firmware files are only packaging content.

## 7. Verification status

### 7.1 Checks performed in this change (offline, no build, no hardware)

| Check | Command | Result |
|---|---|---|
| `make.py` syntax | `python -m py_compile make.py` | exit 0 ("py_compile OK") |
| `make.py` CLI compatibility | `python make.py --help` | exit 0; all existing options listed (`--rpi`, `--no-build-application`, `--no-sign-application`, `--no-build-installer`, `--no-sign-installer`) |
| Missing submodule error | temp copy of `make.py` without `qt-creator/`; `--no-sign-application --no-sign-installer` | exit 1 with explicit "qt-creator submodule is not initialized ..." message (no `FileNotFoundError`) |
| Version parsing | `get_ideversion()` against a fixture containing the pinned branding file, and against the initialized submodule | `4.0.9`; missing branding exits cleanly with an explicit error |
| Missing Qt guard | temp copy with valid branding, no qmake on `PATH`, and the Windows `find_windows_qt_bases` fallback suppressed in-process so no candidate root exists | exit 1 with explicit "Qt not found ... add its bin directory to PATH" message |
| Toolchain discovery (default PATH, no qmake) | `find_qtdir`/`find_mingwdir`/`find_cmakedir`/`find_ninjadir`/`find_ifdir` + `get_ideversion` in a fresh process | auto-fallback resolves `D:\QT\6.5.3\mingw_64`, `D:\QT\Tools\mingw1120_64`, `D:\QT\Tools\CMake_64`, `D:\QT\Tools\Ninja`, `D:\QT\Tools\QtInstallerFramework\4.7`; version `4.0.9` |
| Toolchain discovery (explicit `QTDIR`) | same calls with `QTDIR=D:\QT\6.5.3\mingw_64` | same resolved paths |
| Windows build command assembly | temp copy of `make.py` with `os.system` stubbed to record calls; `--no-sign-application --no-sign-installer` executed | records CMake configure with Qt 6.5.3/MinGW 11.2/IFW 4.7 paths and installer names `canmv-ide-windows-4.0.9` + `canmv-ide-windows-4.0.9-installer-archive.7z`; no compiler/build was run |
| Python lint | `ruff check --isolated --select E4,E7,E9,F make.py` (ruff 0.17.7) | 0 errors after splitting the multi-import line and one-line `if`/`return` blocks |
| `package.ps1` syntax | PowerShell AST parse | 0 parse errors |
| `package.ps1` auto-detection | `pwsh -NoProfile -File .\package.ps1 -DryRun` | exit 0; resolved version 4.0.9, Qt 6.5.3, IFW 4.7, CMake 3.30.5, Python 3.13.11, build dir, installer/archive paths (see §3.3) |
| `package.ps1` explicit args | `-QtDir ... -IfwDir ... -DryRun` | exit 0 |
| `package.ps1` error paths | invalid `-QtDir`; non-dry-run without a configured build tree | exit 1 with explicit errors |
| `package.ps1` end-to-end flow (fake build) | temp CMake project installing dummy `bin/lib/share` + stub `packageIfw.py`; `package.ps1 -BuildDir <temp> -QtDir ... -IfwDir ...` | exit 0; `install\share\qtcreator\translations` copied; `archivegen` created `canmv-ide-windows-4.0.9-installer-archive.7z`; stub `packageIfw.py` received `-i ...\QtInstallerFramework\4.7 -v 4.0.9 -a canmv-ide-windows-4.0.9-installer-archive.7z canmv-ide-4.0.9`. Real `binarycreator`/IFW installer not run. |
| Workflow YAML | PyYAML `safe_load` on `main.yml`, `commit.yml` | valid YAML |
| Changelog JSON | `python -m json.tool .github/workflows/changelog.json` | valid JSON |
| Submodule state | `git submodule status --recursive` | `qt-creator` at `47e7d55b...` (`heads/k230`); nested submodules uninitialized as documented above |

### 7.2 Not verified in this change

- **Baseline build (T00):** not run by the infra task; run by Lead and recorded
  as passed in §3.2 (648 targets, 0 errors, 12 warning lines;
  `canmv_ide/build/baseline-build.log`).
- **Final install/package build:** no completed `build/install/` tree or
  `build/canmv-ide-*` installer/archive existed at the time of writing; the
  final installer/package artifacts and any post-fix rebuild are subject to
  Lead's wrap-up.
- **Real installer creation:** `packageIfw.py`/`binarycreator` against the real
  IDE install tree were not executed (no completed install tree). Only the
  `package.ps1` flow with a fake project and stub `packageIfw.py` was
  exercised; real IFW installer output is unverified.
- **IDE launch/UI smoke test:** not run.
- **CI on GitHub:** not executed; action version upgrades, `install-qt-action`
  resolution of Qt 6.5.3/tools, signing, release creation and changelog
  generation are unverified on hosted runners.
- **Code signing/notarization:** not run (no certificates/secrets used here).
- **Linux, macOS, Raspberry Pi builds:** not run.
- **Hardware tests:** BLOCKED (no board/firmware attached); includes
  bootloader/DFU/firmware update, flash erase, bricked-board recovery and
  camera registration; see §7.3.
- **Protocol/timeout/frame-assembly tests:** covered offline by (a) the
  pure-Python reference model in `tests/` (45 cases; model only, not production
  C++) and (b) the production C++ Qt Test target in `tests/cpp/` (20 functional
  tests; QtTest Totals 22 including init/cleanup; compiles real
  transport/IO/decoder/shutdown gate/connect open flow with fake devices, no
  hardware). Zero findings there does not replace hardware acceptance.

### 7.3 BLOCKED items (no hardware)

The following acceptance items from the review plan are **BLOCKED** in this
environment because no K230 board/firmware/known-good camera setup is attached.
They must not be marked PASS; record real hardware setup, firmware version,
IDE build and logs when executed:

| Area | BLOCKED items |
|---|---|
| Connection | Connect/disconnect 100 rounds, hot-plug, occupied port, unresponsive board, no permanent Busy state |
| Run/stop | Minimal script, continuous log, camera example 200 rounds; Stop acknowledged promptly; no duplicate run |
| Image | 30-minute high-resolution preview, 4-hour common load, bounded queue/memory, recording of actual resolution/FPS/memory |
| Exception recovery | Unplug during preview/upload, board reboot, backend exit; UI survives; stale results do not contaminate a new session; no automatic replay of side-effecting scripts |
| File integrity | Upload interruption/reconnect/slow storage; no false success; user files not silently overwritten/deleted |
| Exit | Idle/connected/uploading/stopping × 20 rounds; **no hard close deadline** — shutdown must wait for owned worker threads to exit (notice after 1.5 s), no leftover process; save prompt |
| Platform | Windows DPI/multi-monitor, macOS Intel/ARM, Linux language/port permissions; each recorded separately |
| Protocol/runtime | Legacy/v2 negotiation, serial handshake, actual image frame timing; firmware update flows are disabled in this build (see below) |
| Firmware update / bootloader / DFU | Disabled at compile time (`OPENMV_BOOTLOADER_UPDATE_ENABLED 0`): `-auto_update`/`-auto_erase` only warn + normal connection; no flash/erase; no bricked-board recovery flow. Hardware validation is **BLOCKED** (unsupported by design). |
| Camera registration | Disabled at compile time (`OPENMV_CAM_REGISTRATION_ENABLED 0`): `-form_key` only warns; no OpenMV cloud registration request. **BLOCKED / not applicable**. |
| New-plugin comparison (T02) | Build/run the official VS Code extension against the user's firmware and compare with the old IDE. **Route/scope choice**, not a technical blocker: the official `kendryte/canmv-vscode-extension` repository is available, but T02 comparison/migration is deferred outside this old-IDE reliability round (shown as BLOCKED in the acceptance matrix because it was not executed here). |

No firmware flashing, boot-script modification, board file deletion or user
hardware-control execution is performed by the tests described here; the K230
build disables firmware update/recovery and camera registration (see §3.5).

## 8. Test method

1. **Static / configuration checks (no build):**
   - `python -m py_compile make.py`
   - `pwsh -NoProfile -File .\package.ps1 -DryRun`
   - YAML parse of `.github/workflows/main.yml` and `commit.yml`; JSON parse of
     `changelog.json`
   - `git submodule status --recursive` and `git rev-parse` checks of the
     baseline commits
   - error-path checks: missing submodule, missing Qt, invalid `-QtDir`,
     unconfigured build tree
2. **Baseline build (T00, Lead) and final wrap-up:**
   - T00 baseline: `python make.py --no-sign-application --no-sign-installer`
     on Windows with Qt 6.5.3 `mingw_64\bin` on `PATH` (or auto-detected);
     recorded in §3.2 (648/648 targets, 0 errors, 12 warnings; log
     `canmv_ide/build/baseline-build.log`).
   - Final wrap-up (Lead): run the post-fix build/installer package, record the
     final command, exit code, log, and artifact paths/sizes/checksums; launch
     `build\bin\canmvide.exe` (or `build\install\bin\canmvide.exe` after
     packaging) and record a smoke-test result (no board required).
   - Do not present the T00 compile as a UI/hardware test; record the actual
     smoke-test command/output before calling it verified.
3. **Offline protocol/unit tests and static checks:**
   - `python scripts\verify.py` — lint (ruff + cppcheck), pure-Python reference
     model (`tests/run_tests.py`, 45 cases), and the production C++ Qt Test
     target (`tests/cpp`, 20 functional tests / QtTest Totals 22;
     `--skip-cpp-tests` if no Qt toolchain).
   - `python scripts\cpp_tests.py` builds `tests/cpp` and runs it with
     `QT_QPA_PLATFORM=offscreen`; it requires **this run's**
     `build/tests-cpp/qt-test-results.txt`, verifies the `Totals:` line and that
     all 20 key tests + `initTestCase`/`cleanupTestCase` actually PASS, and
     FAILs on missing/unparseable results or missing key tests (N2 logic; key
     list follows N1 follow-up tests). Log: `build/lint/cpp-tests.log`; negative
     checks: `build/n2-neg-*.log`.
   - C++ tests compile the production transport/IO/decoder/shutdown-gate sources
     and use fake byte/signal transports to cover R1 display starvation, R2
     over-budget worker shutdown, R3 protocol-marker resync (including a late
     tail after the old drain window and marker-required reopen), and R4 normal
     multi-chunk/MTU/budget/cancel paths. They do **not** constitute hardware
     acceptance and the Python model is **not** production C++.
   - static analysis/lint for the touched plugin files; a clean build alone is
     not proof of absence of defects.
4. **Hardware acceptance (BLOCKED until a board/firmware is available):**
   - use the acceptance matrix in §7.3 and the plan's reporting format
     (task ID, baseline, code facts, design, files/commit, commands + actual
     output, unrun/BLOCKED items, rollback, next step)

Reporting rule: a command result is only "passed" if it was actually run and
its output/log is retained. Items without hardware or a run log are
"not run"/"BLOCKED".

## 9. Known limitations and follow-ups

1. **T00 baseline and final post-fix build recorded; hardware tests BLOCKED.**
   Baseline log `canmv_ide/build/baseline-build.log`: 648 targets, 0 errors,
   12 warning lines (3 upstream `QtCreatorPchGui` invalid-PCH warnings — fixed
   by `SKIP_PCH` on the app target — and 9 OpenMV plugin warnings cleared by the
   follow-up fixes). The R1–R4 rebuild and installer completed with exit 0 and
   `0` warning / `0` error lines in
   `canmv_ide/build/make-final-n1d.log`; artifacts, checksums and test
   evidence are in §10 and `docs/fix-report.md`. This is a **candidate build**,
   not a stable release; actual UI and hardware acceptance remains **BLOCKED**
   (no board/firmware in this environment).
2. **CI not executed.** Verify the first GitHub run; in particular
   `install-qt-action` with Qt 6.5.3 + `tools_mingw90`/`tools_ifw`, the
   unsigned/signed Windows branches, release asset naming and changelog config.
3. **`make.py` vs `package.ps1` differences:** translations copy and installer
   output base name differ; preserved intentionally (see §4). Do not silently
   change output names without updating CI/release docs.
4. **Legacy payload and metadata:** installer still includes OpenMV firmware,
   drivers and OpenMV-named package metadata; a product/legal cleanup is a
   separate change, not part of the reliability baseline.
5. **Full third-party license audit** remains a release gate (§6).
6. **Nested submodules** (`qlitehtml`, `qbs`, `perfparser`, `googletest`) are
   uninitialized in the baseline checkout; default build does not need them,
   but enabling `BUILD_QBS=ON`, tests or those plugins requires initializing
   them (and re-checking the build).
7. **K230 feature gates / CLI:** bootloader/DFU/firmware update and camera
   registration are intentionally disabled (`OPENMV_BOOTLOADER_UPDATE_ENABLED 0`,
   `OPENMV_CAM_REGISTRATION_ENABLED 0`). `-auto_update`/`-auto_erase`/
   `-form_key` are parsed but only warn and fall back to a normal connection;
   `-auto_bootloader` does not exist; `-auto_connect` does not apply
   `-auto_update`. `OpenMV.json.in` option metadata marks them unsupported.
   Hardware verification of those upstream flows is BLOCKED; do not re-enable
   or advertise them without a board-test plan.

## 10. Candidate build and R1–R4 verification record

Date: 2026-12-14 (Asia/Shanghai). Host: Windows, Qt 6.5.3 `mingw_64`, MinGW
11.2.0, CMake 3.30.5, Ninja 1.12.1, Qt Installer Framework 4.7.0.
**Status: candidate build; not accepted as stable.**

Commits (independent per review item; details in `docs/fix-report.md`):

| Step | Qt submodule | Outer repository |
|---|---|---|
| Initial delivery (S01–S09) | `d662bc26` | `f1f4700` |
| R1 display starvation | `a4dc5699` | `fab626e9` |
| R2 shutdown lifecycle | `519aab95` | `f6d5d520` |
| R3 late-tail protocol resync | `0699e622` | `f923e13b` |
| R3 follow-up empty timeout / learn-MTU marker | `c50492d5` | `6449557` |
| R4 production C++ Qt Tests | — | `89fa9c98` |
| R5 docs + candidate build | — | `adcd2ed`、`a5b9792` |
| N1 marker-unsupported legacy recovery | `52764f76` | `e5d3de2` |
| N1 follow-up 1: per-attempt open result binding | `05bdb8db` | `d0098cd` |
| N1 follow-up 2: probe reason + one-shot authorization | `0ac97ce3` | `64d0c81` |
| N1 lint: open-flow member initializers | `5fb5da74` | `c643add` |
| N1 follow-up 3: open request ids + single in-flight | `2164036b` | `c072006` |
| N2 strict QtTest result-file verification | — | `75bb5ec` |
| N1 follow-up/N2 docs + final candidate build | — | commit containing this section |

Command (run from `canmv_ide/` with default environment; toolchain auto-detected):

```powershell
python make.py --no-sign-application --no-sign-installer
```

Result: **exit 0**; full log `build/make-final-n1d.log`
(1465 lines, 0 `warning:` lines, 0 `error:` lines). The build tree was installed to
`build/install` (Qt runtime deployed), archived and packaged with IFW.

| Artifact | Size | SHA-256 |
|---|---:|---|
| `build/canmv-ide-windows-4.0.9.exe` | `194.49` MB | `48A29096CB1F00C4795A334E1008E2776A60D4C1DCCA184C64DDC6B672BA453E` |
| `build/canmv-ide-windows-4.0.9-installer-archive.7z` | `162.72` MB | `3209DE586679848CE944CA772951A43BFF20A04A39993302A835EFEFB64C9457` |
| `build/lib/qtcreator/plugins/libOpenMV.dll` (also in `build/install`) | `5.61` MB | `A264FC49F5C9437501E1DB7CA1AA5BAFCC6E1108DCCAA97A7A82C5EEC50E420A` |

Smoke test (no board): `build\install\bin\canmvide.exe -list_ports` with a
minimal PATH (`C:\Windows\System32;C:\Windows`) — exit 0, empty stdout/stderr.
No GUI interaction, connection, preview, flashing or hardware behavior is
claimed by this smoke test.

Verification (logs in `build/lint/`; details in `docs/fix-report.md`):

- `python scripts\verify.py`: **PASS** —
  - lint: Python ruff 0 errors (7 files); YAML/JSON OK; cppcheck 16 changed C++
    files, **0 error / 0 warning**, 20 performance advisories (not gated; not
    cleaned per instruction, no new suppression);
  - Python reference model: 45/45 (model only; **not production C++**; its drain
    assumptions predate R3);
  - production C++ Qt Tests (`tests/cpp`): **20 functional tests pass**
    (QtTest `Totals: 22 passed, 0 failed` incl. init/cleanup; real
    transport/IO/decoder + `OpenMVShutdownGate` + `OpenMVConnectOpenFlow` driven
    via fake transports; no hardware). N2 strict runner requires this run's
    result file; negative cases (unknown filter, no result file, garbage result,
    missing key tests) all FAIL (`build/n2-neg-*.log`).
- N1: unsupported-marker recovery is explicit and unverified: plain reopen keeps
  failing and retains `syncRequired`; the Connect dialog requires the operator to
  confirm a board power-cycle before arming one unverified legacy session;
  arming still probes `QUERY_STATUS` first, is consumed at the start of each
  `open()`, and is re-required after the next written-then-closed failure
  (`build/n1-test.log`).
- N1 follow-up: every connect open attempt owns its `openResult` binding; a
  phase-1 failure after recovery confirmation returns `Failed` with the original
  error and does not enter the handshake (`connectOpenFlowSecondPhaseFailurePreservesError`,
  `build/n1a-runner.log`). Probe failures are classified: only `NoMarker` with
  the port open, not cancelled and below the discard limit may use armed legacy
  recovery; write failure, transport loss and cancellation fail and consume the
  authorization (`armedLegacyRecoveryProbeWriteFailureDoesNotOpen`,
  `armedLegacyRecoveryCancelDuringProbeDoesNotOpen`, `build/n1b-runner.log`).
- N1 follow-up 3: open requests are tagged with a process-wide monotonic id and
  strictly single-in-flight. A wait-budget timeout keeps waiting up to the
  settle window for the same operation instead of retrying; late success/failure
  is used only for the matching request; an unresolved open fails without
  queuing another open or handshaking; a later flow waits for a still-running
  prior open and ignores its stale result. Tests: late success, late failure
  (retry only after first completes), and outliving the settle window with a
  second flow ignoring the stale request (`build/n1c-test.log`,
  `build/n1c-full-test.log`, `build/n1c-runner.log`).
- Repair-before/after evidence: `build/r1-test-prefix.log` (R1 starvation
  reproduced before fix), `build/r3-test-prefix.log` (R3 late-tail test fails
  against R2 serial code), `build/r3b-test-prefix.log` (R3 follow-up empty-
  timeout/learn-MTU tests fail against the first R3 code), then
  `build/r1-test-pass.log`, `build/r2-test.log`, `build/r3-test.log`,
  `build/r3b-test.log`, `build/r4-test.log`, `build/n1-test.log`,
  `build/n1a-runner.log`, `build/n1b-runner.log`, `build/n1c-runner.log`,
  `build/n2-runner-pass.log`, `build/lint/cpp-tests.log`.
- Baseline probe against `47e7d55` still reproduces exactly the S01
  `uninitMemberVar` warning (1 warning, expected FAIL) and the 3 reviewed
  suppressions do not hide it.
- `SKIP_PCH` on the app target removed the 3 upstream `QtCreatorPchGui`
  warnings; the candidate build reaches 0 warning / 0 error.

**Explicitly not claimed**: shutdown has no hard upper bound
(`OpenMVShutdownGate` waits for actual thread exit and shows a notice after
1.5s); serial `overallTimer` is a read-phase timeout, not an end-to-end
transaction deadline; start/stop remain synchronous control flow with bounded
wait helpers, not a complete asynchronous state machine. Legacy recovery for
firmware without `QUERY_STATUS` is explicitly **unverified**; reconnect or
power-cycle alone is not treated as proof, the one-shot authorization is
consumed at the start of each `open()`, and only a `NoMarker` probe with the
port still open and not cancelled may fall back; probe write failure, transport
loss and cancellation return failure. Open requests are identity-tagged and
strictly single-in-flight: a wait-budget timeout waits for the same operation
within the settle window instead of queuing a retry; unresolved opens fail
without a queued reopen; stale results from older requests are ignored. The
connect control flow is tested via `OpenMVConnectOpenFlow` + fake devices;
actual dialog clicks, a permanently stuck real USB open and real driver timing
remain for GUI/real-board acceptance. Remaining nested-event-loop reentrancy
risks are documented in `docs/fix-report.md` §5/§8.

Still **not run / BLOCKED**: real-board connect/preview/stop/disconnect/exit
tests, I/O integrity and reconnect stress, firmware validation of the 0x8D
marker, bootloader/DFU/firmware/registration flows, T02 migration (route/scope
choice; official VS Code extension is available), CI runs on GitHub,
macOS/Linux builds, installer silent-install test, code signing and full GUI
shutdown. See `docs/fix-report.md` for the full list, residual risks and
rollback.
