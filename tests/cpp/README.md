# Production C++ Qt Test suite (OpenMV transport / IO / decoder)

These tests compile and execute the **production C++ translation units** from
`qt-creator/src/plugins/openmv/`:

- `openmvpluginserialport.cpp` — serial worker, read loop, typed command results
- `openmvpluginio.cpp` — command queue, frame assembly, decode mailbox, decoder thread
- `tools/myqserialportinfo.cpp` — port enumeration helper
- `openmvpluginshutdown.cpp` — shutdown gate (added with R2)

A **fake transport/device** replaces the real USB serial device at an injected
seam (`OpenMVPluginSerialPort` transport factory / `InertTransportTag`). The
production `OpenMVPluginIO`, `OpenMVFrameDecoder` and serial worker execute
unchanged (apart from an `OPENMV_TESTING`-only decode-delay hook used to make a
backlog deterministic). No board or real serial port is touched.

This suite is separate from `tests/usbdbg_model.py` + `test_usbdbg_protocol.py`:
those are a pure-Python reference model and **do not load Qt or production C++**;
they are not a production regression gate.

## Build and run (Windows, Qt 6.5.3 mingw_64)

Recommended runner (auto-detects Qt/CMake/Ninja and writes `build/lint/cpp-tests.log`):

```powershell
cd D:\vscode\project_canmv_ide\canmv_ide
python scripts\cpp_tests.py
# verify.py also runs this target by default; --skip-cpp-tests opts out
python scripts\verify.py
```

Manual equivalent:

```powershell
$env:Path = 'D:\QT\6.5.3\mingw_64\bin;D:\QT\Tools\mingw1120_64\bin;D:\QT\Tools\CMake_64\bin;D:\QT\Tools\Ninja;' + $env:Path
$env:QT_QPA_PLATFORM = 'offscreen'
cmake -S tests/cpp -B build/tests-cpp -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_PREFIX_PATH=D:/QT/6.5.3/mingw_64
cmake --build build/tests-cpp
.\build\tests-cpp\tst_openmv_production.exe
```

## Coverage (13 functional test functions; QtTest reports `Totals: 15 passed` including `initTestCase`/`cleanupTestCase`)

| Requirement | Tests |
|---|---|
| R1 display starvation / mailbox bound / stale epoch | `continuousInputStillDisplaysCompletedFrame`, `staleEpochResultIsDropped` |
| R2 safe shutdown gate + over-budget production workers | `shutdownGateWaitsForUncooperativeWorker`, `shutdownGateCompletesAsynchronouslyWhenIdle`, `overBudgetSerialWorkerDefersShutdownUntilThreadStops`, `overBudgetDecoderDefersShutdownUntilThreadStops` |
| R3 late frame tail resync + failure/reopen marker contract | `lateFrameTailAfterDrainWindowIsResynchronized`, `resyncFailureClosesPortAndReopenRequiresStatusMarker` |
| R3 follow-up (empty timeout / learn-MTU failure) | `emptyResponseTimeoutRequiresStatusMarkerOnReopen`, `learnMtuCancelRequiresStatusMarkerOnReopen` |
| R4 production parser/decoder/transport paths | `learnedMtuMultiChunkFrameRoundTrip`, `oversizedFrameChunkCountIsRejectedBeforeAnyDump`, `cancelledCommandClosesPortAndNextOpenRequiresMarker` |

The R1 test uses the `OPENMV_TESTING`-only decode-delay hook so decode is
deterministically slower than the frame feed; all other behavior is the
unmodified production code path. The R3 tests use the protocol marker defined
by the official `kendryte/canmv-vscode-extension` backend: `USBDBG_QUERY_STATUS`
(0x8D) replies with little-endian `0xFFEEBBAA` (`AA BB EE FF`) and the host
scans for it while discarding stale bytes before it
(`native/go/internal/usbdbg/board.go` `Sync()`; `native/go/internal/boardprotocol/protocol.go`
`Negotiate()`).

Evidence logs from the implementation rounds: `build/r1-test-prefix.log`
(R1 regression fails before the fix), `build/r1-test-pass.log`,
`build/r2-test.log`, `build/r3-test-prefix.log` (R3 fails against R2 serial
code), `build/r3-test.log`, `build/r4-test.log`, `build/r3b-test-prefix.log`
(R3 follow-up empty-timeout/learn-MTU tests fail against the first R3 commit),
`build/r3b-test.log`, `build/lint/cpp-tests.log` (`build/` is gitignored).

## Scope limits

- No hardware: real board connect/preview/start/stop/reconnect, bootloader/DFU,
  camera registration and actual USB timing remain **BLOCKED**. Passing these
  tests is not hardware acceptance.
- The fake device models the documented request/response stream, including
  delayed stale bytes and the `USBDBG_QUERY_STATUS` (0x8D) / `0xFFEEBBAA`
  resynchronization marker used by the official CanMV VS Code extension.
- `OpenMVPlugin::aboutToShutdown` itself is not linked into this target (it
  pulls in Qt Creator core). The shutdown contract is exercised through the
  production `OpenMVShutdownGate` + production serial/decoder workers; the
  plugin wiring (gate started after disconnectDone, `finishShutdown` double
  check) is compile-verified in the IDE build.
- Tests run in the host Qt event loop; they do not prove Qt Creator core
  plugin-manager unload behavior beyond the gate contract (the gate never
  signals completion while a worker reports `isRunning()`).
