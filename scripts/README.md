# scripts/ — lint、模型测试与生产 C++ 测试入口

> 本目录做静态检查（lint）、Python 参考模型测试和生产 C++ Qt Test 编排。
> `verify.py` 会构建/运行 `tests/cpp` 测试目标（生产 transport/IO/decoder + fake transport），
> 但**不构建 IDE、不接触真实串口/硬件**；IDE 成品由 Lead 用 `make.py` 单独执行。
> 实机验证依赖开发板，当前 **BLOCKED**。

| 文件 | 作用 |
|---|---|
| `lint.py` | 统一 lint 入口：Python(ruff) + YAML/JSON workflows + C++(cppcheck)；写日志、非零退出 |
| `cpp_tests.py` | 构建并运行 `tests/cpp` 生产 C++ Qt Test（fake transport/device；`QT_QPA_PLATFORM=offscreen`）；日志 `build/lint/cpp-tests.log` |
| `verify.py` | 一次运行 lint + Python 参考模型 + 生产 C++ Qt Test + 汇总 |
| `cppcheck-suppressions.txt` | 已审阅的 cppcheck 抑制项（仅历史误报/第三方；不得 suppress 真实 warning） |

- Python 参考模型测试：[`../tests/README.md`](../tests/README.md)（**不加载 Qt/生产 C++，不是生产回归**）。
- 生产 C++ Qt Test：[`../tests/cpp/README.md`](../tests/cpp/README.md)（R1–R4 的权威离线回归；仍需实机验收）。

## 快速开始

```powershell
cd D:\vscode\project_canmv_ide\canmv_ide

# 一次跑完 lint + Python 参考模型 + 生产 C++ Qt Test（推荐入口；首次含测试目标构建约 25s）
python scripts\verify.py

# 没有 Qt 6/CMake/Ninja 时跳过生产 C++ 测试（此时不能声称生产 C++ 已验证）
python scripts\verify.py --skip-cpp-tests

# 只构建并运行生产 C++ Qt Test
python scripts\cpp_tests.py
python scripts\cpp_tests.py --test-filter lateFrameTailAfterDrainWindowIsResynchronized

# 只跑静态检查
python scripts\lint.py

# 只跑 Python + YAML（秒级）
python scripts\lint.py --only python,yaml

# 只跑 C++（auto 范围 = 相对基线 47e7d55 的改动文件）
python scripts\lint.py --only cpp

# 基线/全量核心文件检查（用于回归 S01 等历史问题）
python scripts\lint.py --only cpp --cpp-scope core

# 工具清单与版本
python scripts\lint.py --doctor

# 离线模型测试
python tests\run_tests.py
```

## lint.py 行为

### Python（ruff）
- 扫描 `canmv_ide` 下全部 `*.py`，排除 `qt-creator/`、`build/`、`.git/`、`__pycache__/` 等（`scripts/`、`tests/`、`make.py` 都在内）。
- 固定规则集：`ruff check --isolated --no-cache --select E4,E7,E9,F`（ruff 0.17.7 的默认规则集已含 I/BLE/SIM 等扩展风格规则，不适合作为本仓库门禁；`--isolated` 避免外部配置漂移）。
  `--py-select` 可改；`--py-files` 可指定文件。
- ruff 缺失：回退 `flake8`/`pyflakes`/`python -m py_compile` 产出诊断并给出安装命令；
  该段仍判 FAIL，除非显式 `--allow-fallback`（日志标记 degraded）。
- 安装：`python -m pip install ruff`（本机 0.17.7 已装）。

### YAML / JSON
- 默认解析 `.github/workflows/*.yml|*.yaml|*.json`。
- YAML 用 PyYAML `SafeLoader` + 重复 key 拒绝；JSON 用 `json` + 重复 key 拒绝。
- workflow 结构校验：顶层 mapping、`on` 触发器、非空 `jobs`、job 有 `runs-on` 或 `uses`、`steps` 非空且每步有 `uses`/`run`。
- PyYAML 缺失：报 FAIL 并给 `python -m pip install pyyaml`；不静默跳过。

### C++（cppcheck）
- 根目录：默认 `canmv_ide/qt-creator`；不存在时回退只读副本
  `%LOCALAPPDATA%\Temp\canmv_qt_creator_ro`（可用 `CANMV_QT_CREATOR_RO` 或 `--cpp-root` 覆盖）。
- 文件范围 `--cpp-scope`：
  - `auto`（默认）：相对基线 `47e7d55b6916fb9abb490fe85815c3c2c242c783` 的改动文件（`git diff` + untracked，限定 `src/plugins/openmv`）；无改动或 git 不可用时回退核心 OpenMV 文件集。
  - `changed`：只查改动文件（无改动则 0 文件 PASS）。
  - `core`：9 个核心文件（serialport/io/connect/plugin/myqserialportinfo）。
  - `--cpp-files`：显式文件（相对仓库根或 openmv 插件目录）。
- 命令：`cppcheck --enable=warning,performance,portability --std=c++17 --language=c++ --inline-suppr --suppress=missingIncludeSystem --suppress=missingInclude --library=qt --quiet --template=... --cppcheck-build-dir=<按 cpp-root 分目录的缓存> -j N --suppressions-list=scripts/cppcheck-suppressions.txt <files>`。
- 门禁：**`error` + `warning` 必须为 0**；`performance`/`portability` 作为 advisory 记录（不 gate）。
  `--cpp-strict`（等价 `--cpp-gate all`）把 advisory 也纳入门禁。
- 抑制策略：见 `cppcheck-suppressions.txt` 顶部注释。仅 3 项已审阅历史项：
  1. `qcustomplot` 第三方库；
  2. `openmvplugin.h` 中 `openTerminalMenuData_t` 聚合体（默认构造后字段均被赋值，历史误报；若该文件出现新的 uninit，请复核）；
  3. `myqserialportinfo.h` getter 按值返回（沿用 `QSerialPortInfo` 风格，历史项）。
  **S01 的 `uninitMemberVar` 不在抑制列表**：对基线快照跑 `--cpp-scope core` 会报出 `openmvpluginserialport.cpp:344` 唯一 warning（证据：`build/lint/baseline-probe-cppcheck.log`）。
- 并发编辑防护：运行前后对输入文件做 mtime/size 快照；若 cppcheck 期间文件被修改（如 Lead 正在写补丁），该段报
  `input file(s) changed while cppcheck was running ... rerun lint after edits settle` 并失败，不把半写入文件当代码错误。
- 性能：冷缓存约 1–2 分钟（12 文件，`-j 4`）；热缓存 <1 秒。缓存位于 `build/lint/cppcheck-cache-<root-hash>/`（按根目录隔离，避免跨 checkout 复用旧路径）。
- 安装：`scoop install cppcheck`（本机 2.23.0 已装）；也可 `choco install cppcheck` / `apt-get install cppcheck`。

### 日志与退出码
- 日志目录默认 `build/lint/`（`--log-dir` 可改）：
  - `lint-summary.log`：本次汇总；`python-ruff.log`、`yaml.log`、`cppcheck.log`、`cppcheck-raw.log`。
  - `tests.log`、`verify.log`（由 `verify.py` 写）。
  - `baseline-probe-cppcheck*.log`：基线 S01 检出证据（人工生成，保留）。
  - `final-verification.md`：最终一次验证的完整记录（命令、结果、advisory 清单、已审阅抑制、未覆盖项；见本文件所在仓库的 `build/lint/`，`build/` 被 `.gitignore` 忽略，不提交）。
- 退出码：`0` 全部通过；`1` 有 lint 失败/发现；`2` 参数/工具配置错误（如缺少必需工具）。`verify.py` 任一步骤失败即非零。

## verify.py 行为

1. 运行 `scripts/lint.py`（默认全部三项，可 `--skip-lint`；`--lint-arg=...` 透传 lint 参数）。
2. 运行 `tests/run_tests.py`（可 `--skip-tests`；`--test-arg=...` 透传）——纯 Python 参考模型。
3. 运行 `scripts/cpp_tests.py`（可 `--skip-cpp-tests`）——构建并运行 `tests/cpp` 生产 C++ Qt Test；
   工具链缺失时该步失败并提示，可用 `--skip-cpp-tests` 显式跳过（跳过时不能声称生产 C++ 已验证）。
4. 打印并写入 `build/lint/verify.log` 的汇总：各步耗时、退出状态、日志路径、总结果。
5. 明确打印：**不构建 IDE、不接触硬件；Python 模型不是生产 C++；生产 C++ 测试也不等于实机验证**。
6. 常用：`python scripts\verify.py --lint-arg=--cpp-root=<路径>`（对指定检出跑 C++）、`--lint-arg=--cpp-strict`、`--log-dir build\lint-strict`。

## cpp_tests.py 行为

- 自动发现 Qt 6（`--qt-dir`/`QT_DIR`/`QTDIR`/`QT_ROOT_DIR`，默认探测 `D:\QT\6.5.3\mingw_64`）、
  CMake、Ninja、MinGW；`cmake -S tests/cpp -B build/tests-cpp -G Ninja ...` 构建
  `tst_openmv_production`，再用 `QT_QPA_PLATFORM=offscreen` 运行。
- 编译的生产源码：`openmvpluginserialport.cpp`、`openmvpluginio.cpp`、`openmvpluginshutdown.cpp`、
  `tools/myqserialportinfo.cpp`；fake 设备替换真实 USB 串口，不触碰硬件。
- **结果文件严格校验（N2）**：每次运行前删除旧文件，以 `-o <build-dir>/qt-test-results.txt,txt`
  运行并把结果文件内容写入日志；**只从本次结果文件判断 PASS**。结果文件缺失/为空/过期、
  `Totals:` 行缺失或不可解析、failed/skipped/blacklisted 非 0、任一关键功能测试未实际出现
  `PASS`、或 passed 数量与“关键测试数 + initTestCase/cleanupTestCase”不一致，均 FAIL。
  当前 20 个关键功能测试 + 2 个框架用例 = `Totals: 22 passed`（关键清单含 N1 follow-up 的
  connect 控制流程、探测写失败、探测取消、迟到成功、迟到失败、超 settle 窗口六项）。
- `--test-filter` 只允许 20 个关键测试名；过滤运行时只执行所选测试，并要求所选测试 + 框架测试
  全部 PASS（未知名称 exit 2；不允许 0 用例被当成 PASS）。
- 统一日志 `build/lint/cpp-tests.log`（含 configure/build/run 命令、完整 QtTest 结果文件与校验结论）。
- 退出码：`0` 通过；`1` 构建或测试失败/结果文件缺失或校验失败；`2` 缺少工具链或非法参数/过滤名。

## 已知限制

- 没有 clang-tidy/clang-format；C++ 仅 cppcheck（Qt 宏/包含路径的误报已通过 `--library=qt` + 审阅抑制处理），不等价于 clang 静态分析或编译。
- cppcheck 的 advisory（performance/portability）不构成正确性结论；`--cpp-strict` 会因历史风格项失败，需要先逐条审阅（默认不开启）。
- `cpp_tests.py` 只构建测试目标（production 源文件 + fake transport）；IDE 的链接/安装包由 Lead 的 `make.py` 验证。
- Python 模型不覆盖真实串口时序/固件/Qt 线程；生产 C++ Qt Test 覆盖 Qt 信号、线程退出、真实解码与 fake transport 的时序，
  但不等于实机 USB 行为；实机项 BLOCKED。
