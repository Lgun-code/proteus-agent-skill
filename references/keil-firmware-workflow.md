# Keil 固件修改与静默构建工作流（51 / STM32）

适用于涉及修改或新建 Proteus 配套单片机固件（AT89C51/52、STC89C51/52、STM32F103 等）并生成 `.hex` 的任务。

---

## 1. 修改前检查与引脚表

1. 若输入工程已有源码与 Keil 工程（`.uvproj` / `.uvprojx` / `.uv2`），先只读核对：
   - 实际参与编译的源文件列表（不要靠文件名猜测哪个驱动生效）。
   - 引脚定义、主频/晶振设置、定时器重装值和显示/按键驱动。
   - 修改前为被改动的源码文件创建同目录备份（如 `main_before_edit.bak`）。
2. 先整理完整引脚映射表再写代码：
   - **LED 极性**：LED 经限流电阻接地 → MCU 高电平点亮；LED 经限流电阻接 VCC → MCU 低电平点亮。
   - **三极管驱动**：PNP（9012/8550）通常低电平导通；NPN（9013/8050/2N3904）通常高电平导通。
   - **独立按键**：常见一端接地、一端接上拉 IO，按下为低电平，消抖 10–20 ms，避免长阻塞死循环卡死数码管刷新或按键扫描。

---

## 2. 8051 (C51) 与 STM32 编码要点

### 8051 / Keil C51
- AT89C51 用 `reg51.h`，AT89C52/STC89C52 用 `reg52.h`，使用 `sbit` 映射引脚。
- 避免 C99 写法（如 `for (int i = 0; ...)` 和代码块中间声明变量），变量统一在函数/块开头声明。
- 经典 12T 定时器 1 ms 重装值参考：12 MHz 晶振 → `0xFC18`；24 MHz 晶振 → `0xF830`。确保 Keil 工程晶振与 Proteus 器件 `CLOCK`（纯数值 Hz）一致。
- 中文字模表放 `code const` 区，避免撑爆内部 RAM。

### STM32 / Keil MDK
- 沿用现有库风格（标准外设库 SPL / HAL / 寄存器），不无故引入新框架。
- **Proteus 仿真时钟关键提示**：在 Proteus 中仿真 `STM32F103C8` 时，默认外部 HSE 未启用；若使用标准外设库，注释 `system_stm32f10x.c` 中的 `SYSCLK_FREQ_*` 宏直接跑 **8 MHz HSI**，可避免卡死在 HSE 就绪循环且大幅提升仿真速度。
- 确认目标设置勾选生成 `.hex`（`Create HEX File`），并让 Proteus 原理图 MCU 的 `PROGRAM` 属性指向该最新 HEX。

---

## 3. 自动发现 Keil 并静默编译

`scripts/bootstrap.py` 和 `proteus-profile.json` 会自动记录本机 Keil `UV4.exe` 路径（`keil_toolchains.uv4`），无需硬编码路径。静默编译命令：

```powershell
& "<UV4.exe绝对路径>" -b "<工程.uvproj或.uvprojx>" -j0 -o "<build.log>"
```

- 检查退出码与 `<build.log>`；若 `-o` 日志为空，进一步检查同目录或输出目录下的 `*.build_log.htm`、`*.plg`、`*.M51` 和最新 `.hex` 的修改时间戳。
- 可用 `simulation.firmware_info('<path.hex>')` 校验 Intel HEX 校验和与 EOF 记录。
- 严禁在编译失败时把旧 HEX 当成最新构建结果交付；必须如实汇报错误行、原因与最新编译状态。
