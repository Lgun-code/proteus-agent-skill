# 多版本 Proteus 自适配手册

不同用户电脑上的 Proteus 安装路径、版本号（8.9 / 8.13 / 8.15 / 8.16 / 8.17+）、资源目录（`安装目录\DATA` vs `C:\ProgramData\Labcenter Electronics\...`）以及界面语言（中文汉化、英文原版或其他语言）各不相同。

本技能通过 **「环境自举 (`bootstrap.py`) → 5 阶段隔离画像 (`adapt_proteus.py`) → 运行时配置驱动 (`proteus-profile.json`)」** 让 Agent 在任何新电脑上先完成一次自我适配，再稳定执行所有画图与仿真任务。

---

## 1. 标准首次适配流程

1. **执行环境自举**：
   ```powershell
   py -3.12 "<SKILL_DIR>/scripts/bootstrap.py"
   ```
   检查输出 JSON：
   - `python`：已就绪的虚拟环境 Python 绝对路径。
   - `proteus_installations`：自动扫描到的全部本机 Proteus 安装（含精确 `PDS.EXE` PE 版本号、库 `.LIB` 数量、模板路径和 DLL SHA-256）。
   - `keil_toolchains`：自动扫描到的 `UV4.exe`、`C51.exe`、`armcc.exe`、`armclang.exe`、`arm-none-eabi-gcc`。
   - `profile.status`：
     - `ready`：已有且与当前 `PDS.EXE` SHA-256 匹配，可直接干活。
     - `missing` / `stale_version`：进入第 2 步生成/更新画像。

2. **执行 5 阶段隔离自适配**：
   ```powershell
   & "<venv_python>" -X utf8 "<SKILL_DIR>/scripts/adapt_proteus.py" --out proteus-profile.json --save-global
   ```
   若本机存在多个版本（例如同时装了 8.9 和 8.17），传 `--install "<目标目录>"`；若 `DATA` 在非常规目录，传 `--data "<数据目录>"`。

3. **解读能力矩阵**：
   `proteus-profile.json` 的 `capabilities` 字段会逐项标出本机实测状态：

   | 能力键 | 含义 | 预期跨版本表现 |
   |---|---|---|
   | `offline_create_edit` | 离线创建/保存/重开 `.pdsprj` | CDB v7（8.13–8.17+ 通常直接通过） |
   | `device_import` | 从本机 `.LIB` 导入真实器件 | 只要 `DATA\LIBRARY` 为 v400 `.LIB` 即可通过 |
   | `native_menu_discovery` | 隔离桌面枚举并映射核心菜单 | 中/英文 8.x 自动通过；其他语言或罕见汉化进入手动映射 |
   | `native_netlist` | 调用原生网表编译器导出并解析 SDF | 依赖菜单与按钮映射，通过即具备电气验收能力 |
   | `disable_current_arrows` | 自动关闭“用箭头显示电流方向” | 防止 I²C 总线被 `WPROBE` 拆断 |
   | `native_save_as` | 原生另存为并学习本机 `RELEASE/FILEVER` | 8.16/8.17 等自动记录对应版本号 |
   | `native_saved_reopen` | 原生另存后的文件能否再被离线 `open()` | 若为 `limited`，则采用“先编辑草稿 → 最后一步原生 `Save As`”模式 |
   | `isolated_vsm_run` | 隔离桌面启动/暂停/停止 VSM | 通用支持，不抢占用户桌面 |
   | `color_bitmap_export` | 暂停态导出 300 DPI 256 色彩图 | 自动核对 `1026/1538/3584/157` 控件 ID |
   | `precise_timer_run_for` | 精确微秒定时断点 (`run_for`) | **仅 8.16 指定 `WINCORE.DLL` 指纹支持**；其他版本保持 `unsupported` |
   | `memory_interactive_controls` | 内存级按钮/开关回读 (`press/release`) | **仅 8.16 指定 `ISIS/NETLIST/PRIMS` 指纹支持**；其他版本保持 `unsupported` |

---

## 2. 当 `needs_agent_attention` 非空时，Agent 如何适配新版本

绝不要因为某个新版本的菜单文字、按钮标题或控件 ID 不同就直接放弃，也绝不要修改 Proteus DLL。按以下 4 种常见情况定向适配 `proteus-profile.json`：

### 情况 A：`native_menu_discovery` 返回 `needs_manual_mapping`
- 打开 `proteus-profile.json`，查看 `adaptation_diagnostics.all_menus`（这是从用户本机 Proteus 真实枚举出的全部 `path` 与 `command_id`）。
- 找出缺失的规范键（如 `File/Save Project As`、`Tool/Netlist Compiler`、`System/Set Animation Options`、`File/Export Graphics/Export Bitmap`、`Debug/Run Simulation` 等），把对应的真实 `{"path": "...", "command_id": 1234}` 写入 `proteus-profile.json` 的 `menus` 字段。
- 重新运行 `adapt_proteus.py` 或用 `probe.py` / `finalize_pdsprj.py` 复验。

### 情况 B：对话框标题或按钮文案不匹配（如非标准汉化包、德语/俄语/老版本 8.9）
- 在报错信息中可以看到当前弹窗的真实标题与可用 `Button` 列表（`Available: [...]`）。
- 将映射写入 `proteus-profile.json` 的 `dialogs` 和 `buttons` 字段，例如：
  ```json
  "dialogs": {
    "Save Project As": ["保存工程"],
    "Netlist Compiler": ["网络表编译"],
    "Compile Netlist": ["编译网络表"],
    "Export Bitmap": ["导出位图"]
  },
  "buttons": {
    "File(s)": ["输出文件"],
    "Logical": ["逻辑网表"],
    "Whole Design": ["全图"],
    "Flatten": ["展平"],
    "&OK": ["确定"]
  }
  ```
- `AdaptiveSession` 会优先读取 `proteus-profile.json` 中的映射。

### 情况 C：`color_bitmap_export` 的控件 ID 与 8.16/8.17 不同
- 查看 `profile["export_bitmap"]["all_children"]`，找出对应“300 DPI”“256 Colors”“Output to file”“Select File”的真实 `control_id`，填入 `profile["export_bitmap"]["controls"]` 即可被 `finalize_pdsprj.py` 和 `vsm_capture.py` 自动采用。

### 情况 D：老版本（如 Proteus 8.9）离线 `ProjectAdapter.open()` 或 `create()` 失败
- 先用 `adapt_proteus.py --offline-only` 查看具体报错：
  - 若是缺少 `Rescap.pdsprj` 模板：检查用户安装目录 `SAMPLES` 下是否有其他小型 `.pdsprj`，传给 `ProjectAdapter.create(template=...)`。
  - 若是旧版本 CDB 头或旧 `.LIB` 格式差异导致离线写入拒绝：诚实向用户报告当前版本的离线重写能力边界（例如仅支持原生网表/Keil 固件修改与 VSM 运行，或建议升级至 8.16/8.17），**切勿伪造通过或强行破坏性写入 `.pdsprj`**。

---

## 3. 安全红线（所有版本通用）

- **禁止修改 Proteus 安装目录下的任何 `.EXE` / `.DLL` / `.LIB` 文件**。
- **禁止放宽 `simulation.py` / `interactive_native.py` 的 DLL SHA-256 指纹白名单或猜测内存偏移**。
- **禁止修改官方模板原件**（所有操作均在临时副本中进行，保存前做完整性校验）。
- **禁止按进程名强杀用户的 Proteus 窗口**；仅管理并清理本次会话自己启动的 `PID`。
