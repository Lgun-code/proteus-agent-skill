# 通用工程创建、原生验证与只读重画工作流

## 1. 创建与离线编辑

标准入口：

```python
from proteus_compat import Environment, ProjectAdapter, AdaptiveSession, AdaptiveSimulation, load_profile

profile = load_profile()
env = Environment.discover(profile=profile)
adapter = ProjectAdapter(env, profile=profile)
```

- **新建空电路**：`circuit = adapter.create()`（底层使用本机探测到的 `Rescap.pdsprj` 作为空布局底座，不会改动官方模板原件）。
- **编辑已有工程**：`circuit = adapter.open(path)`（保留已识别器件与导线几何；仅在完整识别单用户页、CDB v7、无未知对象时允许重写，未知结构自动拒绝以防静默丢对象）。
- **器件查询与导入**：
  - 先用 `adapter.library().get(name, library)` 查引脚、默认参数、封装和模型。
  - 再用 `circuit.import_device(name, library, package=...)` 导入。多封装芯片（如 `STM32F103C8`）显式传 `package`。
- **坐标与连线**：
  - `circuit.add(device, ref, value, x, y)` 后，一律用 `circuit.pins(ref)` 读取真实引脚名称、世界坐标（整数 `100000 = 1 mm`，Y 向上）和出线方向。
  - 自动布线只有有限正交候选；发生绕行、重叠或失败时，调整元件位置、传明确正交拐点 `points=[...]` 或改用同名网络标号，绝不跳过失败连线继续标成功。
  - 元件文字留白用 `circuit.update(ref, label_offsets={...})` 调整。
- **固件路径**：在 MCU 的 `PROGRAM` 属性中优先写相对短路径（如同目录 ASCII 名称 `app.hex`），保证交付目录移动到任意位置仍可打开运行。

---

## 2. 原生保存、SDF 网表与隔离桌面仿真

- **单次会话推荐流程**：优先直接调用 `scripts/finalize_pdsprj.py`，在 1 次隔离桌面会话里串行完成：注入原生 GBK 2D 中文标注 → 关闭电流箭头 → 导出原生 SDF → 原生 `Save As` 升级为本机 `RELEASE/FILEVER` → 可选运行 VSM 并在暂停态导出 300 DPI 彩图。
- **为什么用 `Save As` 而不是原地升级 `Save`**：在部分 Proteus 8.x 版本（尤其是 8.17）中，从旧 `FILEVER=840` 模板原地保存会报 `Application failed to save project file`；用 `AdaptiveSession.save_as(new_path)` 另存到新路径可稳定生成本机正式原生格式且保留源文件不变。
- **原生 SDF 网表验收**：
  - 核对器件清单、值、模型属性及跨区网络端点。
  - 匿名网编号允许重排，但命名网络、每条网上的 `ref.pin` 集合、电源参考 `PR` 端子必须与设计一致。
  - 含中文属性时自动按 UTF-8 / GBK / CP1252 依次解码，避免乱码误判。
- **仿真验证分级（严格区分证据层级）**：
  1. **结构验证**：文件重开一致 + 原生 SDF 网表匹配 + 固件 HEX 校验和通过。
  2. **运行验证**：隔离桌面 VSM 稳定保持 `running` 无弹窗/无 SPICE 奇异矩阵 + 实际输出证据（如 300 DPI 彩图确认屏幕首帧/LED 点亮、图表 CSV 或串口日志）。
  3. **交互与精确定时**：仅当 `proteus-profile.json` 标明本机为匹配 8.16 DLL 指纹的构建时，才可调用 `run_for()` 和 `press()/release()`；其他版本把按键/菜单/传感器交互留给用户手动验收，或在明确要求时通过诊断固件/激励验证。

---

## 3. 只读分析与“从零重画”规范

当用户要求“照原图从零重画、不要复制粘贴”时：
1. 将输入 `.pdsprj` / `.DSN` 视为只读规格，不直接另存、不做整张剪辑导入、不替换整个已画的 `ROOT.DSN`/`ROOT.CDB`。
2. 先用 `scripts/probe.py --project <path>` 检查结构；若离线解码器拒绝（如旧版 CDB、额外图表或 2D 标注），用 PID 隔离的原生 SDF 提取完整电气规格，再结合只读二进制/结构检查核对器件参数、坐标与标注。
3. 以 `adapter.create()` 空电路为起点，逐个导入器件库定义、逐项放置元件、端子、连线与中文标注；固件若无需修改可直接复用原 HEX 与源码。
4. 交付前对照原网表核对器件值、关键网络、电源轨与固件相对路径，如实列出每一项已核对维度与任何未能复刻的对象。
