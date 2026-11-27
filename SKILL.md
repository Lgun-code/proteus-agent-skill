---
name: proteus-agent-skill
description: 在 Windows 上让 AI Agent 面向用户本机任意 Proteus 8.x 版本（8.9–8.17+，中/英文界面）自动完成环境安装、版本自适配、创建/编辑/重画可编辑 .pdsprj 原理图、器件选型与自动布线、Keil 固件构建及隔离桌面 VSM 仿真验证。用于「Proteus 仿真」「从零画原理图」「照原图重画」「适配我电脑上的 Proteus」「生成单片机点灯/OLED/传感器仿真」「修改 Proteus Keil 代码」等工程任务。
license: MIT
---

# Proteus 多版本自适应自动化技能

本技能采用**一体化分发结构**：内置纯标准库 Python 兼容运行库（`runtime/`，基于上游 `proteus-automatic-api` 扩展的多版本 `proteus_compat` 适配层）与自动化脚本（`scripts/`），不依赖本机私有路径、不依赖外部网络下载 wheel，且可在**隔离 Windows 桌面**上运行原生 Proteus 而不抢占用户屏幕。

核心原则：
- **先适配、再干活**：每台电脑的 Proteus 版本（8.9 / 8.13 / 8.15 / 8.16 / 8.17+）、安装路径、`DATA` 目录位置和界面语言（中/英/其他）都可能不同。首次使用时必须先完成本机环境准备与版本画像（生成 `proteus-profile.json`），再执行原理图绘制或仿真。
- **所有操作基于真实 Proteus 文件与原生接口**：离线构建使用 `ProjectAdapter` + 真实器件库 `.LIB`；原生验证通过 `AdaptiveSession` 驱动自有 PID 进程。绝不通过 OCR、屏幕坐标点击或伪造截图交付，绝不修改 Proteus DLL、注入代码或绕过 DLL 指纹安全门禁。

---

## 第 0 步：首次使用与本机版本自适配（必做）

把“用户只安装了 Proteus，尚未配置 Python 环境或不知道自己的版本差异”视为正常首次使用场景。**环境初始化与版本适配是 Agent 必须亲自执行的步骤，不要只把命令贴给用户等待手动操作。**

`<SKILL_DIR>` 由 Agent 根据当前读取本 `SKILL.md` 的实际目录填写。

### 0.1 一键准备运行环境并扫描本机工具

在用户当前工作目录运行：

```powershell
py -3.12 "<SKILL_DIR>/scripts/bootstrap.py"
```

（若系统无 `py -3.12`，自动改用已检测到的 Python 3.10+ 解释器如 `python`。）

`bootstrap.py` 会自动完成：
1. 在工作目录创建或复用 `.venv-proteus`，安装内置 `runtime/`（无网环境自动降级为 `.pth` 零网络挂载）。
2. 扫描注册表与常见磁盘路径，列出本机所有 Proteus 安装目录、`PDS.EXE` 精确版本号、器件库与模板路径。
3. 扫描本机 Keil (`UV4.exe` / `C51.exe` / `armcc.exe` / `armclang.exe`) 与 `arm-none-eabi-gcc`。
4. 检查是否存在与当前 `PDS.EXE` 指纹匹配的 `proteus-profile.json`。

拿到 JSON 返回中的 `python` 绝对路径，后续所有脚本均使用该解释器执行。

### 0.2 运行多版本自适配并生成本机画像

若 `bootstrap.py` 返回的 `profile.status` 不是 `"ready"`（例如 `missing` 或 `stale_version`），立即执行：

```powershell
& "<venv_python>" -X utf8 "<SKILL_DIR>/scripts/adapt_proteus.py" --out proteus-profile.json --save-global
```

- 如果本机装了多个 Proteus 版本，向用户确认或优先选最高稳定版本，通过 `--install "<安装根目录>"` 显式指定。
- `adapt_proteus.py` 会在**隔离桌面**上用临时副本完成 5 阶段无损探测：
  1. 静态版本、库目录与 DLL 指纹体检；
  2. 离线建图 + 导入真实器件 + 保存重开闭环；
  3. 枚举本机 Proteus 完整菜单树，识别界面语言并自动映射核心菜单；
  4. 实测原生 SDF 网表导出、关闭电流箭头、原生 `Save As`（自动记录本机版本的 `RELEASE/FILEVER`）及可选 VSM 运行 + 300 DPI 彩图导出；
  5. 输出 `proteus-profile.json` 及逐项能力分级矩阵。

### 0.3 处理未自动匹配的版本差异

检查 `adapt_proteus.py` 输出的 `needs_agent_attention` 字段：
- **为空**：本机版本适配完成，直接进入正式电路任务。
- **非空**（例如老版本 8.9、其他语言包或对话框标题不同）：阅读 [多版本自适配手册](references/version-adaptation.md)，读取 `proteus-profile.json` 中的 `adaptation_diagnostics`（含完整菜单树和控件 ID），精准补全该机型的 `menus` / `dialogs` / `buttons` / `export_bitmap` 映射后复跑验证，**不要盲猜或跳过报错**。
- `precise_timer_run_for` 和 `memory_interactive_controls` 仅在 8.16 指定 DLL 指纹下支持，在其他版本显示 `unsupported` 属于正常安全边界，无需也不得尝试绕过。

---

## 默认快速交付流程

1. **明确范围并保护原件**：先区分“从零新建”“修改副本”“照原图重画”还是“仅修改固件”。输入工程只读；草稿、网表、截图、诊断中间文件放在独立临时/构建目录，保持最终交付目录干净。保留相对固件路径（如同目录 `app.hex`）。
2. **先探测再画图**：使用 [probe.py](scripts/probe.py) 一次性核对当前工程能否离线编辑，以及目标器件在本机库中的引脚、封装和模型是否存在：
   ```powershell
   & "<venv_python>" -X utf8 "<SKILL_DIR>/scripts/probe.py" --device "STM32F103C8@CM3_STM32" --package "QFP50P900X900X160-48"
   ```
3. **显式指定 `器件名@库名`**：放置前查 [高频器件与避坑清单](references/preferred-parts.md)，优先选用有真实仿真模型的器件，避开 `PRIMITIVE=NULL` 空模型库（如 `BUZZER@ACTIVE`、`SPEAKER@ACTIVE`、`ADC0808@ANALOG`）。使用 `ProjectAdapter.create()` 新建，`ProjectAdapter.open(path)` 编辑已识别工程；连线严格依据 `circuit.pins(ref)` 返回的逻辑名称与世界坐标（整数 `100000 = 1 mm`，Y 向上）。
4. **工程级布局与中文标注**：遵循 [原理图布局与排障规范](references/schematic-layout-guide.md)——**MCU 靠左**，晶振/复位/排阻紧贴 MCU，显示/传感器/驱动/报警/按键按功能分区排布在右侧与下方；正交走线、避免压线与斜线；按键用常开 `BUTTON@ACTIVE`；用独立原生 2D 中文文本标明模块标题与按键语义。
5. **单次会话总装与验收**：优先复用内置 3 个工具脚本，把“注入原生中文标注 → 关电流箭头 → 导出原生 SDF → 原生 `Save As` 升级为本机版本 → 隔离桌面运行 VSM 与 300 DPI 彩图”合并到 **1 次** Proteus 会话完成：
   - **字模生成**：[gen_oled_cn_font.py](scripts/gen_oled_cn_font.py)（Windows GDI 宋体生成 SSD1306 16×16 GBK 中文字模 `.h`，零依赖，支持 `--mcu stm32|c51`）。
   - **单次会话总装**：[finalize_pdsprj.py](scripts/finalize_pdsprj.py)（自动读取 `proteus-profile.json` 适配本机版本）。
   - **改固件后快测**：[vsm_capture.py](scripts/vsm_capture.py)（已有 `.pdsprj` 仅重编译 HEX 时后台隔离仿真并出图）。
6. **证据优先、不抢桌面**：优先以文本证据（编译结果、SDF 网表、引脚坐标与页边距检查、VSM 运行状态）验收；带屏工程在隔离副本跑一次确认首帧或导出一张 300 DPI 彩图核对，避免截屏轮询。

---

## 实测一次通过避坑铁律

1. **隐藏电源脚禁接显式端子**：`STM32F103C8` 的 `VDD/VSS`、`24C04A@I2CMEMS` 的 `VCC/GND` 为隐藏电源脚（`PP`），由 `PWRRAILS.DAT` 自动供电；再接显式 VCC/GND 符号会触发 `[SPICE] singular matrix` 导致仿真卡死。
2. **STM32F103C8 仿真时钟优先 8 MHz HSI**：Proteus 默认 `STM32F103C8` 未启用外部 HSE（`OSC=0`），`system_stm32f10x.c` 开启 72 MHz 会卡起振且拖慢仿真；直接跑 8 MHz HSI 可秒启且提速约 9 倍。无需强行导入 `CRYSTAL@DEVICE`（会因 `{PINSWAP=1,2}` 被导入器拒绝）。
3. **8051（AT89C51/AT89C52）必须有真实 `+5V/GND` 电源参考**：仅在引脚贴 `$TERPOWER` 符号可能只生成 `PT` 端口而无 `PR` 电源源端，导致奇异矩阵；须接入原生 `+5V`/`GND` 电源参考并在 SDF 中核对 `PR` 节点。8051 `CLOCK` 属性写纯数值 Hz（如 `12000000`），不要写 `12MHz`。
4. **`OLED12864I2C@DISPLAY` 纯数字直连与关电流箭头**：3.3 V STM32 上**不要**在 `SCL/SDA` 挂模拟 `4.7k` 电阻，直接数字标号连通；并在“设置动画选项”关闭“用箭头显示电流方向”（防止 `WPROBE` 切碎 I²C 总线导致地址 `0x78` NACK）。`finalize_pdsprj.py` 已内置自动关闭。
5. **`SPEAKER@ACTIVE` 降采样提速**：显式设 `SAMPLERATE=11025`（默认 `44100` 会拖慢仿真约 4 倍）。
6. **位号规则与分支防碰撞**：所有位号必须含数字（如 `R5`/`SW1`，禁止 `R_RST`/`SW_RST`）；遇到 3 路 T 形上拉分支可拆成同名网络标号的 2 端短线避免路由冲突。
7. **独立桌面彩图导出**：隔离桌面上 `PrintWindow` 会截成黑屏，统一通过原生 `Export Bitmap`（`300 DPI` + `256色` + `输出到文件`）在 VSM **暂停态**导出 BMP 再转 PNG（已封装在 `finalize_pdsprj.py` 与 `vsm_capture.py` 中）。

---

## 按需查阅参考文档

| 场景 | 必读参考 |
|---|---|
| 首次使用、不同电脑 Proteus 8.x 版本/语言适配、排查 `adapt_proteus.py` 报错 | [多版本自适配手册](references/version-adaptation.md) |
| 新建工程、离线编辑边界、原生 SDF 校验、只读分析与从零重画 | [通用工程与重画工作流](references/local-workflows.md) |
| 选型 51/STM32/OLED/传感器/电机/报警/仪器器件与空模型避坑 | [高频器件与避坑清单](references/preferred-parts.md) |
| 多模块分区布局、四针 OLED 排障、8051 电源网与原生 GBK 2D 中文标注 | [原理图布局与排障规范](references/schematic-layout-guide.md) |
| 修改 51/STM32 源码、按键/LED 极性、定时器与 Keil 静默编译出 HEX | [Keil 固件修改与构建工作流](references/keil-firmware-workflow.md) |
