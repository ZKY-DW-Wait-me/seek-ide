# CanMV K230 IDE — 稳定性修复与最终交付报告

日期：2026-12-14（Asia/Shanghai）
基线：外层 `kendryte/canmv_ide@9a80ffe`（分支 `k230`），子模块 `qt-creator @ 47e7d55`
范围：`FromGPT/` 两份计划文档 + 9 个 IDE issue / 5 条评论 + 源码复核发现的问题；采用旧 IDE（Qt Creator 插件）路线。T02（新 VS Code 插件）仓库不在本地，无法实施，保持原任务书中的“先做 T00/T01、T02 后置”的判断。

> 本报告只把“实际运行过且留有日志”的结果标为通过；没有板卡的项一律 **BLOCKED**，不以离线模型、编译或 `-list_ports` 冒烟替代实机验收。

## 1. 核实事实（基线）

- 外层基线 `9a80ffe`、子模块 `47e7d55`；子模块最初为未初始化状态，已按原提交浅克隆检出。
- 基线构建（`build/baseline-build.log`）：**648/648 targets，exit 0，0 error，12 warning**：
  - 3 条为上游 `QtCreatorPchGui` 无效 PCH 警告（`-Winvalid-pch`）；
  - 9 条位于 OpenMV 插件：histogram 3 个未用静态函数、histogram 统计函数未用参数、fb 成员初始化顺序、io 未用 `retry`、connect 未用 `filterPorts` 参数（以及 S01 的成员未初始化，由 cppcheck 单独报出）。
- S01 缺陷可由基线快照精确复现：`openmvpluginserialport.cpp:344: uninitMemberVar m_override_per_command_wait`（见 `build/lint/baseline-probe-cppcheck.log`）。
- 原 `make.py` 存在 ruff E401/E701、缺失工具链时错误不清晰、Windows 下 qmake 发现依赖 PATH 的问题；`package.ps1` 版本硬编码；CI/README 与当前 fork 不一致。
- 原环境缺少 Qt/MinGW/CMake/Ninja/IFW；已安装并实测：Qt 6.5.3 `mingw_64`、MinGW 11.2.0、CMake 3.30.5、Ninja 1.12.1、QtIFW 4.7.0（`D:\QT`）。
- 上游 K230 分支已 `#if 0` 禁用 bootloader/erase 的 UI/DFU 枚举（`filterPorts` 不再返回 DFU 设备），却仍保留 `-auto_update`/`-auto_erase`/`-form_key` 参数与交互式 “bricked?” 分支，形成“参数被静默忽略/不可达刷写路径”的不一致。

## 2. 修复内容（按任务/主题）

### S01 — 串口等待覆盖参数未初始化
- `OpenMVPluginSerialPort` 声明并把 `m_override_per_command_wait` 初始化为 `-1`（保留平台默认语义）；不开放外部 setter。
- CLI `-override_read_timeout` / `-override_read_stall_timeout` 增加 `-1..600000ms` 范围校验。
- 结果：基线 cppcheck 唯一 warning 消失。

### S02 — 串口读循环/超时/取消/取消安全（`openmvpluginserialport.{h,cpp}`）
- 新增强类型结果：`Ok / Partial / TimedOut / Cancelled / Disconnected`（`CommandResult.m_status`）。
- 读循环改为 `waitForReadyRead(10ms)` 非忙等；**overall deadline 不再因收到数据而重置**；frame dump 使用 200ms idle stall，`abortOkay` 使用 idle stall；`interruptibleSleep` 替换 `msleep`。
- 取消标志（原子标志 + `cancelCurrentCommand()` + 析构置位）；写阻塞/读中可取消；取消后关闭端口重同步。
- 帧/`abortOkay` 后 `drainInput` 有界丢弃迟到字节；`write()`、learn MTU、bootloader 启动加入取消检查。
- 命令日志（`openmv.serial`）；失败/超时/取消不再被当作成功回复。

### S04/S08 — 帧组装、超时语义、资源预算与迟到数据（`openmvpluginio.{h,cpp}`）
- `commandResult` 使用上述状态；失败分支保留原始终态，不再用“收到数据”掩盖超时。
- 帧失败计数从 serial 静态变量移到 IO 成员 `m_frameDumpFailures`（连续 >10 致命），避免多实例/重连串扰。
- 帧组装资源上限：图像尺寸 8192、16Mi 像素、单帧 64MiB、16384 分块、MTU 64..4096（默认 4096，`LEARN_MTU` 校验）、TX 缓冲 16MiB、连续帧失败 10。
- `FRAME_SIZE_CPL` 清旧组装、超限拒绝；`FRAME_DUMP_CPL` 逐块累加、仅完整帧提交；超长/失败 abort；短读/短帧不发布。
- 头部/分块长度与 MTU 校验；被新 `FRAME_SIZE` 取代的旧帧不发布；迟到分块有界丢弃。
- 新增 `abortFrameAssembly` / `removeQueuedFrameCommands` / `cancelQueuedPreviewCommands` / `cancelAllPendingCommands` / `invalidateFrames` / `resetSessionState` / `shutdownDecoder` 等会话级 API；`m_discardNextFrameSize` 防止取消后 FRAME_SIZE 继续展开；`close()` 时失效帧。
- 取消语义：shutdown/disconnect 可取消，`scriptStop` 在分块边界让行；`querySaveFileStat` 未用 `retry` 参数已消除。

### S05 — 解码线程、mailbox、UI 线程与帧率
- 新增 `OpenMVFrameDecoder`（QObject 运行在独立 QThread）；`QImage` 在解码线程生成并拥有内存（raw buffer `.copy()`）；GUI 线程只做 `QPixmap::fromImage`。
- mailbox：1 个 in-flight + 1 个 pending，**latest-wins**（有 pending 时丢弃刚完成旧结果，直接解码 pending）。
- epoch/sequence 丢弃过期/迟到结果；析构/关机有界停止解码线程（`shutdownDecoder`，不 `terminate`）。
- histogram：可见时 10Hz 节流（100ms 定时器）、隐藏时跳过更新；`USE_STATISTICS` 宏整理并消除未用函数告警。
- fb 成员初始化顺序修正；帧缓冲在停止/断开时清空。

### S03 — Start/Stop/Disconnect/Reset 有界同步与失败恢复（`openmvpluginconnect.cpp`）
- Start/Stop：
  - 队列排空（1.5s）、脚本状态查询（2s）、`scriptStop` 确认（`scriptStopDone`）、文本 drain（1.5s / 64 轮 / 256KiB）、预览丢弃与在途事务排空；**总预算 4s**，所有等待轮询 `m_shuttingDown`（50ms/25ms 级）可中止。
  - 不再主动发 `frameSizeDump` 去“排空图像”；依赖取消+在途边界+`invalidateFrames`，避免连续预览下误判失败而断开。
  - 失败/超时绝不执行 `scriptExec`；提示用户并安全复位/断开；成功时显式恢复 `m_running` 与按钮；失败后忽略迟到的全局 `scriptRunning` 回复直到重连。
  - Start 在 `importHelper` 之后再次检查 `m_shuttingDown`，避免关机期间启动脚本。
- Disconnect/Reset：未连接仍恰好发一次 `disconnectDone`；Busy 不再误发；Busy 时登记一次 `workingDone` 重试；真正执行时才发 `disconnectDone`；关机模式跳过日志 drain 以给线程回收留预算。
- Close：`closeDeviceBounded`（1.5s；reset 8s）、取消/失败路径及超时均有界；`isTouchToReset` 的忙等改为事件循环；错误文案带端口/诊断。
- 连接：无端口/诊断提示；打开串口重试由 `forever` 改为 **3 次/5s** 上限且可被关机中止；每次重试重置 `errorMessage2`；超时未收到 `openResult` 不再误当成功；固件版本/架构/传感器/MTU/停止/预览等待均支持关机中止；握手失败重试 `RECONNECTS_MAX=10` 之上再加 **15s 总预算**。
- 关机宏 `RECONNECT_*` / `CLOSE_RECONNECT_*` 在 `m_shuttingDown` 时不再安排重连，改为回 `workingDone`。

### S06 — 关闭生命周期、线程回收与保存文件
- `aboutToShutdown`：
  - 幂等 + 5s 硬上限 watchdog + 恰好一次 `asynchronousShutdownFinished()`。
  - 先 `cancelAllPendingCommands`、`invalidateFrames`、`m_ioport->cancelCurrentCommand()`；按连接/工作状态编排 disconnect；同步路径先有界停扫端口/解码/串口线程再返回 `SynchronousShutdown`。
  - 完成路径按剩余预算回收扫描线程（≤500ms）、解码线程（≤700ms）、串口工作线程（≤700ms），超时只记录、不 `QThread::terminate`。
  - 修复新引入的**线程退出自锁**：`worker::destroyed → thread::quit` 改为 `DirectConnection`（`quit()` 线程安全），否则 GUI 在 `wait()` 时 queued `quit` 永远投递不到；扫描线程同理。线程/worker 指针改用 `QPointer`，等待超时后不会悬空访问。
  - `m_shuttingDown` 贯穿 `processEvents`、自动重连、Start/Stop/Connect/Save、延迟回调与关机宏。
- `saveFileOverSerial`：
  - 所有出口经统一 `finishWorking` 恰好发一次 `workingDone`（修复关机等待不到信号只能等 watchdog、保存循环继续写板的问题）。
  - 所有等待有界（8s/步、总上限按文件大小放宽，最小 120s）且轮询 `m_shuttingDown`；关机/取消给出明确失败，不再报成功；`verifyFile` 等待按 `(size/1024)*50ms` 放宽。
  - 去除 `QThread::msleep(100)`；`contents.remove(0,...)` 的 O(n²) 改为按偏移切片；失败/取消/关机不弹模态框。
- 其他：删除死代码 `updateExamplesFromUrl` 及未挂载的 GitHub/Gitee 更新 action；新文件模板 `00-Micropython-Basics` → `01-Micropython-Basics`；`developement` 拼写统一为 `development`；`m_bootloaderAction`/`m_eraseAction` 初始化为空并在触发前判空。

### S07 — 串口枚举与诊断（`tools/myqserialportinfo.*`、`openmvplugin.*`、`connect.cpp`）
- 默认构造 `MyQSerialPortInfo` **不再运行 `lsusb`**（原始实现 Linux 上对每个端口调用外部进程，是枚举卡顿/卡死源）；仅 `-list_ports` 等显式 `enrichFromUsb=true` 时才运行，`QProcess` 有界（300ms/1000ms + kill）并缓存失败结果。
- Linux 快速补全：直接读 sysfs 的 `serial`/`manufacturer`/`product`（`/sys/class/tty/<port>/device/..`）；`lsusb` 缓存键改为 `端口|vid:pid`，避免同 VID:PID 多板串号。
- `filterPorts` 简化为仅按 VID/PID + 串号过滤，不再承担 DFU 枚举；`m_serialNumberFilter` 统一大小写（参数 `.toUpper()` 与端口串号比较一致）。
- 后台扫描线程/定时器成员化：单飞（`m_scanRequestPending`）、连接中/关机时不扫描、1500ms 缓存、退出时有界停止；串口枚举不再阻塞 GUI 或连接流程。
- 连接用缓存（无缓存时一次轻量直扫）；`waitForCamera` 250ms 事件循环等待，不再每轮强制扫描/忙等。
- 无端口对话框给出逐端口原因：非 USB 端口、非 CanMV VID:PID、bootloader/DFU 串号（本构建不支持）、串号过滤不匹配、候选端口；并保留 `-list_ports` 提示。
- 握手失败有总预算；打开失败有次数/总时长限制；错误信息保留端口与原始原因（Linux 权限提示保留）。

### S09 — 构建、CI、打包、lint 与离线测试
- `make.py`：修 ruff；子模块/版本缺失、Qt/MinGW/IFW 缺失提前给出明确错误；Windows qmake 自动发现（PATH → `QTDIR`/`QT_ROOT_DIR` → `D:\QT`/`C:\Qt`/`~/Qt`）；保持原产物名（`canmv-ide-windows-4.0.9.exe` / `-installer-archive.7z`）与语义。
- `package.ps1`：参数化、版本从 branding 读取（4.0.9）、Qt 6.5.3/IFW 4.7/CMake 3.30.5 默认值、`-DryRun`/`-OutputName`。
- `.github/workflows/{main,commit}.yml`：ubuntu-22.04 + windows-latest；上传 `build/canmv-ide-*`；artifact `canmv-ide-<host>`；release 合并 `artifact/*`；stable tag / development push k230；签名条件两分支；`changelog.json` 改为 CanMV + v6 占位符。
- `README.md`、`docs/build-manifest.md`：构建/打包/工具链/许可证/BLOCKED/已知限制；K230 capability 开关与 CLI 行为；T00 基线与最终构建记录（§10）。
- `scripts/lint.py`、`scripts/verify.py`、`scripts/cppcheck-suppressions.txt`：Python(ruff E4/E7/E9/F) + YAML/JSON + C++(cppcheck warning,performance,portability；门禁 error+warning=0)；并发编辑保护；仅 3 项已审阅历史/第三方抑制；失败路径自检。
- `tests/`：纯 Python 离线 usbdbg 协议/超时/帧组装/取消/预算/mailbox 模型与 45 个用例（**非实机、非真实 C++ 驱动**）。
- `OpenMV.json.in`：`-auto_update`/`-auto_erase`/`-form_key` 标注本构建不支持；`-auto_connect` 不应用 auto update/erase。
- `src/app/CMakeLists.txt`：app target 加 `SKIP_PCH`，消除 3 条上游无效 PCH 警告（app 仅两个源文件，无性能损失）。

### 显式能力开关（取舍）
- `OPENMV_BOOTLOADER_UPDATE_ENABLED 0`、`OPENMV_CAM_REGISTRATION_ENABLED 0`（`openmvplugin.h`）。
- K230 构建不提供/不执行 bootloader、DFU、firmware 刷写、flash erase、bricked 恢复与 OpenMV 相机注册；`-auto_update`/`-auto_erase`/`-form_key` 仍解析但仅记录警告并走普通连接；无端口时不再弹出 “is it bricked?” 刷机流程；启动/连接时明确警告；文档与 `OpenMV.json.in` 同步。
- 理由：上游 K230 已移除 DFU 枚举与 UI、无硬件可验证、无条件恢复 `forceBootloader` 会重新引入未经验证的刷写/挂死路径。若将来开启 flag，需先修 DFU 枚举、空 action 触发、bootloader 无超时等待、`-auto_connect` 入口等（见 §6）。

## 3. 修改文件与提交

子模块 `qt-creator` 提交：`d662bc26cabd0d52cb6a5099f7953173a6ffddf1`（detached HEAD，相对 `47e7d55`）

14 个文件（+2626 / -762）：
- `src/app/CMakeLists.txt`
- `src/plugins/openmv/OpenMV.json.in`
- `src/plugins/openmv/openmvplugin.{h,cpp}`
- `src/plugins/openmv/openmvpluginconnect.cpp`
- `src/plugins/openmv/openmvpluginio.{h,cpp}`
- `src/plugins/openmv/openmvpluginserialport.{h,cpp}`
- `src/plugins/openmv/openmvpluginfb.cpp`
- `src/plugins/openmv/histogram/openmvpluginhistogram.{h,cpp}`
- `src/plugins/openmv/tools/myqserialportinfo.{h,cpp}`

外层仓库（同一最终提交，包含子模块指针 `d662bc26`）：
- 修改：`.github/workflows/{changelog.json,commit.yml,main.yml}`、`README.md`、`make.py`、`package.ps1`
- 新增：`docs/build-manifest.md`、`docs/fix-report.md`、`scripts/{lint.py,verify.py,cppcheck-suppressions.txt,README.md}`、`tests/{usbdbg_model.py,test_usbdbg_protocol.py,run_tests.py,README.md}`
- 未纳入版本控制：`build/`、`FromGPT/`（仓库外）。

## 4. 实测命令与结果

### 4.1 最终构建与打包（`make.py`）

```powershell
cd D:\vscode\project_canmv_ide\canmv_ide
python make.py --no-sign-application --no-sign-installer
```

- **exit 0**；`build/make-final.log`：1465 行，**0 `warning:` / 0 `error:`**。
- 产物：

| 产物 | 大小 | SHA-256 |
|---|---:|---|
| `build/canmv-ide-windows-4.0.9.exe` | 194.45 MB | `5BA98FD34750A427385259C8E9C9C6DAA9BB89539E232E3354C03E982B19305A` |
| `build/canmv-ide-windows-4.0.9-installer-archive.7z` | 162.68 MB | `C10556528A871B7C055A565534EFE87E5DAC0A918D480632E27B6EA5F3C96E7D` |
| `build/lib/qtcreator/plugins/libOpenMV.dll`（安装树同） | 5.54 MB | `6E633326CE010ECB1A71A5295B9F747890D6C77E1F617770C417AEB78A82A1FF` |

- 安装树：`build/install`（含 Qt6 DLL、`bin/qt.conf`、插件、share）；`build/bin/canmvide.exe` 为构建树可执行文件。

### 4.2 冒烟测试（无板）

```powershell
workdir: build\install
PATH=C:\Windows\System32;C:\Windows
.\bin\canmvide.exe -list_ports
```

- exit 0；stdout 空、stderr 空（本机无匹配 OpenMV 串口）。证明安装树可执行文件、Qt 依赖与 OpenMV 插件可加载，`-list_ports` 路径干净退出。
- 说明：本机启动完整 GUI（`-settingspath` 临时目录）后 `CloseMainWindow` 未在 8s 内退出（首次启动界面/模态窗口，无法无人值守关闭），已终止该进程；**不将此算作关闭路径通过证据**，GUI/关闭稳定性仍属 BLOCKED。

### 4.3 Lint 与离线测试（最终稳定快照 21:34:14；日志 `build/lint/`）

| 命令 | 结果 | 日志 |
|---|---|---|
| `python scripts\lint.py --only cpp`（冷缓存，12 个改动 C++ 文件） | **PASS**，exit 0；0 error / 0 warning；16 条 performance advisory（useInitializationList=9、passedByValue=5、postfixOperator=2，非门禁） | `build/lint/cppcheck.log`、`lint-summary.log` |
| `python scripts\verify.py` | **PASS**，exit 0（2.2s 热缓存） | `build/lint/verify.log` |
| `python tests\run_tests.py` | **45/45 PASS**（0.007s） | `build/lint/tests.log` |
| ruff（含在 verify） | 6 个 Python 文件 0 error | `build/lint/python-ruff.log` |
| YAML/JSON（2 workflow + changelog.json） | 解析与结构 OK | `build/lint/yaml.log` |
| 基线回归 `--cpp-root build\lint\baseline-probe --cpp-scope core` | 预期 **FAIL**：0 error / 1 warning（S01 `uninitMemberVar`）/ 16 advisory | `build/lint/baseline-probe-cppcheck*.log` |

- 改动文件指纹：`git diff 47e7d55 -- src/plugins/openmv | git hash-object --stdin` = `b53642d63febdfc4f2a30e4f6a3997f689f7ae51`（验证时）。
- `build/lint/final-verification.md` 为 verifier 的完整原始记录（build 目录被 gitignore）。
- 未检查项：`OpenMV.json.in` 与 `src/app/CMakeLists.txt` 不在 lint 范围，由构建与模板 JSON 校验覆盖（模板解析 17 个参数通过）。

## 5. 未运行 / BLOCKED

- **实机全部项（无 K230 板/固件）**：连接/握手、预览、Start/Stop、断开/Reset、断线重连、退出残留、文件保存完整性与校验、100 次连断压力、bootloader/DFU/firmware 刷写、flash erase、bricked 恢复、相机注册。离线模型与 `-list_ports` 不能替代。
- **T02 新 VS Code 插件**：仓库/需求不在本地；未评估、未修改。
- **完整 GUI 关闭路径**：冒烟中首次启动窗口无法无人值守关闭（见 4.2），未取得正常关闭/退出残留的实测证据；线程回收逻辑仅离线审阅+编译通过，需实机/手工验证。
- **CI**：未在 GitHub 实际运行；`install-qt-action`、Windows 签名分支、release 资产合并待首次运行确认。
- **macOS / Linux 构建与安装包**：未运行（仅 Windows 实测）。
- **安装包实际安装/静默安装/卸载**：未运行 `canmv-ide-windows-4.0.9.exe` 安装流程（避免改动本机环境）；IFW 打包命令 exit 0、产物已生成。
- **代码签名**：按要求 `--no-sign-application --no-sign-installer` 跳过，产物未签名。
- **16 条 performance advisory**：未清理（非门禁）；若要求“连 performance 也 0”，需逐条处理或 `--cpp-strict` 审阅。
- **既有未启用子模块**（qlitehtml/qbs/perfparser/googletest）：未初始化，默认构建不需要。

## 6. 残余风险与后续建议

1. **真实链路时序未验证**：有界 drain、取消/超时后关闭端口重同步、迟到回复隔离、脚本停止确认均按 USBDBG 帧边界设计，但真实 K230 固件延迟/丢包/大帧行为仍需实机验证；极端情况下超时会走断开/重连，属预期安全降级。
2. **关机路径**：`aboutToShutdown` 有 5s watchdog；若某阶段（如模态对话框、串口 worker 阻塞在不可取消的 `open`）拖延，watchdog 到点会完成异步关闭并记录日志，但不会强制终止线程；实机需验证“保存中/连接中/预览中关 IDE”无残留进程与迟到写操作。
3. **线程回收**：已用 DirectConnection + QPointer 修复自锁/悬空风险；超时分支只请求退出不等待，若持续超时会在日志中体现。
4. **Bootloader/DFU 死代码**：capability=0 时不可达；若未来开启，需先修 DFU 枚举（当前恒空）、`m_bootloaderAction`/`m_eraseAction` 触发路径、`bootloaderStart` 无超时等待、`-auto_connect` 绕过、以及 `updateCam`/版本检查等 `#if 0` 入口，并在实机验证后才能启用。
5. **`-auto_connect`**：仅自动触发正常连接，不带 `-auto_update`/`-auto_erase` 参数（已在 README/help 说明）。
6. **模态对话框与关机**：连接/保存中的错误/提示框可能延迟关闭到 watchdog；建议后续统一为非模态或关机时抑制。
7. **遗留 payload/元数据**：安装包仍含 OpenMV 固件/驱动/OpenMV 命名元数据；属产品/合规清理，不在本次稳定性范围。
8. **`read` 超时/`Partial` 语义**：`Partial` 保留原数据但不视为成功；上层按失败/重连处理；真实固件是否允许部分读后继续，需实机确认。

## 7. 回滚

- 子模块：`git -C canmv_ide/qt-creator revert d662bc26cabd0d52cb6a5099f7953173a6ffddf1`（或 `git checkout 47e7d55` 后重新构建）。
- 外层：`git -C canmv_ide revert <外层最终提交>`；该提交同时恢复子模块指针与脚本/文档/测试。
- 仅回滚本地产物：删除 `canmv_ide/build/canmv-ide-windows-4.0.9*` 与 `build/install`；源代码改动不受影响。
- 基线构建可复现：`git -C canmv_ide/qt-creator checkout 47e7d55`，清理 `build/` 后按 `docs/build-manifest.md` §3 重新 configure/build。
- 本次未执行 `git push`；所有提交仅在本地仓库。

## 8. 下一任务建议（按优先级）

1. **实机验收（P0，当前最大缺口）**：按 `FromGPT/` 的验收矩阵连接 K230（或兼容 OpenMV 固件）验证连接/预览/Start/Stop/断开/重连/保存文件/退出；重点测“保存中关机、连接中关机、连续预览下 Stop”。
2. **正常 GUI 关闭/退出残留验证**：手工打开-关闭 20 次、连接-断开-退出、保存中关闭，检查进程/线程/日志（`openmv.*` logging category）。
3. **T02 评估**：拿到新版 VS Code 插件仓库后单独做对比与迁移决策；不在旧 IDE 路线内混做。
4. **CI 首跑**：触发 GitHub workflow，核对 Qt/IFW 安装、unsigned/signed 分支、release 资产与 changelog。
5. **收尾项**：若验收要求 performance advisory 清零，则清理 16 条；决定是否移除/启用 legacy bootloader/DFU/updateCam 死代码并补测试；评估安装包 OpenMV 遗留 payload 的合规清理。
