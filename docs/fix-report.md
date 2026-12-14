# CanMV K230 IDE — 候选交付与 R1–R4 复审修复报告

日期：2026-12-14（Asia/Shanghai）
状态：**候选构建（candidate），未实机验收，不作为稳定版发布。**
基线：外层 `kendryte/canmv_ide@9a80ffe`（分支 `k230`），子模块 `qt-creator @ 47e7d55`
范围：上一轮 S01–S09 修复的交付，加上《CanMV_修复交付二次审阅.md》要求的 **R1–R4** 以及 R5 文档表述修正。暂不清理 performance advisory，不扩展功能，未做 T02 迁移。

> 本报告只把“实际运行过且留有日志”的结果标为通过；没有板卡的项一律 **BLOCKED**，不以 Python 模型、编译、fake transport 测试或 `-list_ports` 冒烟替代实机验收。

## 1. 交付状态与提交

| 步骤 | 子模块 `qt-creator` | 外层 `canmv_ide` | 说明 |
|---|---|---|---|
| 首轮交付 | `d662bc26` | `f1f4700` | S01–S09；二次审阅判定为候选、不能验收为稳定版 |
| R1 | `a4dc5699` | `fab626e9` | 修复 `frameDecoded` 显示饥饿；新增生产 C++ Qt Test 基础设施 |
| R2 | `519aab95` | `f6d5d520` | 线程未退出时的安全关闭契约（`OpenMVShutdownGate`） |
| R3 | `0699e622` | `f923e13b` | 迟到帧尾部：`QUERY_STATUS` 标记重同步 + 失败关闭/重开需标记 |
| R3 follow-up | `c50492d5` | `6449557` | 复审发现：空响应超时与 learnMTU 失败/取消关闭后也要置 `m_syncRequired`；补 2 个 fake-device 测试 |
| R4 | （未改生产代码） | `89fa9c98` | 扩充生产 C++ Qt Test；`scripts/cpp_tests.py` + `verify.py` 接入；范围声明修正 |
| R5 | （未改生产代码） | `adcd2ed` + 本报告所在后续提交 | 文档“硬上限/完整状态机/事务总超时”等表述修正、R3 follow-up 与最终构建记录 |

- 本轮所有提交均为本地提交，未 `git push`。
- R1–R4 每项独立提交（子模块修复 + 外层指针/测试/脚本分别提交）。
- 官方 `kendryte/canmv-vscode-extension` 已在 GitHub 提供；T02 对比/迁移是**路线/范围选择**（本轮继续旧 IDE 修复），不是技术性 BLOCKED，但本轮未执行，验收矩阵中仍列为未执行。

## 2. 核实事实（二次审阅 + 源码复核）

- R1：`frameDecoded` 在 `m_hasPendingFrame` 时直接派发 pending 并 `return`，当前会话刚完成的有效结果不显示；连续输入快于解码时可能长期无 `frameBufferData`。生产 C++ Qt Test 在修复前复现：20 帧连续输入下首次显示发生在输入停止后（`framesStartedAtFirstDisplay=20/20`，见 `build/r1-test-prefix.log`）。
- R2：原 `aboutToShutdown` 的 5s watchdog 在 `shutdownThread`/解码线程超时后仍调用 `asynchronousShutdownFinished()`；Qt Creator 随后 `deleteAll()` 删除插件并卸载模块，若 worker 线程仍执行插件代码则不安全。原测试目标未覆盖该契约。
- R3：`drainInput` 的 quiet/max 窗口只是“有限时间内丢弃字节”，USBDBG 帧响应没有帧头/序号/标记，旧帧尾部晚于窗口到达时会被下一次回复读取；`drainInput` 不能证明对齐。官方 `kendryte/canmv-vscode-extension` 的 `board.go` 明确实现了 `USBDBG_QUERY_STATUS (0x8D)` → `0xFFEEBBAA` 标记的 `Sync()`，并在 `Negotiate()` 注释说明重连时帧尾部/REPL 残留会污染固定长度读取。
- R4：原 45 项为纯 Python 参考模型（`tests/README.md` 已声明不加载 Qt/生产 C++），不能作为生产协议回归；缺少编译生产 C++ 的 Qt Test。
- R5：原文档把 `overallTimer` 描述为 overall deadline/总超时，但它在读循环开始时才启动，不覆盖之前写入/等待；`aboutToShutdown` 曾被称为硬上限/watchdog；Start/Stop 是有界同步控制流程，不是完整异步状态机。以上表述已在本轮修正。
- 首轮已确认并保留的事实：基线构建 648 targets/0 error/12 warning；S01 由基线 cppcheck 复现；K230 构建显式禁用 bootloader/DFU/固件刷写与相机注册（`OPENMV_BOOTLOADER_UPDATE_ENABLED 0`、`OPENMV_CAM_REGISTRATION_ENABLED 0`），这是明确的行为变化而不是功能修复。

## 3. R1–R4 修复与测试

### R1 — `frameDecoded` 显示饥饿

- 修复（`openmvpluginio.cpp`）：
  1. 先展示刚完成的、属于当前 epoch 且解码成功的有效帧（`frameBufferData` + `frameBufferEmpty(false)`）；旧 epoch 结果仍丢弃。
  2. 随后派发最新 pending（只覆盖尚未开始解码的 pending；旧 epoch pending 丢弃）；in-flight 解码从不被打断。
  3. 无有效结果显示时仍发 `frameBufferEmpty(true)`；mailbox 仍为 1 in-flight + 1 pending（`pendingDecodeFrameCount()` 恒为 0/1）。
- 测试（`tests/cpp/tst_openmv_production.cpp`）：
  - `continuousInputStillDisplaysCompletedFrame`：20 帧、5ms 输入、80ms 解码（`OPENMV_TESTING` 专用延迟钩子，仅测试目标定义）；断言首次 `frameBufferData` 发生输入停止前、观测到 pending、pending/in-flight 不超过 1、显示帧数小于输入帧数、最后显示第 20 帧。
  - `staleEpochResultIsDropped`：`invalidateFrames()` 后的旧结果不显示。
- 证据：`build/r1-test-prefix.log`（修复前失败：`first display only happened after input stopped`）、`build/r1-test-pass.log`（4/4 通过）。

### R2 — 线程超时未退出时的插件关闭生命周期

- 修复：
  - 新增 `OpenMVShutdownGate`（`openmvpluginshutdown.{h,cpp}`）：`start()` 非阻塞请求停止并轮询 `isRunning()`；**只有所有 worker 都报告未运行才发出一次 `allStopped()`**；超过 1.5s 仅发出 `waitNotice`（并再次请求停止），不会替调用方完成关闭；`allStopped` 永远异步发出（不在 `start()` 内同步发出）。
  - `OpenMVPlugin::aboutToShutdown` 移除“5s watchdog 强制完成”；先取消/失效帧、完成有界 disconnect（关门仍需 transport），再启动 gate；`finishShutdown` 双重检查 `runningShutdownWorkers()`，只要还有线程运行就继续等待，不调用 `asynchronousShutdownFinished()`；等待超过 1.5s 时通过非模态提示框 + `MessageManager::writeFlashing` + 日志提示用户。始终返回 `AsynchronousShutdown`，不强制终止线程。
  - 串口 wrapper 新增 `requestShutdown()`/`isWorkerRunning()`，`shutdownThread()` 返回 true 仅当线程真正停止；解码器新增 `requestDecoderShutdown()`/`isDecoderRunning()`，`shutdownDecoder()` 返回 true 仅当线程真正停止；扫描线程提取 `requestSerialScanStop()`/`isSerialScanRunning()`。线程退出仍依赖 `worker::destroyed → thread::quit` 的 `DirectConnection` 与 `QPointer`。
  - 测试 seam：`OpenMVPluginSerialPort` 支持 transport factory 注入；fake byte 设备模拟阻塞 `open()` 与慢解码。
- 测试：
  - `shutdownGateWaitsForUncooperativeWorker`：worker 线程阻塞，gate 发出 waitNotice、持续 100ms+ 不完成；释放线程后才完成一次。
  - `shutdownGateCompletesAsynchronouslyWhenIdle`：完成异步且恰好一次。
  - `overBudgetSerialWorkerDefersShutdownUntilThreadStops`：真实串口 worker 在 fake 设备阻塞 `open()` 400ms；`shutdownThread(50)` 返回 false、线程仍运行、fake 设备/worker 尚未销毁；gate 等线程真正退出后才完成。
  - `overBudgetDecoderDefersShutdownUntilThreadStops`：真实解码线程执行 400ms 慢解码；`shutdownDecoder(50)` 返回 false、线程仍运行；gate 等其退出后才完成。
- 证据：`build/r2-test.log`（8/8 通过，含 R1）。
- **边界/限制**：`OpenMVPlugin::aboutToShutdown` 本身依赖 Qt Creator 核心，未链接进独立 Qt Test；测试覆盖的是生产 `OpenMVShutdownGate` 与生产串口/解码线程，插件接线由 IDE 构建与代码审阅验证。若 worker 永不退出，IDE 关闭将保持等待并提示（可用任务管理器结束进程）；没有“硬时限”，也不使用 `QThread::terminate`。

### R3 — 迟到帧尾部的协议级恢复

- 协议依据（外部资料，作为设计依据；非运行时信任输入）：
  - 官方 `kendryte/canmv-vscode-extension`：`native/go/internal/usbdbg/board.go` 定义 `CmdQueryStatus = 0x8D`、`queryStatusMagic = 0xFFEEBBAA`，`Sync()` 发送 `30 8D 00000000`，读取并丢弃旧字节直到 4 字节小端标记 `AA BB EE FF`；注释明确用于丢弃帧尾部/REPL 残留。
  - `native/go/internal/boardprotocol/protocol.go` 的 `Negotiate()` 注释说明重连时残留帧尾部会污染固定长度读取，因此先 `Sync()`。
  - 仓库快照：`https://github.com/kendryte/canmv-vscode-extension`（`main` 树 `f75821a2f3cd747a806c403fbdb17384209813e0`）。
- 修复（`openmvpluginserialport.{h,cpp}`）：
  - 移除 `drainInput` 及 `SERIAL_DRAIN_*`；新增 `resyncStream()`：发送 `QUERY_STATUS`，扫描 `AA BB EE FF`，丢弃之前旧字节（最多 512KiB，idle 1s / max 3s），看到标记才算对齐；标记后若同一读块内有多余字节，记录并丢弃（此时尚未发下一命令）。
  - `FRAME_DUMP` 短/停顿：先重同步；成功才报 `TimedOut`（IO 可恢复地中止当前帧），失败则关闭端口报 `Disconnected`（IO fatal）。
  - `abortOkay`（TX_BUF）停顿：仅重同步成功才返回 `Partial` 并保持端口；失败关闭端口报 `Disconnected`。
  - 响应长度超出预期：视为失步，不把前 N 字节当有效回复；重同步成功返回 `TimedOut`，失败关闭端口报 `Disconnected`。
  - **任何在命令写出后关闭端口的失败路径**都会设置 `m_syncRequired`：取消/写失败、非空部分失败、空响应超时、learnMTU 失败或取消（已尝试写出探测包）、重同步失败，以及响应超长视为失步。下一次 `open()` 必须先通过 `QUERY_STATUS` 标记探测才允许继续；若设备不回应标记，`open` 失败并提示重连/重新上电。**不把 close/open 当成天然重同步**。（R3 follow-up `c50492d5` 补齐了空响应超时与 learnMTU 的遗漏；取消发生在任何 learnMTU 写入之前仍视为干净关闭。）
- 测试（fake byte 设备，严格按 due 时间与顺序交付，模拟晚到尾部）：
  - `lateFrameTailAfterDrainWindowIsResynchronized`：FRAME_DUMP 只有 4/16 字节；晚到尾部在 +400ms（旧 quiet 50ms / max 300ms 窗口之后）到达，随后是标记；主机在 ~200ms stall 后发 QUERY_STATUS，扫描丢弃 8 字节尾部、看到标记后返回 `TimedOut`；随后 FW_VERSION 立即返回，读到正确 12 字节；无重开（`openCount==1`）。
  - `resyncFailureClosesPortAndReopenRequiresStatusMarker`：设备不回应标记 → 关闭端口、`Disconnected`；后续命令不再写入（fake 未收到 FW_VERSION）；重新 `open` 仍失败；设备开始回应标记后 `open` 成功并读正确版本。
  - `emptyResponseTimeoutRequiresStatusMarkerOnReopen`（R3 follow-up）：普通命令 150ms 空响应超时 → 关闭端口；无标记重开被拒绝；标记确认后重开成功并可读正确版本。
  - `learnMtuCancelRequiresStatusMarkerOnReopen`（R3 follow-up）：learnMTU 已写出探测包后取消 → 关闭端口；无标记重开被拒绝；标记确认后重开成功并可读正确版本。
  - 修复前对照：`build/r3-test-prefix.log`（R2 串口代码）失败（旧 drain 在 ~276ms 返回、状态 `TimedOut` 而非 `Disconnected`）；`build/r3b-test-prefix.log`（R3 首版）失败（空超时/learnMTU 取消后无标记重开被错误接受）。
- 证据：`build/r3-test.log`（10/10 通过）、`build/r3b-test.log`（15/15，含 init/cleanup；13 个功能测试）。
- **限制**：`0x8D` 标记能力来自官方扩展实现与协议描述，未在本环境用真实 K230 固件验证；若旧固件不支持该标记，任何“已写出命令后关闭端口”的失败（帧超时、取消、空响应超时、learnMTU 失败/取消、非空部分失败、重同步失败）之后的恢复都会走“关闭 + 重开需标记/提示”，这是安全降级而非已证明的自动恢复；不支持标记且仍有迟到字节时可能需重新插拔/上电。实机 BLOCKED。

### R4 — 调用生产 C++ 的 Qt Test / fake transport 测试

- 新增 `tests/cpp/`：独立 CMake 目标，编译生产 `openmvpluginserialport.cpp`、`openmvpluginio.cpp`、`openmvpluginshutdown.cpp`、`tools/myqserialportinfo.cpp`；`OPENMV_TESTING` 仅用于测试目标（decode 延迟钩子），生产插件不定义。
- Fake：
  - `FakeIoTransport`：信号级 fake（inert transport shell，无工作线程），驱动真实 `OpenMVPluginIO` + `OpenMVFrameDecoder`。
  - `FakeSerialDevice`：字节级 fake（transport factory 注入），驱动真实串口 worker 的读取/超时/取消/重同步逻辑；支持阻塞 `open()` 以测试超预算关闭。
- `scripts/cpp_tests.py`：自动发现 Qt/CMake/Ninja/MinGW，构建并以 `QT_QPA_PLATFORM=offscreen` 运行，日志 `build/lint/cpp-tests.log`；`verify.py` 默认三阶段：lint → Python 参考模型 → 生产 C++ Qt Test（可 `--skip-cpp-tests`）。
- 当前 13 个功能测试函数（QtTest 输出 `Totals: 15 passed`，含 `initTestCase`/`cleanupTestCase`）：
  - R1：`continuousInputStillDisplaysCompletedFrame`、`staleEpochResultIsDropped`
  - R2：`shutdownGateWaitsForUncooperativeWorker`、`shutdownGateCompletesAsynchronouslyWhenIdle`、`overBudgetSerialWorkerDefersShutdownUntilThreadStops`、`overBudgetDecoderDefersShutdownUntilThreadStops`
  - R3：`lateFrameTailAfterDrainWindowIsResynchronized`、`resyncFailureClosesPortAndReopenRequiresStatusMarker`
  - R3 follow-up：`emptyResponseTimeoutRequiresStatusMarkerOnReopen`、`learnMtuCancelRequiresStatusMarkerOnReopen`
  - R4：`learnedMtuMultiChunkFrameRoundTrip`、`oversizedFrameChunkCountIsRejectedBeforeAnyDump`、`cancelledCommandClosesPortAndNextOpenRequiresMarker`
- 范围声明：Python 45 项仍是参考模型；`tests/README.md` 已明确它**不是生产 C++/Qt 回归**，且其旧 drain 与旧 R1 mailbox 语义落后于生产；生产 C++ 以 `tests/cpp/` 为准。`tests/usbdbg_model.py` 的相关注释也已标明“历史 R1 前行为，不代表生产”。
- 证据：`build/r4-test.log`（QtTest `Totals: 13 passed`）、`build/r3b-test.log`（QtTest `Totals: 15 passed, 0 failed`；13 个功能测试）、`build/r3b-test-prefix.log`（follow-up 修复前两项失败）、`build/lint/cpp-tests.log`、`build/r4-verify-stdout.log` / 最终 verify 日志（PASS）。

### 首轮 S01–S09（保留，见前序提交 `d662bc26`）

- S01 成员初始化/CLI 校验；S02 读循环（读阶段超时、10ms 非忙等、可取消、typed status、drain→R3 已替换）；S03 Start/Stop/Disconnect 有界同步；S04/S08 帧预算/组装/失败计数/epoch；S05 独立解码线程/QPixmap 归 GUI/histogram 节流/mailbox；S06 关闭生命周期（R2 已重构）、`saveFileOverSerial` workingDone/中止；S07 轻量枚举/缓存/诊断/重试上限；S09 构建/CI/文档/lint/测试；以及 PCH、死代码、拼写、模板路径等修复。
- R5 同步修正：不再把首轮的“5s 硬上限/watchdog”“overall 总超时”“15s 总预算”等表述当作已证明的硬保证；见 §5。

## 4. 实际命令与结果

### 4.1 生产 C++ Qt Test（修复前后对照）

```powershell
cd D:\vscode\project_canmv_ide\canmv_ide
python scripts\cpp_tests.py
python scripts\verify.py
```

| 运行 | 结果 | 日志 |
|---|---|---|
| R1 修复前（旧 `frameDecoded`） | 失败：`framesStartedAtFirstDisplay=20/20`，首次显示只在输入停止后 | `build/r1-test-prefix.log` |
| R1 修复后 | 4/4 通过 | `build/r1-test-pass.log` |
| R2 修复后（含 R1） | 8/8 通过 | `build/r2-test.log` |
| R3 修复前（R2 串口代码 + R3 测试） | 失败：旧 drain 在 ~276ms 返回，状态 `TimedOut` 而非 `Disconnected` | `build/r3-test-prefix.log` |
| R3 修复后（含 R1/R2） | 10/10 通过 | `build/r3-test.log` |
| R4 扩充后 | 11 个功能测试全过（QtTest `Totals: 13 passed`，含 init/cleanup） | `build/r4-test.log` |
| R3 follow-up 修复前（R3 首版串口代码 + 新测试） | 2 项新测试失败：空超时/learnMTU 取消后无标记重开被错误接受 | `build/r3b-test-prefix.log` |
| R3 follow-up 修复后 | 13 个功能测试全过（QtTest `Totals: 15 passed`，含 init/cleanup） | `build/r3b-test.log` |
| 最终 `cpp_tests.py` | PASS，QtTest `15 passed / 0 failed`（13 功能 + init/cleanup） | `build/lint/cpp-tests.log` |
| 最终 `verify.py` | PASS：lint 0 error/0 warning，Python 模型 45/45，生产 C++ 13 个功能测试全过（Totals 15） | `build/lint/verify.log`、最终 verify stdout 日志 |

注：R4 后 lint 的 cppcheck 统计为 14 个改动 C++ 文件、**0 error / 0 warning / 19 performance advisory**（比 R1–R3 前的 16 条多 3 条，均为新代码的 `useInitializationList` 风格建议，按指令暂不清理；未新增 suppression）。Python ruff 7 个文件 0 error。

### 4.2 最终 IDE 构建与安装包（`make.py`）

```powershell
cd D:\vscode\project_canmv_ide\canmv_ide
python make.py --no-sign-application --no-sign-installer
```

- 结果：**exit 0**；日志 `build/make-final-r3b.log`；1468 行，0 条 `warning:`，0 条 `error:`。
- 产物（R1–R4 重新构建，未签名）：

| 产物 | 大小 | SHA-256 |
|---|---:|---|
| `build/canmv-ide-windows-4.0.9.exe` | `194.48` MB | `3181C3AA193CF18866D0DF3A3157E860C77E9F7A04AB53AA690AA885E62D4446` |
| `build/canmv-ide-windows-4.0.9-installer-archive.7z` | `162.71` MB | `EAF04FD8E18A4800CEA3612322090657213C589E26E8652A6711D510E0F09873` |
| `build/lib/qtcreator/plugins/libOpenMV.dll`（安装树同） | `5.58` MB | `7141F90B6C7CA10578562967F8CC5814723D12D61820F177471234D23507FE74` |

### 4.3 冒烟测试（无板）

`build\install\bin\canmvide.exe -list_ports`（最小 PATH）— `exit 0，stdout/stderr 为空`。
未进行 GUI 交互/连接/预览/刷写；完整 GUI 关闭路径仍未取得无人值守实测证据（BLOCKED）。

## 5. R5 表述修正（明确偏差与风险）

1. **关闭无“硬上限”**：`OpenMVShutdownGate` 在 worker 未退出时**不会**完成异步关闭；1.5s 后仅提示并继续等待。GUI `QTimer`/事件循环本身不是不可取消阻塞下的硬实时时限；若 worker 永不退出，IDE 会保持等待，需要用户手工结束进程。不得再描述为“5s 硬上限/watchdog 强制完成”。
2. **串口超时是读阶段超时**：`overallTimer` 只在读循环开始计时，不覆盖命令写入、`startWait`/`endWait`、`perCommandWait` 等；它是读阶段截止时间（frame dump 另有 200ms stall），不是端到端事务总时限。`commandTimer` 仅用于诊断 elapsed。
3. **Start/Stop 不是完整异步状态机**：当前仍是同步控制流程 + 有界 wait helper（队列/状态/停止确认/文本 drain/预览排空 + 4s 控制流预算），并轮询 `m_shuttingDown`；不是任务书意义上的完整异步状态机。仍存在嵌套 `QEventLoop` 的事件重入风险：模态对话框、`processEvents`/定时器、用户再次触发操作、关机与操作的交叉回调等；`m_working`/重试守卫/超时/`m_ignoreStaleScriptRunning` 只是降低风险，未消除。实机与人工关闭测试 BLOCKED。
4. **`-auto_update`/`-auto_erase`/`-form_key` 是行为变化**：本 K230 构建显式禁用 bootloader/DFU/固件更新与相机注册；这些参数仅解析并警告，走普通连接；不是“功能已修复”。
5. **T02**：官方 `kendryte/canmv-vscode-extension` 已提供；本轮是路线/范围选择（继续旧 IDE 路线），未做 T02 对比/迁移，不作为技术性 BLOCKED 借口。
6. **Python 模型 vs 生产 C++**：45 项 Python 模型仍保留 R3 之前的 drain/abortOkay 假设与 R1 之前的 mailbox 假设，不能写成生产协议回归通过；权威离线回归为 13 个生产 C++ Qt Test 功能函数（QtTest Totals 15，含 init/cleanup），但仍不是实机验收。

## 6. 修改文件与提交

- R1（子模块 `a4dc5699`）：`openmvpluginio.{h,cpp}`、`openmvpluginserialport.{h,cpp}`；外层 `fab626e9`：`tests/cpp/{CMakeLists.txt,README.md,tst_openmv_production.cpp,stubs/utils/hostosinfo.h,fakes/fakeiotransport.{h,cpp}}`。
- R2（子模块 `519aab95`）：`CMakeLists.txt`、`openmvplugin.{h,cpp}`、`openmvpluginio.{h,cpp}`、`openmvpluginserialport.{h,cpp}`、新增 `openmvpluginshutdown.{h,cpp}`；外层 `f6d5d520`：`tests/cpp/fakes/fakeserialdevice.{h,cpp}`、`tests/cpp/tst_openmv_production.cpp`、`tests/cpp/CMakeLists.txt`。
- R3（子模块 `0699e622`）：`openmvpluginserialport.{h,cpp}`；外层 `f923e13b`：`tests/cpp/tst_openmv_production.cpp`。
- R3 follow-up（子模块 `c50492d5`）：`openmvpluginserialport.cpp`（空响应超时与 learnMTU 失败/取消关闭后置 `m_syncRequired`）；外层 `6449557`：`tests/cpp/tst_openmv_production.cpp`（2 个新 fake-device 测试）。
- R4（外层 `89fa9c98`）：`scripts/cpp_tests.py`、`scripts/verify.py`、`scripts/README.md`、`tests/README.md`、`tests/cpp/README.md`、`tests/cpp/tst_openmv_production.cpp`。
- R5（外层 `adcd2ed` + 本报告所在后续提交）：`README.md`、`docs/fix-report.md`、`docs/build-manifest.md`、`tests/README.md`、`tests/cpp/README.md`、`scripts/README.md`、`tests/usbdbg_model.py` 注释（历史口径标注）与构建/验证记录。
- 未纳入版本控制：`build/`（日志与产物）、`FromGPT/`（仓库外）。

## 7. 未运行 / BLOCKED

- **实机全部项（无 K230 板/固件）**：连接/握手、预览、Start/Stop、断开/Reset、重连、文件保存校验、退出残留、100 次连断、bootloader/DFU/firmware 刷写、erase、bricked 恢复、相机注册 — 全部 **BLOCKED**。
- **`0x8D` 标记的真实固件兼容性**：依据官方扩展实现，未在真实 K230 上验证；不支持时的降级行为（关闭端口、重开需标记）需实机确认。
- **完整 GUI 关闭路径**：未取得正常关闭/退出残留实测证据；R2 的 gate 契约与生产线程由 Qt Test 覆盖，`aboutToShutdown` 接线未被独立测试目标链接。
- **R2 的“永不退出 worker”场景**：只验证了超过等待预算后 gate 继续等待并在 worker 退出后完成；未验证用户手工结束进程的实际体验。
- **T02 对比/迁移**：本轮未做（路线选择）。
- **CI**：未在 GitHub 实际运行；macOS/Linux 构建、安装包实际安装/卸载、代码签名未跑（Windows 安装包按 `--no-sign-*` 未签名）。
- **19 条 performance advisory**：按指令本轮不清理（非门禁；新增 3 条来自 R1–R4 新代码，未 suppression）。
- 既有未启用子模块（qlitehtml/qbs/perfparser/googletest）未初始化。

## 8. 残余风险

1. **真实链路时序/固件**：R3 标记重同步基于官方扩展协议，真实 K230 固件是否始终响应 `0x8D`、迟到尾部是否总先于标记、取消后设备状态是否可恢复，均未实机验证；不支持时会在超时后关闭连接并要求标记，可能表现为“需重新插拔/上电”。
2. **关闭等待**：worker 卡死时 IDE 不自动退出（无硬时限、不 terminate），只提示；这是为了不在线程仍执行插件代码时卸载模块。若模态对话框阻塞在 connect/save，或 `m_working` 操作尚未发出 `workingDone`，gate 尚未启动，关机也会等待用户关闭对话框，此时连 1.5s waitNotice 都不会出现（现有 R2 未自动关模态框、未在操作卡死时提前启动 gate）。
3. **Start/Stop 事件重入**：有界 helper 与 `m_working` 守卫降低但不能消除嵌套事件循环重入（用户操作、对话框、定时器、关机交叉）；未做完整异步状态机重构（超出本轮范围）。
4. **R1 显示策略**：now 先显示已完成帧再派发 pending；极端情况可能显示略旧帧后再显示新帧（符合“不饥饿”要求，但不等同于每帧实时）；显示帧数低于输入帧数属预期。
5. **测试范围**：生产 C++ Qt Test 用 fake 设备/测试延迟钩子，未覆盖真实 `QSerialPort` 驱动、真实 USB 时序、Qt Creator 插件管理器卸载行为。
6. **Python 模型仍为旧口径**：drain/abortOkay 假设未随 R3 更新；只能作为参考模型，不能作为生产同步证明。
7. **遗留 payload/元数据**：安装包仍含 OpenMV 固件/驱动/OpenMV 命名元数据；属产品/合规清理，不在本轮范围。

## 9. 回滚

- 逐项回滚（推荐）：
  - R4：`git -C canmv_ide revert 89fa9c98`
  - R3：`git -C canmv_ide revert f923e13b`，子模块 `git -C canmv_ide/qt-creator revert 0699e622`
  - R3 follow-up：`git -C canmv_ide revert 6449557`，子模块 `git -C canmv_ide/qt-creator revert c50492d5`（注意 revert 顺序：先 revert R4/R5 文档，再按 R3b→R3→R2→R1）
  - R2：`git -C canmv_ide revert f6d5d520`，子模块 `git -C canmv_ide/qt-creator revert 519aab95`
  - R1：`git -C canmv_ide revert fab626e9`，子模块 `git -C canmv_ide/qt-creator revert a4dc5699`
- 整体回到首轮候选：子模块 `git checkout d662bc26`，外层 `git revert` 对应提交；或回到基线 `47e7d55` / `9a80ffe` 后重新构建。
- 仅清本地产物：删除 `build/canmv-ide-windows-4.0.9*`、`build/install`、`build/tests-cpp`；源码改动不受影响。
- 本次未 `git push`。

## 10. 下一任务建议

1. **实机验收（P0）**：连接 K230 测试正常/超时/取消后的行为，重点验证 `0x8D` 标记是否可用、晚到帧尾部与下一回复紧邻的场景、取消后重开是否被标记探测正确恢复；不支持标记时验证降级提示可接受。
2. **关闭路径手工/自动化验收**：空闲/连接/预览/保存/连接中关 IDE，确认提示、最终退出、无残留进程与迟到写操作；验证 worker 卡死时的用户体验。
3. **Start/Stop 重入专项**：在预览高负载、模态对话框、快速连点、关闭交叉等场景下验证；若仍出现误断开/重入，再评估是否升级为完整异步状态机（需单独立项）。
4. **CI 首跑与安装包安装/静默安装验证**；按验收要求决定是否清理 19 条 performance advisory。
5. **T02 评估**：官方 `kendryte/canmv-vscode-extension` 已可用，另立任务做对比与迁移决策。
