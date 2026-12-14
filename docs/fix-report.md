# CanMV K230 IDE — 候选交付与 R1–R4 / N1–N2 修复报告

日期：2026-12-14（Asia/Shanghai）
状态：**候选构建（candidate），未实机验收，不作为稳定版发布；后续进入完整 GUI 与真实 K230 验收，不再扩展功能。**
基线：外层 `kendryte/canmv_ide@9a80ffe`（分支 `k230`），子模块 `qt-creator @ 47e7d55`
范围：S01–S09 首轮交付；《CanMV_修复交付二次审阅.md》要求的 **R1–R4** 与 R5 文档表述修正；以及后续 **N1**（旧固件无 QUERY_STATUS 的恢复策略）与 **N2**（严格 QtTest 结果校验）。暂不清理 performance advisory，不扩展功能，未做 T02 迁移。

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
| R5 | （未改生产代码） | `adcd2ed`、`a5b9792` | 文档“硬上限/完整状态机/事务总超时”等表述修正、R3 follow-up 与最终构建记录 |
| N1 | `52764f76` | `e5d3de2` | 不支持 QUERY_STATUS 的旧固件：显式“未验证旧固件恢复”策略与提示；补齐测试 |
| N1 follow-up 1 | `05bdb8db` | `d0098cd` | 连接控制流程每次打开独立绑定结果；第二阶段失败保留原始错误、不进入握手 |
| N1 follow-up 2 | `0ac97ce3` | `64d0c81` | 探测失败分类；仅 `NoMarker` 可走 legacy；授权一次性消费；探测写失败/取消必须失败 |
| N1 lint | `5fb5da74` | `c643add` | 为 `OpenMVConnectOpenFlow` 结果/尝试成员补默认初始化；无行为变化 |
| N1 follow-up 3 | `2164036b` | `c072006` | open 请求编号 + 严格单次在途；超时不重试/不排队；迟到成功/失败隔离；无排队重开 |
| N2 | （未改生产代码） | `75bb5ec` | `cpp_tests.py` 强制使用本次 QtTest 结果文件并核对关键用例，缺失/解析失败/用例缺失均 FAIL |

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
- **限制**：`0x8D` 标记能力来自官方扩展实现与协议描述，未在本环境用真实 K230 固件验证。若旧固件不支持该标记，任何“已写出命令后关闭端口”的失败（帧超时、取消、空响应超时、learnMTU 失败/取消、非空部分失败、重同步失败）之后，普通重开会保持失败并保留 `syncRequired`；**仅重新插拔/上电不被当作同步证明**。恢复需走 N1 的显式“operator-confirmed 未验证 legacy recovery”（一次性，下次失败仍重新要求同步），或升级到支持 0x8D 的固件。该恢复未验证，实机 BLOCKED。

### R4 — 调用生产 C++ 的 Qt Test / fake transport 测试

- 新增 `tests/cpp/`：独立 CMake 目标，编译生产 `openmvpluginserialport.cpp`、`openmvpluginio.cpp`、`openmvpluginshutdown.cpp`、`tools/myqserialportinfo.cpp`；`OPENMV_TESTING` 仅用于测试目标（decode 延迟钩子），生产插件不定义。
- Fake：
  - `FakeIoTransport`：信号级 fake（inert transport shell，无工作线程），驱动真实 `OpenMVPluginIO` + `OpenMVFrameDecoder`。
  - `FakeSerialDevice`：字节级 fake（transport factory 注入），驱动真实串口 worker 的读取/超时/取消/重同步逻辑；支持阻塞 `open()` 以测试超预算关闭。
- `scripts/cpp_tests.py`：自动发现 Qt/CMake/Ninja/MinGW，构建并以 `QT_QPA_PLATFORM=offscreen` 运行，日志 `build/lint/cpp-tests.log`；`verify.py` 默认三阶段：lint → Python 参考模型 → 生产 C++ Qt Test（可 `--skip-cpp-tests`）。
- 当前 20 个功能测试函数（QtTest 输出 `Totals: 22 passed`，含 `initTestCase`/`cleanupTestCase`）：
  - R1：`continuousInputStillDisplaysCompletedFrame`、`staleEpochResultIsDropped`
  - R2：`shutdownGateWaitsForUncooperativeWorker`、`shutdownGateCompletesAsynchronouslyWhenIdle`、`overBudgetSerialWorkerDefersShutdownUntilThreadStops`、`overBudgetDecoderDefersShutdownUntilThreadStops`
  - R3：`lateFrameTailAfterDrainWindowIsResynchronized`、`resyncFailureClosesPortAndReopenRequiresStatusMarker`
  - R3 follow-up：`emptyResponseTimeoutRequiresStatusMarkerOnReopen`、`learnMtuCancelRequiresStatusMarkerOnReopen`
  - R4：`learnedMtuMultiChunkFrameRoundTrip`、`oversizedFrameChunkCountIsRejectedBeforeAnyDump`、`cancelledCommandClosesPortAndNextOpenRequiresMarker`
  - N1：`unsupportedMarkerRequiresExplicitLegacyRecovery`
  - N1 follow-up：`connectOpenFlowSecondPhaseFailurePreservesError`、`armedLegacyRecoveryProbeWriteFailureDoesNotOpen`、`armedLegacyRecoveryCancelDuringProbeDoesNotOpen`
  - N1 follow-up 3：`lateOpenSuccessAfterAttemptTimeoutDoesNotRetryOrReopen`、`lateOpenFailureRetriesOnlyAfterFirstCompletes`、`openBeyondSettleWindowFailsWithoutQueuingOrStaleReopen`
- 范围声明：Python 45 项仍是参考模型；`tests/README.md` 已明确它**不是生产 C++/Qt 回归**，且其旧 drain 与旧 R1 mailbox 语义落后于生产；生产 C++ 以 `tests/cpp/` 为准。`tests/usbdbg_model.py` 的相关注释也已标明“历史 R1 前行为，不代表生产”。
- 严格 runner（N2）：`scripts/cpp_tests.py` 必须读取本次 `qt-test-results.txt`，核验 Totals 与 20 个关键测试实际 PASS；缺失/解析失败/关键测试缺失均 FAIL（N2 逻辑未改，仅清单随 N1 follow-up 增至 20）。
- 证据：`build/r4-test.log`（历史 R4：Totals 13）、`build/r3b-test.log`（历史 follow-up：Totals 15）、`build/r3b-test-prefix.log`、`build/n1-test.log`（N1：Totals 16）、`build/n1a-test.log` / `build/n1a-runner.log`（15 key → 17）、`build/n1b-test.log` / `build/n1b-runner.log`（17 key + 2 framework = Totals 19）、`build/n1c-test.log` / `build/n1c-full-test.log` / `build/n1c-runner.log`（20 key + 2 framework = Totals 22）、`build/n2-neg-*.log`（N2 负面用例）、`build/lint/cpp-tests.log` 与最终 verify 日志（PASS）。

### N1 — 不支持 QUERY_STATUS 的旧固件恢复策略

- 问题：`m_syncRequired` 置位后，普通 `open()` 会先探测 `QUERY_STATUS`；旧固件不回应标记时，原提示仅写“Reconnect or power-cycle the device”，既暗示重新插拔/上电即可恢复，也没有说明“close/open 不是同步证明”。同时禁止用“无条件下清 `m_syncRequired`”绕过同步。
- 策略（生产实现 `openmvpluginserialport.{h,cpp}` + `openmvpluginconnect.cpp`）：
  1. 普通重开始终先发 `QUERY_STATUS (0x8D)` 标记探测；探测失败即保持端口关闭并保留 `syncRequired`，错误提示明确说明：设备未回应 0x8D 标记、固件可能不支持、**仅重新插拔/上电不能证明流已对齐**、需要显式未验证旧固件恢复。
  2. 新增显式 API `armLegacyRecoveryForUnverifiedSession(bool operatorConfirmedBoardPowerCycle)`：必须同时满足 (a) `operatorConfirmedBoardPowerCycle == true`（操作者确认已给板子断电重启，而非只拔插 USB），(b) `syncRequired` 已置位，(c) 端口已关闭；否则拒绝并记录日志。arming 本身不清理 `syncRequired`，下一次 `open()` 仍先尝试标记探测；仅当探测仍失败时才消费该 arming，打开一次**未验证的 legacy 会话**，并记录 `lastOpenUsedLegacyRecovery()`。
  3. arming 为一次性：在每次 `open()` 开头即被消费（无论传输打开失败、探测写失败、取消、无标记成功还是标记成功）；不会跨 open 复用，也不会因一次恢复而永久跳过同步。若设备实际回应标记，则开放走已验证路径，不会被标记为 legacy recovery。仅当 `resyncStream()` 返回 `NoMarker`（探测已写出、端口有效、未取消、未超丢弃上限且无标记）时才允许 legacy 降级；写失败/端口丢失/取消均返回失败（见 N1 follow-up 2）。
  4. 连接 UI：探测失败且 `syncRecoveryRequired()` 为真时，显示专门警告对话框，要求操作者确认“已给板子上电重启（不是只重插线）且关闭其它串口程序”，按钮为“Power-cycled board - recover unverified”/Cancel，默认 Cancel；成功后再次弹出未验证恢复警告（可能读到旧数据，建议断开并重启/升级固件）。
  5. 未验证恢复的会话不会伪装成已同步；日志与 UI 均明确标注。旧固件仍建议升级到支持 0x8D 的固件。
- 测试 `unsupportedMarkerRequiresExplicitLegacyRecovery`（fake-device）：
  - 无 `syncRequired` 时 `arm(true)` 被拒；空响应超时后 `syncRequired=true`；
  - 无标记普通重开被拒，错误包含 `QUERY_STATUS` 与 `cannot prove`，不含旧提示 “Reconnect or power-cycle the device.”，且 `syncRequired` 未被清；
  - `arm(false)` 被拒；`arm(true)` 后 open 仍先探测标记，失败后才打开未验证会话（`lastOpenUsedLegacyRecovery()==true`），arming 一次性；
  - 再次写命令超时后 `syncRequired` 重新置位、普通重开再次被拒（证明没有永久绕过）；
  - 若标记可用，`arm(true)` 后 open 仍走验证路径（`lastOpenUsedLegacyRecovery()==false`）。
- 证据：`build/n1-test.log`（QtTest Totals 16 passed；14 个功能测试 + init/cleanup）。
- 限制：`armLegacyRecovery...` 只依赖操作者确认，无法从主机侧证明设备内部解析器确实复位；因此该路径明确标为“unverified”，实机行为需 K230/旧固件验证（BLOCKED）。若旧固件不支持 0x8D，推荐升级固件；不做自动清状态。

### N1 follow-up（复审发现的两个阻塞问题）

**问题 1：第二阶段打开失败被当成成功。** 原 `connectClicked()` 在阶段 0 结束执行 `disconnect(conn)`，阶段 1 未重新绑定 `openResult` 错误接收；阶段 2 的 `openResult(error)` 只退出事件循环，`errorMessage2` 为空，于是被当作打开成功继续握手。

修复（子模块 `05bdb8db`，外层 `d0098cd`）：
- 将 open/retry/recovery 控制流抽为生产类 `OpenMVConnectOpenFlow`（`openmvconnectopenflow.{h,cpp}`，仅 QtCore 依赖）；`connectClicked()` 只负责 UI 回调（进度框、恢复确认对话框、错误/警告展示），不再自己维护跨阶段 `conn`/`errorMessage2`。
- 每次 `attemptOpen()` 独立创建并持有 `openResult` 连接和本次错误捕获；结果、超时、关机中止等所有路径都在返回前 `disconnect` 本次连接。任何一次尝试没有收到结果即判超时，不会把“无结果”当成功。
- 阶段 0 失败且 `syncRecoveryRequired()` 时调用确认回调；用户确认后由 flow 调用一次性 `armLegacyRecoveryForUnverifiedSession(true)` 并进入阶段 1；阶段 1 明确失败时以 `Outcome::Failed` 返回**原始错误**，`connectClicked()` 显示该错误并 `CONNECT_END()`，不会进入后续握手。
- 新增控制流程回归 `connectOpenFlowSecondPhaseFailurePreservesError`：使用生产 `OpenMVConnectOpenFlow` + 生产串口 worker + fake 设备；阶段 0 要求恢复，用户拒绝 → `CancelledByUser` 且保留原错误；用户确认 → 阶段 1 打开失败 → `Failed`，错误为原始 `fake transport error`，未发送 FW_VERSION（未进入握手）。`FakeSerialDevicePlan::failOpen` 改为 atomic 供 GUI 线程回调在阶段间触发下一次打开失败。

**问题 2：任何探测失败都消费 legacy 授权并成功。** 原 `open()` 在 `resyncStream()` 返回 false 后只要已 arming 就清 `syncRequired` 并报成功，无法区分“无标记”“探测写失败/端口丢失”“取消”。

修复（子模块 `0ac97ce3`，外层 `64d0c81`）：
- `resyncStream()` 改为返回明确结果：`Aligned` / `NoMarker` / `TransportFailed` / `Cancelled`。
  - `NoMarker`：探测请求已写出、端口仍有效、未取消、未超过丢弃上限，且扫描窗口内未观察到标记；
  - `TransportFailed`：探测写失败、端口丢失、或丢弃超过上限；
  - `Cancelled`：探测写/扫描期间请求取消；
  - 仅 `NoMarker` 有资格触发未验证 legacy 降级；其余情况一律关闭端口、保留 `syncRequired`、返回失败错误，并区分错误文案。
- 一次性授权清理规则：`legacyRecoveryArmed` 在每次 `open()` 开头即被消费（无论后续是传输打开失败、探测写失败、取消、无标记成功还是标记成功）；绝不跨 `open()` 复用，下一次尝试必须重新显式 arming。取消路径在返回前清 cancel 标志，避免后续 open 被残留取消立即击中。
- 探测写失败/取消提示明确写“legacy recovery was not used / authorization was consumed”，便于操作者重新确认。
- 新增测试：
  - `armedLegacyRecoveryProbeWriteFailureDoesNotOpen`：fake 设备对 `QUERY_STATUS` 写返回 `-1` → open 失败、错误含 `probe failed` / `legacy recovery was not used` / `authorization was consumed`、未标记 legacy 成功、`syncRequired` 保持；不重新授权时普通 open 仍失败；显式重新 arming 后才允许一次 legacy 打开。
  - `armedLegacyRecoveryCancelDuringProbeDoesNotOpen`：探测请求发出后调用 `cancelCurrentCommand()` → open 失败、错误含 `cancelled` / `legacy recovery was not used` / `authorization was consumed`、未标记 legacy 成功；后续普通 open 确实重新发探测（取消标志已清）并因无标记失败；显式重新 arming 后允许一次 legacy 打开。
- 回归测试名称已同步进 `cpp_tests.py` 关键清单（该提交时为 17 个功能测试 / Totals 19；N1 follow-up 3 后为 20 / Totals 22）；N2 的校验逻辑保持不变。

- 证据：`build/n1a-test.log`、`build/n1a-runner.log`（15 key + 2 framework = 17）、`build/n1b-test.log`、`build/n1b-runner.log`（17 key + 2 framework = 19）；`build/tests-cpp/qt-test-results.txt`。

### N1 follow-up 3 — 打开操作的超时／迟到结果隔离

**问题**：`attemptOpen()` 超时后仅断开本次 `openResult` 连接，但 worker 中尚未完成的 `open()` 仍在执行；`run()` 随即重试会向同一 worker 排队第二次打开。旧 `open()` 完成后发出的无编号 `openResult` 可能被第二次尝试误当成自己的结果；旧打开也可能在后续会话建立后继续改变端口状态。

**修复**（子模块 `2164036b`，外层 `c072006`）：

- 串口打开请求加入身份与生命周期状态：
  - `OpenMVPluginSerialPort::openForRequest(portName, requestId)` / `openResultForRequest(error, requestId)`；旧 `open()` / `openResult()` 仅保留给 legacy（requestId=0）调用者，request-tagged 打开只发 tagged 结果，旧尝试的结果不会进入新尝试的接收器。
  - `OpenMVPluginSerialPort::isOpenInFlight()`（共享原子状态，`openImpl` 入口置位、`qScopeGuard` 在**所有返回路径**清除）。
- `OpenMVConnectOpenFlow` 采用**请求编号 + 严格单次在途**：
  - 每次尝试使用**进程级单调递增**的 requestId（不随 flow 实例重置；测试中先发现“新 flow 的 requestId 从 1 重新开始，恰好与旧 flow 的迟到 requestId=1 冲突”，已改为全局单调编号）。
  - 只接受 requestId 匹配的 `openResultForRequest`；其他编号的结果只记录并忽略。
  - **等待预算到期后不再断开重试**：继续等待同一在途请求完成，最多再等 `operationSettleTimeoutMs`（连接 UI 传 5000ms；测试可配置更短）。迟到成功/失败作为这一次尝试的真实结果使用；若等待期间操作者取消，迟到的成功转为 `Aborted`，由调用方关闭端口而不是进入握手。
  - 若等待+回收窗口结束仍无匹配结果：返回 `Failed`（错误明确“仍在运行 / 未排队新打开 / 未建立会话”），**不重试、不排队新 open、不进入握手**。
  - 开始新尝试前检查 `isOpenInFlight()`：若前一次（例如更早 flow 放弃的）打开仍在执行，先等待其结束（同一 settle 窗口）；仍未结束则直接失败，不排队新 open。后续 flow 在旧操作结束后才发自己的请求，并只认自己的 requestId；旧结果被忽略，旧操作不可能在新会话建立后再次改动端口。
- 授权/旧固件恢复逻辑不变：仅 `NoMarker` 可降级，授权在 `open()` 开头一次性消费。
- `connectClicked()` 仅把 settle 窗口设为 5000ms；UI 流程不变。

**回归测试**（fake 设备；`FakeSerialDevicePlan::failNextOpenAttempts` 用于让第一次生产打开尝试的两次 transport open 都失败）：

1. `lateOpenSuccessAfterAttemptTimeoutDoesNotRetryOrReopen`：open 延迟 350ms、等待预算 120ms、settle 2000ms → 迟到的**成功**仅作为同一请求结果接受；flow 耗时 ≥320ms（未提前返回/握手）、openCount=1、无命令写入；再等待 250ms 仍无排队重开。
2. `lateOpenFailureRetriesOnlyAfterFirstCompletes`：第一次生产打开（两次 300ms transport open）失败，第二次成功；仅当第一次结果到达后才重试，第二次同样迟到成功被正确接受；耗时 ≥850ms、openCount=3（2+1）、无命令写入；再等待 250ms 无额外重开。
3. `openBeyondSettleWindowFailsWithoutQueuingOrStaleReopen`：open 延迟 600ms、等待 100ms + settle 100ms → 第一个 flow 返回 `Failed`，错误含 `still running` / `No new open was queued`，openCount=1；立即启动第二个 flow：它等待旧 open 结束后才发新请求，日志显示 `ignoring stale open result for request 4 while waiting for request 5`，最终成功且 openCount=2；再等待 300ms 仍为 2。
- 证据：`build/n1c-test.log`（3 项新测试）、`build/n1c-full-test.log`（QtTest `Totals: 22 passed`）、`build/n1c-runner.log`（20 key + 2 framework = 22）；lint `build/n1c-lint.log`（16 文件 0 error/0 warning/20 advisory）。
- 限制：真实驱动若永久卡在 `open()`，第一个 flow 会在 settle 窗口后失败且不排队新 open；该 worker 操作仍可能稍后完成，后续 flow 会等待并忽略其旧结果。真实 USB 驱动下的超时/迟到时序、UI 对话框点击仍待实机/完整 GUI 验收。完整 GUI 当前 settle 窗口为 5s，期间用户可观察“正在连接”提示；取消逻辑在迟到成功时走 `Aborted` 关闭端口。

### N2 — `cpp_tests.py` 结果文件严格校验

- 问题：原 runner 只看测试进程退出码；Totals 正则未命中时以 `?` 继续 PASS，可能出现“未跑/输出异常却 PASS”。
- 修复（`scripts/cpp_tests.py`）：
  - 每次运行前删除旧结果文件；以 `-o <build-dir>/qt-test-results.txt,txt` 运行 QtTest，并把该结果文件内容打印/写入日志；**只从本次结果文件判断 PASS**。
  - 结果文件缺失、为空、mtime 早于本次运行、`Totals:` 行缺失/不可解析、failed/skipped/blacklisted 非 0，任一情况均 FAIL。
  - 固定维护 14 个关键功能测试清单；要求每个都出现对应 `PASS : TestOpenMVProduction::<name>()`，且 `initTestCase`/`cleanupTestCase` 也 PASS；要求 `Totals passed == len(expected)+2`（默认 16）。
  - `--test-filter` 仅允许清单内名称；排序去重后要求所选功能测试 + 框架测试全部执行/通过，Totals 精确匹配；未知过滤名直接失败（exit 2），避免 0 用例被当作 PASS。
- 验证：
  - 正常全量：`build/n2-runner-pass.log`，14 key + 2 framework，Totals 16 passed；
  - 单用例过滤：`build/n2-filter-pass.log`，1 key + 2 framework，Totals 3 passed；
  - 未知过滤：`build/n2-neg-unknown-filter.log`，exit 2；
  - 进程退出 0 但不写结果文件（gcc stub）：`build/n2-neg-missing-result.log`，FAIL（结果文件缺失）；
  - 写垃圾结果文件：`build/n2-neg-garbage-result.log`，FAIL（Totals 缺失/不可解析）；
  - 写合法 Totals 但只有无关用例：`build/n2-neg-missing-tests.log`，FAIL（关键测试未执行）。
- 最终 `verify.py` 已通过新 runner 重新跑通（见 §4）。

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
| N1 修复后 | 14 个功能测试全过（QtTest `Totals: 16 passed`，含 init/cleanup） | `build/n1-test.log` |
| N2 严格 runner（全量） | PASS：14 key + 2 framework，QtTest `16 passed`；必须从本次结果文件核验 | `build/n2-runner-pass.log`、`build/tests-cpp/qt-test-results.txt` |
| N2 负面：未知过滤 / 无结果文件 / 垃圾结果 / 缺关键用例 | 全部 FAIL（exit 2 / 1 / 1 / 1），不再误报 PASS | `build/n2-neg-*.log` |
| N1 follow-up 1（连接控制流程） | 新回归 `connectOpenFlowSecondPhaseFailurePreservesError`：用户拒绝 → `CancelledByUser`；确认后阶段 2 失败 → `Failed` 且保留原始 `fake transport error`，未进入握手 | `build/n1a-test.log`、`build/n1a-runner.log` |
| N1 follow-up 2（探测原因 + 授权清理） | 新增写失败/取消两项：均失败、未标记 legacy 成功、`syncRequired` 保持、授权消费；重新 arming 后才允许 legacy | `build/n1b-test.log`、`build/n1b-runner.log` |
| N1 follow-up 3（超时/迟到结果隔离） | 3 项新回归：迟到成功不重试不重开；迟到失败完成后才重试；超出 settle 窗口失败且不排队，后续 flow 等待并忽略旧 requestId | `build/n1c-test.log`、`build/n1c-runner.log` |
| 最终 `cpp_tests.py` | PASS，严格校验本次结果文件；QtTest `22 passed / 0 failed`（20 功能 + init/cleanup） | `build/lint/cpp-tests.log` |
| 最终 `verify.py` | PASS：lint 0 error/0 warning，Python 模型 45/45，生产 C++ 20 个功能测试全过（Totals 22） | `build/lint/verify.log`、`build/n1d-final-verify-stdout.log` |

注：N1 follow-up 后 lint 的 cppcheck 统计为 16 个改动 C++ 文件、**0 error / 0 warning / 20 performance advisory**（`useInitializationList=13, passedByValue=5, postfixOperator=2`；新增项来自 N1 新代码的风格建议，按指令暂不清理；未新增 suppression）。Python ruff 7 个文件 0 error。

### 4.2 最终 IDE 构建与安装包（`make.py`）

```powershell
cd D:\vscode\project_canmv_ide\canmv_ide
python make.py --no-sign-application --no-sign-installer
```

- 结果：**exit 0**；日志 `build/make-final-n1d.log`；1465 行，0 条 `warning:`，0 条 `error:`。
- 产物（N1 follow-up 3 后重新构建，未签名）：

| 产物 | 大小 | SHA-256 |
|---|---:|---|
| `build/canmv-ide-windows-4.0.9.exe` | `194.49` MB | `48A29096CB1F00C4795A334E1008E2776A60D4C1DCCA184C64DDC6B672BA453E` |
| `build/canmv-ide-windows-4.0.9-installer-archive.7z` | `162.72` MB | `3209DE586679848CE944CA772951A43BFF20A04A39993302A835EFEFB64C9457` |
| `build/lib/qtcreator/plugins/libOpenMV.dll`（安装树同） | `5.61` MB | `A264FC49F5C9437501E1DB7CA1AA5BAFCC6E1108DCCAA97A7A82C5EEC50E420A` |

### 4.3 冒烟测试（无板）

`build\install\bin\canmvide.exe -list_ports`（最小 PATH）— `exit 0，stdout/stderr 为空`。
未进行 GUI 交互/连接/预览/刷写；完整 GUI 关闭路径仍未取得无人值守实测证据（BLOCKED）。

## 5. R5 表述修正（明确偏差与风险）

1. **关闭无“硬上限”**：`OpenMVShutdownGate` 在 worker 未退出时**不会**完成异步关闭；1.5s 后仅提示并继续等待。GUI `QTimer`/事件循环本身不是不可取消阻塞下的硬实时时限；若 worker 永不退出，IDE 会保持等待，需要用户手工结束进程。不得再描述为“5s 硬上限/watchdog 强制完成”。
2. **串口超时是读阶段超时**：`overallTimer` 只在读循环开始计时，不覆盖命令写入、`startWait`/`endWait`、`perCommandWait` 等；它是读阶段截止时间（frame dump 另有 200ms stall），不是端到端事务总时限。`commandTimer` 仅用于诊断 elapsed。
3. **Start/Stop 不是完整异步状态机**：当前仍是同步控制流程 + 有界 wait helper（队列/状态/停止确认/文本 drain/预览排空 + 4s 控制流预算），并轮询 `m_shuttingDown`；不是任务书意义上的完整异步状态机。仍存在嵌套 `QEventLoop` 的事件重入风险：模态对话框、`processEvents`/定时器、用户再次触发操作、关机与操作的交叉回调等；`m_working`/重试守卫/超时/`m_ignoreStaleScriptRunning` 只是降低风险，未消除。实机与人工关闭测试 BLOCKED。
4. **`-auto_update`/`-auto_erase`/`-form_key` 是行为变化**：本 K230 构建显式禁用 bootloader/DFU/固件更新与相机注册；这些参数仅解析并警告，走普通连接；不是“功能已修复”。
5. **T02**：官方 `kendryte/canmv-vscode-extension` 已提供；本轮是路线/范围选择（继续旧 IDE 路线），未做 T02 对比/迁移，不作为技术性 BLOCKED 借口。
6. **Python 模型 vs 生产 C++**：45 项 Python 模型仍保留 R3 之前的 drain/abortOkay 假设与 R1 之前的 mailbox 假设，不能写成生产协议回归通过；权威离线回归为 20 个生产 C++ Qt Test 功能函数（QtTest Totals 22，含 init/cleanup），但仍不是实机验收。N2 起 `cpp_tests.py` 不再仅凭退出码/Totals 可选正则判定 PASS，必须核验本次结果文件与关键用例清单。
7. **旧固件恢复（N1）**：不支持 `QUERY_STATUS (0x8D)` 的旧固件在 `syncRequired` 置位后，普通重开保持失败与 `syncRequired`；仅重新插拔/上电不被当作同步证明。唯一继续路径是操作者显式确认“已给板子断电重启”的未验证 legacy recovery；授权在每次 `open()` 开头即消费（一次性），且只有探测结果为 `NoMarker`（探测已写出、端口有效、未取消、未超丢弃上限）时才允许降级；探测写失败、端口丢失、取消均返回失败。会话明确标为未验证、可能读到旧数据；推荐升级固件。UI 与日志均给出此说明。
8. **连接控制流（N1 follow-up 1/3）**：每次打开尝试独立绑定结果并清理连接；阶段 1 失败保留原始错误并返回 `Failed`，不会进入握手。open 请求使用进程级单调 requestId + 严格单次在途：等待预算到期不重试，而是继续等待同一在途操作（settle 窗口）；迟到结果按 requestId 归属；超出 settle 窗口则失败且不排队新 open；后续 flow 会等待仍在执行的旧 open 并忽略其旧 requestId。该控制流由生产类 `OpenMVConnectOpenFlow` + fake 设备 Qt Test 覆盖；`connectClicked()` 的对话框展示与桥接仍仅构建/审阅验证，未自动化点击。真实驱动若永久卡在 open，第一个 flow 会在 settle 窗口后失败，旧 worker 操作仍可能稍后完成（后续 flow 会等待/忽略，不误用）。

## 6. 修改文件与提交

- R1（子模块 `a4dc5699`）：`openmvpluginio.{h,cpp}`、`openmvpluginserialport.{h,cpp}`；外层 `fab626e9`：`tests/cpp/{CMakeLists.txt,README.md,tst_openmv_production.cpp,stubs/utils/hostosinfo.h,fakes/fakeiotransport.{h,cpp}}`。
- R2（子模块 `519aab95`）：`CMakeLists.txt`、`openmvplugin.{h,cpp}`、`openmvpluginio.{h,cpp}`、`openmvpluginserialport.{h,cpp}`、新增 `openmvpluginshutdown.{h,cpp}`；外层 `f6d5d520`：`tests/cpp/fakes/fakeserialdevice.{h,cpp}`、`tests/cpp/tst_openmv_production.cpp`、`tests/cpp/CMakeLists.txt`。
- R3（子模块 `0699e622`）：`openmvpluginserialport.{h,cpp}`；外层 `f923e13b`：`tests/cpp/tst_openmv_production.cpp`。
- R3 follow-up（子模块 `c50492d5`）：`openmvpluginserialport.cpp`（空响应超时与 learnMTU 失败/取消关闭后置 `m_syncRequired`）；外层 `6449557`：`tests/cpp/tst_openmv_production.cpp`（2 个新 fake-device 测试）。
- R4（外层 `89fa9c98`）：`scripts/cpp_tests.py`、`scripts/verify.py`、`scripts/README.md`、`tests/README.md`、`tests/cpp/README.md`、`tests/cpp/tst_openmv_production.cpp`。
- R5（外层 `adcd2ed`、`a5b9792`）：`README.md`、`docs/fix-report.md`、`docs/build-manifest.md`、`tests/README.md`、`tests/cpp/README.md`、`scripts/README.md`、`tests/usbdbg_model.py` 注释（历史口径标注）与构建/验证记录。
- N1（子模块 `52764f76`）：`openmvpluginserialport.{h,cpp}`（共享 sync 状态、显式 arming API、legacy 未验证恢复、新错误提示）、`openmvpluginconnect.cpp`（恢复对话框/提示/二次警告）；外层 `e5d3de2`：`tests/cpp/tst_openmv_production.cpp`（`unsupportedMarkerRequiresExplicitLegacyRecovery`）。
- N1 follow-up 1（子模块 `05bdb8db`）：新增 `openmvconnectopenflow.{h,cpp}`（每次尝试独立绑定/清理 `openResult`、阶段 0→确认→阶段 1 控制流）、`openmvpluginconnect.cpp`（委托 flow + 对话框回调）、`CMakeLists.txt`；外层 `d0098cd`：`tests/cpp/CMakeLists.txt`、`tst_openmv_production.cpp`（`connectOpenFlowSecondPhaseFailurePreservesError`）、`fakes/fakeserialdevice.{h,cpp}`（atomic `failOpen`）、`scripts/cpp_tests.py`（关键清单 15）。
- N1 follow-up 2（子模块 `0ac97ce3`）：`openmvpluginserialport.{h,cpp}`（`SyncProbeResult` 四态、仅 `NoMarker` 可降级、`open()` 开头消费授权、写失败/取消错误）；外层 `64d0c81`：`tst_openmv_production.cpp`（写失败/取消两项测试）、`fakes/fakeserialdevice.{h,cpp}`（`failQueryStatusWrite`）、`scripts/cpp_tests.py`（关键清单 17）。
- N1 lint（子模块 `5fb5da74`，外层 `c643add`）：`openmvconnectopenflow.h` 成员默认初始化（cppcheck 0 warning；无行为变化）。
- N1 follow-up 3（子模块 `2164036b`）：`openmvpluginserialport.{h,cpp}`（`openForRequest`/`openResultForRequest`、`openInFlight`/`isOpenInFlight`、legacy 结果隔离）、`openmvconnectopenflow.{h,cpp}`（全局 requestId、超时后继续等待同一在途操作、严格单次在途、迟到结果/取消/unresolved 处理）、`openmvpluginconnect.cpp`（settle 窗口 5000ms）；外层 `c072006`：`tst_openmv_production.cpp`（3 项新测试）、`fakes/fakeserialdevice.{h,cpp}`（`failNextOpenAttempts`）、`scripts/cpp_tests.py`（关键清单 20）。
- N2（外层 `75bb5ec`）：`scripts/cpp_tests.py`（本次 QtTest 结果文件、Totals/关键用例/精确 passed 校验、过滤名校验、失败即非零）；N1 follow-up 仅更新其关键测试清单，未改校验逻辑。
- 最终文档/构建记录：本报告所在提交（含 N1 follow-up/N2 文档、测试计数与最新构建哈希）。
- 未纳入版本控制：`build/`（日志与产物）、`FromGPT/`（仓库外）。

## 7. 未运行 / BLOCKED

- **实机全部项（无 K230 板/固件）**：连接/握手、预览、Start/Stop、断开/Reset、重连、文件保存校验、退出残留、100 次连断、bootloader/DFU/firmware 刷写、erase、bricked 恢复、相机注册 — 全部 **BLOCKED**。
- **`0x8D` 标记的真实固件兼容性**：依据官方扩展实现，未在真实 K230 上验证；不支持时普通重开保持失败并保留 `syncRequired`，只能通过 N1 的显式未验证 legacy recovery（要求操作者确认已给板子断电重启）继续；该恢复不证明解析器复位，需实机确认，推荐升级固件。探测写失败/取消不降级、授权一次性消费均由 fake-device Qt Test 覆盖；真实 USB 驱动下的写失败/取消与恢复对话框 UI 仍待实机/GUI 验收。
- **连接超时/迟到时序的真实驱动验证**：生产 C++ Qt Test 用 fake `openDelayMs` 覆盖了迟到成功/失败与超 settle 窗口；真实 `QSerialPort`/USB 驱动阻塞与 GUI 对话框取消/恢复交互仍需完整 GUI/实机验收。若真实 open 永久卡住，flow 会失败且不排队新 open，旧 worker 操作可能稍后完成，后续 flow 会等待并忽略旧 requestId。
- **完整 GUI 关闭路径**：未取得正常关闭/退出残留实测证据；R2 的 gate 契约与生产线程由 Qt Test 覆盖，`aboutToShutdown` 接线未被独立测试目标链接。
- **R2 的“永不退出 worker”场景**：只验证了超过等待预算后 gate 继续等待并在 worker 退出后完成；未验证用户手工结束进程的实际体验。
- **T02 对比/迁移**：本轮未做（路线选择）。
- **CI**：未在 GitHub 实际运行；macOS/Linux 构建、安装包实际安装/卸载、代码签名未跑（Windows 安装包按 `--no-sign-*` 未签名）。
- **20 条 performance advisory**：按指令本轮不清理（非门禁；均来自新代码风格建议，未 suppression）。
- 既有未启用子模块（qlitehtml/qbs/perfparser/googletest）未初始化。

## 8. 残余风险

1. **真实链路时序/固件**：R3 标记重同步基于官方扩展协议，真实 K230 固件是否始终响应 `0x8D`、迟到尾部是否总先于标记、取消后设备状态是否可恢复，均未实机验证。旧固件不支持标记时，普通重开保持失败与 `syncRequired`；操作者需确认给板子断电重启后走一次性未验证 legacy recovery，或升级固件。该恢复仍可能读到旧数据，且无法从主机侧证明设备解析器已复位；实机 BLOCKED。
2. **关闭等待**：worker 卡死时 IDE 不自动退出（无硬时限、不 terminate），只提示；这是为了不在线程仍执行插件代码时卸载模块。若模态对话框阻塞在 connect/save，或 `m_working` 操作尚未发出 `workingDone`，gate 尚未启动，关机也会等待用户关闭对话框，此时连 1.5s waitNotice 都不会出现（现有 R2 未自动关模态框、未在操作卡死时提前启动 gate）。
3. **Start/Stop 事件重入**：有界 helper 与 `m_working` 守卫降低但不能消除嵌套事件循环重入（用户操作、对话框、定时器、关机交叉）；未做完整异步状态机重构（超出本轮范围）。
4. **R1 显示策略**：now 先显示已完成帧再派发 pending；极端情况可能显示略旧帧后再显示新帧（符合“不饥饿”要求，但不等同于每帧实时）；显示帧数低于输入帧数属预期。
5. **测试范围**：生产 C++ Qt Test 用 fake 设备/测试延迟钩子，未覆盖真实 `QSerialPort` 驱动、真实 USB 时序、Qt Creator 插件管理器卸载行为。
6. **Python 模型仍为旧口径**：drain/abortOkay 假设未随 R3 更新；只能作为参考模型，不能作为生产同步证明。
7. **遗留 payload/元数据**：安装包仍含 OpenMV 固件/驱动/OpenMV 命名元数据；属产品/合规清理，不在本轮范围。

## 9. 回滚

- 逐项回滚（推荐；按新→旧顺序）：
  - 最终文档/构建记录：`git -C canmv_ide revert <本报告所在提交>`
  - N1 follow-up 3：`git -C canmv_ide revert c072006`，子模块 `git -C canmv_ide/qt-creator revert 2164036b`
  - N1 lint：`git -C canmv_ide revert c643add`，子模块 `git -C canmv_ide/qt-creator revert 5fb5da74`
  - N1 follow-up 2：`git -C canmv_ide revert 64d0c81`，子模块 `git -C canmv_ide/qt-creator revert 0ac97ce3`
  - N1 follow-up 1：`git -C canmv_ide revert d0098cd`，子模块 `git -C canmv_ide/qt-creator revert 05bdb8db`
  - N2：`git -C canmv_ide revert 75bb5ec`
  - N1：`git -C canmv_ide revert e5d3de2`，子模块 `git -C canmv_ide/qt-creator revert 52764f76`
  - R5 文档：`git -C canmv_ide revert a5b9792`、`git -C canmv_ide revert adcd2ed`
  - R4：`git -C canmv_ide revert 89fa9c98`
  - R3：`git -C canmv_ide revert f923e13b`，子模块 `git -C canmv_ide/qt-creator revert 0699e622`
  - R3 follow-up：`git -C canmv_ide revert 6449557`，子模块 `git -C canmv_ide/qt-creator revert c50492d5`（注意 revert 顺序：先 revert R4/R5 文档，再按 R3b→R3→R2→R1）
  - R2：`git -C canmv_ide revert f6d5d520`，子模块 `git -C canmv_ide/qt-creator revert 519aab95`
  - R1：`git -C canmv_ide revert fab626e9`，子模块 `git -C canmv_ide/qt-creator revert a4dc5699`
- 整体回到首轮候选：子模块 `git checkout d662bc26`，外层 `git revert` 对应提交；或回到基线 `47e7d55` / `9a80ffe` 后重新构建。
- 仅清本地产物：删除 `build/canmv-ide-windows-4.0.9*`、`build/install`、`build/tests-cpp`；源码改动不受影响。
- 本次未 `git push`。

## 10. 下一任务建议

1. **实机验收（P0）**：连接 K230 测试正常/超时/取消后的行为，重点验证 `0x8D` 标记是否可用、晚到帧尾部与下一回复紧邻的场景、取消后重开是否被标记探测正确恢复；不支持标记时验证“未验证 legacy recovery”对话框与警告、重启后是否仍会重新要求同步，以及旧固件升级建议的可理解性。
2. **关闭路径手工/自动化验收**：空闲/连接/预览/保存/连接中关 IDE，确认提示、最终退出、无残留进程与迟到写操作；验证 worker 卡死时的用户体验。
3. **Start/Stop 重入专项**：在预览高负载、模态对话框、快速连点、关闭交叉等场景下验证；若仍出现误断开/重入，再评估是否升级为完整异步状态机（需单独立项）。
4. **CI 首跑与安装包安装/静默安装验证**；按验收要求决定是否清理 20 条 performance advisory。
5. **T02 评估**：官方 `kendryte/canmv-vscode-extension` 已可用，另立任务做对比与迁移决策。
