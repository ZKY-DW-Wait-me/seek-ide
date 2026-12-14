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

```powershell
$env:Path = 'D:\QT\6.5.3\mingw_64\bin;D:\QT\Tools\mingw1120_64\bin;D:\QT\Tools\CMake_64\bin;D:\QT\Tools\Ninja;' + $env:Path
$env:QT_QPA_PLATFORM = 'offscreen'
cmake -S tests/cpp -B build/tests-cpp -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_PREFIX_PATH=D:/QT/6.5.3/mingw_64
cmake --build build/tests-cpp
.\build\tests-cpp\tst_openmv_production.exe
```

Logs from the R1–R4 runs are kept under `build/r1-test-*.log`,
`build/r2-test-*.log`, `build/r3-test-*.log`, `build/r4-test-*.log`
(`build/` is gitignored).

## Scope limits

- No hardware: real board connect/preview/start/stop/reconnect, bootloader/DFU,
  camera registration and actual USB timing remain **BLOCKED**.
- The fake device models the documented request/response stream, including
  delayed stale bytes and the `USBDBG_QUERY_STATUS` (0x8D) / `0xFFEEBBAA`
  resynchronization marker used by the official CanMV VS Code extension.
- Tests run in the host GUI/Qt event loop; they do not prove Qt Creator core
  plugin-manager unload behavior beyond the shutdown gate contract.
