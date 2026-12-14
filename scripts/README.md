# scripts/ — lint 与离线验证入口

> 本目录只做静态检查（lint）与离线模型测试编排；**不构建项目、不接触硬件**。
> 构建与成品由 Lead 用 `make.py` 单独执行。实机/真实 C++ 驱动验证依赖开发板，当前 **BLOCKED**。

| 文件 | 作用 |
|---|---|
| `lint.py` | 统一 lint 入口：Python(ruff) + YAML/JSON workflows + C++(cppcheck)；写日志、非零退出 |
| `verify.py` | 一次运行 lint + 离线测试 + 汇总；不调用构建 |
| `cppcheck-suppressions.txt` | 已审阅的 cppcheck 抑制项（仅历史误报/第三方；不得 suppress 真实 warning） |

离线协议模型测试在 [`../tests/`](../tests/README.md)。

## 快速开始

```powershell
cd D:\vscode\project_canmv_ide\canmv_ide

# 一次跑完 lint + 离线测试（推荐入口；约 2 分钟冷缓存 / <5 秒热缓存）
python scripts\verify.py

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
2. 运行 `tests/run_tests.py`（可 `--skip-tests`；`--test-arg=...` 透传）。
3. 打印并写入 `build/lint/verify.log` 的汇总：各步耗时、退出状态、日志路径、总结果。
4. 明确打印：**不构建、不接触硬件；离线模型测试不是实机/真实 C++ 驱动验证**。
5. 常用：`python scripts\verify.py --lint-arg=--cpp-root=<路径>`（对指定检出跑 C++）、`--lint-arg=--cpp-strict`、`--log-dir build\lint-strict`。

## 已知限制

- 没有 clang-tidy/clang-format；C++ 仅 cppcheck（Qt 宏/包含路径的误报已通过 `--library=qt` + 审阅抑制处理），不等价于 clang 静态分析或编译。
- cppcheck 的 advisory（performance/portability）不构成正确性结论；`--cpp-strict` 会因历史风格项失败，需要先逐条审阅（默认不开启）。
- 本脚本不检查 C++ 编译/链接；编译与 0 warning 由 Lead 的构建日志验证。
- 离线模型测试不覆盖真实串口时序、固件行为、Qt 线程与解码器；实机项 BLOCKED。
