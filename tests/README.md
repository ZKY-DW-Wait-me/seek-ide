# 离线协议/逻辑测试（Python reference model + 生产 C++ Qt Test）

> **范围声明：本文件目录 `tests/*.py` 是纯 Python 的离线参考模型，不是实机测试，也不是真实 C++/Qt 驱动测试。**
> 它不打开串口、不连接开发板、不执行固件、不加载 Qt 库。45 项 Python 测试通过只说明模型契约自洽，
> **不能**写成生产协议回归通过。
>
> **生产 C++ 的 Qt Test / fake transport 测试在 [`tests/cpp/`](cpp/README.md)**：它直接编译并运行
> `qt-creator/src/plugins/openmv/` 下的生产 transport/IO/decoder 源码，由 fake device 驱动（不接实机），
> 是 R1–R4 的回归测试。运行入口：`python scripts\cpp_tests.py`（`scripts\verify.py` 默认包含）。
>
> 实机/真实 USB 链路验证仍需在有板子时单独进行，当前标记为 **BLOCKED**。

## 文件

| 文件 | 作用 |
|---|---|
| `usbdbg_model.py` | 参考模型：虚拟时钟、可编排假串口、命令读取状态机、帧分块组装/代际、解码 mailbox、会话状态机 |
| `test_usbdbg_protocol.py` | 45 个 `unittest` 用例（见下） |
| `run_tests.py` | 运行入口；打印范围声明与汇总，0 tests 或失败均返回非零 |

## 运行

```powershell
cd D:\vscode\project_canmv_ide\canmv_ide
python tests\run_tests.py                 # 全部离线测试
python tests\run_tests.py --quiet
python -m unittest discover -s tests -p "test_*.py" -v
```

或统一入口（默认包含生产 C++ Qt Test；需要 Qt 6/CMake/Ninja）：

```powershell
python scripts\verify.py                  # lint + Python 参考模型 + 生产 C++ Qt Test
python scripts\verify.py --skip-cpp-tests # 没有 Qt 工具链时只跑 lint + Python 模型
python scripts\cpp_tests.py               # 只构建并运行生产 C++ Qt Test
```

日志：`build/lint/cpp-tests.log`（C++）、`build/lint/tests.log`（Python 模型）、`build/lint/verify.log`。
`cpp_tests.py` 只依据本次生成的 `build/tests-cpp/qt-test-results.txt` 判定 PASS：结果文件缺失、
Totals 缺失/不可解析、或关键功能用例未实际 PASS 都返回非零，不再仅凭退出码通过。

## 对齐的契约（Python 参考模型；R3 之前的重同步语义已落后于生产 C++）

状态、预算常量与生产 C++ 基本对齐；**但 R3 之后，生产 C++ 的重同步已改为
`USBDBG_QUERY_STATUS (0x8D)` / `0xFFEEBBAA` 标记**，本 Python 模型仍保留旧的“有界 drain 后继续用端口”
假设。凡涉及超时后重同步、取消后重开、迟到尾部隔离的权威行为，以 [`tests/cpp/`](cpp/README.md) 与生产
`openmvpluginserialport.cpp` 为准，不要把下面的旧 drain 描述当成生产同步证明。

- 命令终态：`Ok / Partial / TimedOut / Cancelled / Disconnected`（任务书里的 "Timeout" 对应 `TimedOut`），
  每个命令恰有一个终态；`CommandRunner.run` 的 `on_result` 回调恰好调用一次。
- 读循环：
  - overall deadline 从**读阶段开始**计时，**不因进展重置**（`test_overall_deadline_is_not_reset_by_progress`）。
  - 只有 idle/stall 计时器在收到数据时重置。
  - frame dump 用固定 200ms stall（`test_frame_dump_stall_uses_short_budget_and_recovers`）；
    **Python 模型仍按旧口径**做有界 drain 后继续用端口；生产 C++ 自 R3 起必须先通过
    `USBDBG_QUERY_STATUS (0x8D)` / `0xFFEEBBAA` 标记确认对齐，否则关闭端口并报 `Disconnected`
    （权威测试见 `tests/cpp` 的 `lateFrameTailAfterDrainWindowIsResynchronized` /
    `resyncFailureClosesPortAndReopenRequiresStatusMarker`）。
  - abortOkay 的 `TX_BUF` 用 idle stall（串口 1000ms / WiFi 3000ms；测试用比例缩短的 `TimeoutConfig`），
    模型返回 `Partial` 且 `ok=True`、端口保持打开；生产 C++ 自 R3 起仅在标记重同步成功后返回 `Partial`，
    否则关闭端口并报 `Disconnected`。
  - 普通命令超时/数据不足 → 关闭端口并视为 fatal（`test_non_abortable_stall_waits_for_overall_deadline`、
    `test_partial_ordinary_response_is_fatal_partial`、`test_ordinary_timeout_closes_port_and_reopen_recovers`）。
  - 断线及时返回 `Disconnected`，不等 overall deadline（`test_disconnect_is_reported_promptly`）。
  - 轮询间隔 > 0，无响应时无忙轮询；取消在 1 个 poll 周期内生效（`test_no_response_times_out_without_busy_polling`、
    `test_cancel_during_read_is_honoured_within_one_poll`）。
- 预算（模型常量与 `openmvpluginio.h`/`openmvpluginserialport.h` 对齐）：
  - 维度 8192、像素 16 Mi、帧字节 64 MiB、chunk 数 16384、MTU 64..4096（默认 4096）、
    TX buffer 16 MiB、读缓冲/响应上限 64 MiB、连续帧失败容忍 10 次。
  - 校验发生在发出任何 `FRAME_DUMP` 之前：`test_frame_budget_rejections_send_no_commands`、
    `test_frame_size_validation`、`test_plan_chunks_and_mtu_bounds`、`test_learned_mtu_validation_and_chunk_usage`。
  - 学到的 MTU 越界（0/负/32/63/4097/1GiB 等）被拒绝，**保留先前有效 MTU**（初始默认 4096，
    与 `OpenMVPluginIO` 的 "invalid learned MTU ... keeping" 一致）；chunk 请求永不超过有效 MTU。
- 帧代际（epoch + generation/sequence）：
  - 新 frame size 清空旧 assembly（`test_new_frame_size_supersedes_incomplete_assembly`）。
  - 失败丢整帧、丢弃未发送 chunk；不完整帧永不发布、不显示（`test_chunk_overflow_fails_frame`、
    `test_partial_frame_failure_keeps_previous_complete_frame_and_decode`）。
  - **上一张完整帧及其解码结果不被后续帧失败误清**：`visible_frame` 与 mailbox 中的 in-flight 解码保留
    （`test_partial_frame_failure_keeps_previous_complete_frame_and_decode`、
    `test_eleven_consecutive_frame_failures_are_fatal_until_reopen`）。
  - `stop`/`invalidate`/`disconnect`/`reopen` 使 epoch++：旧帧不再显示，旧解码结果到达时被丢弃
    （`test_invalidate_makes_old_decode_results_stale`、`test_disconnect_invalidates_epoch_and_stale_decode`、
    `test_stop_before_next_frame_invalidates_old_decode`）。
  - 模型假设迟到 chunk 在 drain 中被丢弃、不污染下一帧；旧 generation 的 `feed` 被计为 stale 丢弃
    （`test_late_chunk_is_drained_and_does_not_pollute_next_frame`、`test_new_frame_size_supersedes_incomplete_assembly`）。
    **注意：生产 C++ 不再把 drain 视为同步证明，迟到尾部恢复由 `tests/cpp` 的标记重同步测试覆盖。**
- 取消：
  - 仅 shutdown/disconnect 取消 in-flight：传输层关端口保协议同步，返回 `Cancelled`，下一帧需重连
    （`test_shutdown_cancel_mid_frame_requires_reopen_and_recovers`）。
  - preview stop 只丢弃未发送的预览 chunk，in-flight chunk 走到帧边界；下一帧无需重连即可恢复
    （`test_stop_during_inflight_chunk_lets_chunk_finish`、`test_stop_between_chunks_drops_unsent_commands`）。
  - 取消与响应竞态：若在结果发出前观察到取消，则终态为 `Cancelled`（取消优先），且只产生一个终态
    （`test_cancel_wins_when_final_bytes_arrive_in_same_poll`）。
- 连续帧失败计数：
  - 会话成员，非 static；成功帧清零、新 epoch 清零；前 10 次失败可容忍，第 11 次失败为 fatal
    （`test_failure_counter_is_per_session_and_resets`、`test_eleven_consecutive_frame_failures_are_fatal_until_reopen`）。
- 解码 mailbox：1 in-flight + 1 pending（**本模型保留 R1 之前的旧口径**）：
  - 新帧到来时替换旧 pending；模型在 in-flight 完成且已有 pending 时**丢弃刚完成的旧结果、直接解码 pending**
    （`test_one_in_flight_one_pending_latest_wins`、`test_session_mailbox_keeps_latest_complete_frame`）。
    **生产 `OpenMVPluginIO::frameDecoded` 已在 R1 改为先显示当前会话完成帧、再派发 pending；**
    该旧口径只用于历史对照，生产行为以 `tests/cpp` 的 `continuousInputStillDisplaysCompletedFrame` 为准；
  - 仅当 epoch 仍为当前时才显示；旧 epoch 结果丢弃
    （`test_invalidate_clears_displayed_and_drops_stale_result`、
    `test_stale_in_flight_frees_slot_and_pending_promotes`、`test_unowned_or_duplicate_result_is_dropped`）。
- wire format 不变：`0x30, opcode, LE32 arg`，`FRAME_DUMP` 的 arg 即 chunk 字节数
  （`test_wire_format_unchanged`、`test_complete_frame_assembles_from_chunks`）。
- 预算常量与 Qt 头文件约定值一致（`test_budget_constants_match_the_agreed_qt_header_values`）；
  如 C++ 常量调整，请同步 `usbdbg_model.py` 顶部常量与该测试。

## 明确未覆盖 / 需 Lead 注意

1. **不是实机验证**：真实 USB 时序、固件行为、板端断线/重启、K230 摄像头负载、100 次连断均未测试，标 BLOCKED。
2. **不是真实 C++ 执行**：本目录不加载 Qt、不编译生产 C++。Qt 信号/queued connection、QThread 退出、
   `std::atomic_bool` 跨线程可见性、真实 `QImage` 解码、deleteLater/事件循环行为由 **`tests/cpp/`（生产 C++
   Qt Test）** 覆盖；实机 USB 等待语义仍由硬件验收覆盖（BLOCKED）。
3. 模型用虚拟时钟与脚本化事件，比例缩短了超时（`FAST` 配置）；真实默认值为 5000/1000/200ms（WiFi 10000/3000ms）。
4. **旧口径风险（模型仍保留）**：有界 drain 只能吸收窗口内迟到字节，drain 窗口之后才到的旧尾部不能证明同步。
   生产 C++ 自 R3 起改用 `USBDBG_QUERY_STATUS (0x8D)` 标记重同步，失败则关闭端口并要求重开时再次通过标记探测；
   相关负向测试见 `tests/cpp`（旧的 R2 代码在 `build/r3-test-prefix.log` 中失败）。
5. 多出预期长度的响应：模型记录 `extra_bytes_discarded`；生产 C++ 自 R3 起不再把多余字节当可忽略数据，而是视为
   失步并走标记重同步，失败则关闭端口报 `Disconnected`。实机行为仍待验收。
6. `stop` 在最后一个 chunk 已在途时到达：模型按「chunk 到帧边界后若帧已完整则正常发布」处理；
   若 Lead 希望 stop 连完整帧也丢弃，需要同步调整模型与测试。
7. `TimedOut` 命名：任务书文字是 "Timeout"；Qt WIP 枚举是 `TimedOut`。若最终枚举改名，请同步修改
   `usbdbg_model.py` 与测试断言（集中定义在 `CommandStatus`）。
8. 常量如 `OPENMV_MAX_*` / `SERIAL_*` 调整时，请同步更新 `usbdbg_model.py` 顶部常量与相关边界测试。
9. 代际命名映射：模型 `Frame.epoch` ↔ C++ `m_frameEpoch`；模型 `Frame.generation` ↔ C++
   `m_frameSequence`。模型在帧开始时递增 generation（便于观察每次帧尝试），C++ 在完整帧提交解码时递增
   并携带 epoch；两者对「旧帧/旧解码结果不得污染或显示」的约束一致，评审时请按语义而非字面序号对应。

## 模型内部结构（便于评审）

- `VirtualClock`：确定性毫秒时钟，支持 `schedule(at_ms, callback)`（用于注入取消/停止）。
- `FakePort`：按 `PortEvent` 时间表交付数据/断线；`write_delay_ms` 模拟写阻塞期取消。
- `CommandRunner`：单命令读循环；返回 `CommandResult`，经 `on_result` 恰好回调一次。
- `FrameAssembler`：`begin/feed/fail/reject/new_epoch`；维护 `visible`、`events`、`dump_failures`、`stale_chunks`。
- `DecodeMailbox`：`submit/complete/invalidate`；1 in-flight + 1 pending。
- `DebugSession`：`fetch_frame`（header 校验 → chunk 计划 → 逐块命令 → 组装 → mailbox），
  `reopen/disconnect/invalidate/stop_preview/complete_decode`。
