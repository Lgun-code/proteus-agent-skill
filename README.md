# Proteus Agent Skill（一体化多版本自适应版）

**简体中文** | [English](README.en.md)

[![MIT Licensed](https://img.shields.io/badge/license-MIT-brightgreen.svg?style=flat-square)](LICENSE)

让 AI Agent（Antigravity / Claude Code / Codex / Cursor 等）在 Windows 上**先自动适配你电脑里的 Proteus 8.x 版本**，再通过真实器件库与原生接口为你创建、编辑、重画可继续编辑的 `.pdsprj` 原理图、编译 Keil 固件并在隔离桌面上完成 VSM 仿真验证。

---

## 为什么做这个一体化自适应版本？

很多同学第一次把 Proteus Skill 装到自己电脑上会立刻踩坑：
- 有人装的是 **Proteus 8.9**，有人是 **8.13 / 8.15 / 8.16**，也有人是 **8.17 中文汉化版 / 英文原版**；
- 有人安装在 `C:\Program Files (x86)\Labcenter Electronics\...`，有人装在 `D:\Proteus...`，器件库可能在 `DATA\LIBRARY`，也可能在 `C:\ProgramData\Labcenter Electronics\...`；
- 上游库和 Skill 分仓分发时，不同版本补丁容易脱节，且缺少首次自检与多版本适配引导。

本仓库采用**一体化结构**：把 Skill 指令、多版本自适配脚本、高频器件避坑知识与纯标准库 Python 运行库（`runtime/`）全部打包在一个仓库里，核心特性包括：

1. **零手动配环境（支持离线）**：内置 `scripts/bootstrap.py`，Agent 首次运行自动创建 `.venv-proteus` 并挂载内置 `runtime/`（无网环境自动走 `.pth` 零依赖链接），同时自动发现本机所有 Proteus 与 Keil (`UV4.exe` / `C51.exe` / ARMCC) 路径。
2. **先自适配，再画图（核心亮点）**：内置 `scripts/adapt_proteus.py`，在**隔离 Windows 桌面**（不抢占你的鼠标键盘和屏幕）自动对你的 Proteus 做一次 5 阶段体检，生成专属的 `proteus-profile.json`：
   - 读取 `PDS.EXE` 精确版本号与核心 DLL 指纹；
   - 自动探测界面语言（中文 / 英文 / 其他）并枚举完整原生菜单树与对话框标题；
   - 自动跑通「离线建图 → 器件导入 → 原生 SDF 网表 → 关闭电流箭头 → 原生 Save As 学习本机 `RELEASE/FILEVER` → 隔离桌面 VSM 与 300 DPI 彩图导出」；
   - 若遇到未见过的旧版本或特殊汉化，脚本会输出完整的 `adaptation_diagnostics`（菜单树与控件 ID），让你的 Agent 直接按手册补全映射，无需你手动改代码。
3. **单次隔离会话总装**：内置 `finalize_pdsprj.py` / `vsm_capture.py` / `gen_oled_cn_font.py`，把原生 GBK 2D 中文标注、关电流箭头（解决 OLED I²C NACK）、SDF 校验、原生升级保存与 300 DPI 彩图收拢到 1 次隔离会话完成。
4. **安全克制**：绝不修改 Proteus 安装目录下的任何 `.EXE` / `.DLL` / `.LIB`，绝不绕过 DLL 指纹安全门禁，绝不强杀你正在用的 Proteus 窗口。

---

## 环境要求

- **操作系统**：Windows 10 / 11
- **Proteus**：已安装 Proteus 8 Professional（推荐 8.15 / 8.16 / 8.17，其他 8.x 版本通过首次自适配确定能力边界）
- **Python**：Python 3.10+（推荐 3.12）
- **可选**：Keil C51 / Keil MDK (`UV4.exe`) 或 `arm-none-eabi-gcc`（需要自动编译 MCU 固件时）

---

## 新用户 3 步快速上手

### 第 1 步：把本仓库装进你的 Agent Skills 目录

按你使用的 AI Agent 选择对应目录克隆（仓库根目录即包含 `SKILL.md`）：

- **Antigravity**：放到你的本地 Skill/插件 skills 目录，例如 `~/.gemini/antigravity/skills/proteus-agent-skill`（或当前工作区 `.agent/skills/proteus-agent-skill`）
- **Codex**：
  ```powershell
  git clone https://github.com/Lgun-code/proteus-agent-skill.git "$HOME\.codex\skills\proteus-agent-skill"
  ```
- **Claude Code**：
  ```powershell
  git clone https://github.com/Lgun-code/proteus-agent-skill.git "$HOME\.claude\skills\proteus-agent-skill"
  ```
- **通用 Agent（Cursor / OpenCode 等）**：直接克隆到工作区目录，并让 Agent 先阅读仓库根目录的 `SKILL.md`。

### 第 2 步：首次使用——直接把下面这段话发给你的 Agent

> **直接复制发送即可（首次运行最重要的一步）：**
>
> ```text
> 请使用 proteus-agent-skill。这是我电脑第一次使用这个技能：
> 1. 请先运行 bootstrap.py 自动准备好 Python 环境，并扫描我电脑上的 Proteus 版本和 Keil 工具链；
> 2. 再运行 adapt_proteus.py 在隔离桌面完成对我本机 Proteus 版本的自动适配，生成 proteus-profile.json；
> 3. 如果有菜单或对话框未自动匹配，请按 references/version-adaptation.md 帮我适配好并复测；
> 4. 适配完成后向我汇报本机 Proteus 版本和支持的能力清单，再开始帮我画第一个电路。
> ```

你的 Agent 会自动完成全部环境准备与版本画像，**全程不需要你手动配路径或切窗口**。

### 第 3 步：开始你的电路与仿真任务

适配完成并生成 `proteus-profile.json` 后，后续对话直接提需求即可，例如：
- `用 proteus-agent-skill 从零画一个 STM32F103C8T6 + 四针 OLED12864I2C + 3 个按键 + 蜂鸣器的温控仿真工程，配好 Keil 固件并跑一次首帧验证。`
- `用 proteus-agent-skill 帮我检查并修改这个 51 单片机 Proteus 工程的引脚接线和 Keil C51 代码，编译出最新 HEX。`

---

## 仓库结构

```text
proteus-agent-skill/
├── SKILL.md                             # Agent 主入口（含第 0 步强制自举与多版本自适配）
├── README.md / README.en.md             # 中文 / 英文说明与新用户上手指南
├── agents/openai.yaml                   # Codex 等 Agent 元数据
├── runtime/                             # 一体化内置 Python 兼容运行库（零第三方依赖）
│   ├── pyproject.toml
│   ├── COMPATIBILITY.md
│   └── api/
│       ├── proteus_compat.py            # 多版本探测、PE 版本号读取、Profile 驱动菜单/对话框、隔离桌面
│       ├── proteus_automatic_api.py     # 公开 API 入口
│       └── ...                          # 原理图编解码、器件库、网表、仿真模块
├── scripts/
│   ├── bootstrap.py                     # 第 1 步：纯标准库一键建 venv、装 runtime、扫 Proteus & Keil
│   ├── adapt_proteus.py                 # 第 2 步：5 阶段隔离桌面版本自适配 -> 生成 proteus-profile.json
│   ├── probe.py                         # 快速检查工程可编辑性与器件库引脚/封装/模型
│   ├── finalize_pdsprj.py               # 单次隔离会话总装（GBK 中文标注 + 关箭头 + SDF + 原生另存 + VSM 彩图）
│   ├── vsm_capture.py                   # 改固件后隔离桌面快测与 300 DPI 彩图导出
│   └── gen_oled_cn_font.py              # Windows GDI 宋体生成 SSD1306 16×16 GBK 中文字模（零 Pillow 依赖）
├── references/
│   ├── version-adaptation.md            # 多版本（8.9–8.17+）差异排查与 Agent 自适配手册
│   ├── preferred-parts.md               # 高频器件库映射与空模型避坑清单
│   ├── schematic-layout-guide.md        # 左主控分区布局、四针 OLED 排障、8051 电源网与 2D 中文标注
│   ├── local-workflows.md               # 通用创建/编辑/SDF 验收与从零重画规范
│   └── keil-firmware-workflow.md        # 51 / STM32 Keil 改码与静默构建规范
└── tests/
    └── test_compat.py                   # 通用本地回归测试（可在任意装有 Proteus 的 Windows 电脑运行）
```

---

## 本地自测（开发者/贡献者）

在仓库根目录执行：

```powershell
py -3.12 scripts/bootstrap.py
& ".venv-proteus/Scripts/python.exe" -X utf8 -m unittest discover -s tests -v
& ".venv-proteus/Scripts/python.exe" -X utf8 scripts/adapt_proteus.py --out proteus-profile.json
```

---

## 致谢与许可证

- 本项目底层 `.pdsprj` 编解码与原生会话基础架构源自开源项目 [kudoumakoto6523-design/Proteus_automatic_package](https://github.com/kudoumakoto6523-design/Proteus_automatic_package) 与 [kudoumakoto6523-design/proteus-skills](https://github.com/kudoumakoto6523-design/proteus-skills)（MIT License），在此基础上扩展了多版本 Proteus 8.x（含 8.17 SP2 中文/英文）兼容层、隔离桌面自适配画像、单次会话总装流水线与中文工程实践。
- 本仓库原创文档、脚本与适配代码采用 [MIT License](LICENSE)。Proteus 软件、器件库、模型及第三方固件遵循其各自原有许可，不随本仓库分发。
