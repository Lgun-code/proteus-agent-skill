# 高频器件库与 Proteus 8.x 仿真避坑清单

> **选型总原则**：新建或重画原理图时，优先选用下表已核对过真实仿真模型的高频器件，并在脚本中**显式指定 `器件名@库名`**，防止同名器件落入无仿真模型的库（`PRIMITIVE=NULL`）。换主控、封装、接口或负载后，先用 `scripts/probe.py --device "NAME@LIB"` 在用户本机库中核对实际引脚与模型。

---

## 1. 主控 MCU

| 器件 | 推荐写法 (`器件@库`) | 封装与参数要点 | 仿真避坑 |
|---|---|---|---|
| AT89C51 | `AT89C51@MCS8051` | `DIL40`，常用 `CLOCK=12000000` 或 `11059200` | `CLOCK` 必须写纯数值 Hz；显式接入 `+5V`/`GND` 电源参考（保证 SDF 含 `PR` 源端）；P0 口配 `RESPACK-8@DEVICE`（10k/4.7k） |
| AT89C52 | `AT89C52@MCS8051` | `DIL40` | 同 AT89C51 |
| STM32F103C8 | `STM32F103C8@CM3_STM32` | **显式传 `package='QFP50P900X900X160-48'`**（否则默认可能是 QFN） | `VDD/VSS` 为隐藏电源脚**禁止**再接显式端子；仿真时钟推荐 8 MHz HSI 秒启提速 ~9×；`CRYSTAL@DEVICE` 会触发 `{PINSWAP=1,2}` 报错，HSI 工程无需放置 |
| STM32F103R6 | `STM32F103R6@CM3_STM32` | `TQFP64-12X12MM` | 64 脚工程常用；不要把 C8 引脚映射套到 R6 |
| STM32F103C6 | `STM32F103C6@CM3_STM32` | `QFP50P900X900X160-48` | 48 脚轻量工程常用 |

---

## 2. 显示与指示

| 功能 | 推荐写法 (`器件@库`) | 模型与接法说明 |
|---|---|---|
| 0.96" 四针 I²C OLED | `OLED12864I2C@DISPLAY` | 默认 OLED 选型，写地址 `0x78`（7 位 `0x3C`）。3.3 V STM32 上**纯数字标号直连** `SCL/SDA`（不挂模拟 `4.7k` 电阻），并关闭“用箭头显示电流方向” |
| LCD1602 字符屏 | `LM016L@DISPLAY` | 51 工程首选字符屏（`LCDALPHA`），VEE 接 `POT-HG` 或直接接地 |
| 数码管 | `7SEG-MPX4-CC@DISPLAY`、`7SEG-MPX2-CA@DISPLAY`、`7SEG-MPX8-CC-BLUE@DISPLAY` | `LEDMPX`；注意共阴/共阳极性与驱动代码及位选三极管匹配 |
| 12864 并口屏 / 点阵 | `LGM12641BS1R@DISPLAY`、`MATRIX-8X8-GREEN@DISPLAY` | `KS0108X2.MDF` / `LEDMPX` |
| 指示灯 | `LED-RED@ACTIVE`、`LED-GREEN@ACTIVE`、`LED-YELLOW@ACTIVE`、`LED-BLUE@ACTIVE` | 串 `220`/`330`/`1k` 限流电阻；大图标双色灯可用 `LED-BIGY@ACTIVE`、`LED-BIRG@ACTIVE`；交通灯可选 `TRAFFIC LIGHTS@ACTIVE` |

---

## 3. 按键、开关与模拟输入

| 功能 | 推荐写法 (`器件@库`) | 说明 |
|---|---|---|
| 瞬时按键 | `BUTTON@ACTIVE` | 交付图默认按键（不要用 `LOGICTOGGLE` 替代用户交互按键）；`rotate(90)` 后引脚 `'1'`=下、`'2'`=上；多路按键底部共用一条 `GND` 总线 |
| 自锁/拨动开关 | `SW-SPST@ACTIVE`、`SW-SPDT-MOM@ACTIVE` | 模拟持续状态输入（如人体红外触发、模式切换） |
| 模拟量电位器 | `POT-HG@ACTIVE` | 交互式滑动电位器（常用 `1k`/`10k`）；**引脚 `'1'`=下(GND)、`'2'`=上(VCC)、`'3'`=右侧抽头(ADC)**；多路电位器宜顶部共 `VCC`、底部共 `GND` |
| 光敏电阻 | `LDR@TRXD`、`TORCH_LDR@ACTIVE` | `TORCH_LDR` 支持手电筒距离交互调节 |

---

## 4. 传感器、RTC、EEPROM 与 ADC/DAC

| 功能 | 推荐写法 (`器件@库`) | 关键注意事项 |
|---|---|---|
| 温湿度 | `DHT11@TRXD`（备选 `SHT11@TRXD`） | DATA 脚接 `4.7k`~`10k` 上拉至电源 |
| 单总线测温 | `DS18B20@MAXIM` | DQ 脚接 `4.7k`~`10k` 上拉至 VCC |
| 实时时钟 | `DS1302@MAXIM` | 配 `32.768kHz` 晶振与 `BATTERY@ACTIVE`（`3V`） |
| I²C EEPROM | `24C04A@I2CMEMS` | **`VCC/GND` 为隐藏电源脚（`PP`），禁止显式接 VCC/GND 端子**，否则触发 SPICE 奇异矩阵；`A1/A2/WP` 接地 |
| 串行/I²C/并口 ADC | `ADC0832@NATDAC`、`PCF8591@I2CIO`、**`ADC0808@ANALOG`** | **严禁选 `ADC0808@NATDAC`**（无仿真模型） |
| 并口 DAC | `DAC0832@NATDAC` | 8 位并口 DAC，常配 `LM324@OPAMP` 输出调理 |

---

## 5. 声光报警、驱动与电机（高发踩坑区）

| 功能 | 推荐写法 (`器件@库`) | 避坑与接法说明 |
|---|---|---|
| 有源蜂鸣器 | **`BUZZER@ACTIVE`** | **严禁选 `BUZZER@DEVICE` / `DEVIEEE`**（`PRIMITIVE=NULL` 无声不仿真）；额定电压属性为 **`VNOM`**（如 `VNOM="3V"`，非 `VOLTAGE`），务必设 **`SAMPLERATE="11025"`** 防 4× 拖慢 |
| 无源扬声器 | **`SPEAKER@ACTIVE`** | **严禁选 `SPEAKER@DEVICE` / `DEVIEEE`**；务必设属性 `SAMPLERATE=11025`（默认 `44100` 拖慢 ~4×） |
| 数字发声器 | `SOUNDER@ACTIVE` | 数字驱动发声备选 |
| 三极管驱动 | `PNP@ASIMMDLS`（低电平导通）、`NPN@ASIMMDLS`（高电平导通） | 基极串 `1k`~`10k` 限流电阻；`PNP` 调用 `c.mirror(ref, "y")` 后为标准上 `E`、左 `B`、下 `C` 高边驱动朝向 |
| 继电器与续流 | `RELAY@ACTIVE` + `1N4003@DIODESINC`（或 `1N4007@DIODESINC`） | 线圈电压属性为 **`VALUE`**（如 `"2.5V"`，非 `VOLTAGE`）+ `RCOIL="500"`；`1N4003` `rotate(90)` 后 `A` 下 `K` 上反向并联在线圈两端 |
| 直流/舵机/步进电机与灯 | `MOTOR@MOTORS`、`LAMP@ACTIVE`、`L298@ANALOG`、`MOTOR-PWMSERVO@MOTORS`、`MOTOR-STEPPER@MOTORS` + `ULN2003A@ANALOG` | `MOTOR`/`LAMP` 额定电压属性为 `VALUE="5V"`；单向开关负载由继电器 `NO` 实线直连负载与 LED 指示支路 |

---

## 6. 无源元件与虚拟仪器

- **电阻/电容/排阻**：显式写 `RES@DEVICE`（或模板 `RESISTOR`）、`CAP@DEVICE`（或模板 `CAPACITOR`）、`CAP-ELEC@DEVICE`、`RESPACK-8@DEVICE`，避免与 `DEVIEEE` 同名冲突。
- **串口与虚拟仪器**：`$IVIRTUAL TERMINAL@SYSDVC`（虚拟终端）、`COMPIM@ACTIVE`（串口桥接）、`$ISIGNAL GENERATOR@SYSDVC`、`$IDC VOLTMETER@SYSDVC`、`$IOSCILLOSCOPE@SYSDVC`。
