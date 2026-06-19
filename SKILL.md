---
name: ltspice-schematic-generation
description: >
  用 LTspice + Python(spicelib) 生成可读的 .asc 原理图并跑仿真。
  包含 .asc 格式规范、引脚坐标计算、.raw 读取的正确方法，
  避免手写坐标/解析器导致的反复错误。
version: 1.2
---

# LTspice 原理图生成与仿真

> **触发条件**：用户要求设计电路、画原理图、跑 SPICE 仿真、分析频率响应时。
> 特别注意：此 skill 针对 Windows 原生 LTspice（非 Wine）。

## 环境信息

- **LTspice 路径**：`C:\Users\Wilsonzeng\AppData\Local\Programs\ADI\LTspice\LTspice.exe`
- **Python 3.12**（含 numpy/matplotlib/spicelib）：`C:\Users\Wilsonzeng\AppData\Local\Programs\Python\Python312\python.exe`
- **MCP ltspice server**：已配置（47 工具），但 `create_netlist`/`plot_waveform`/`add_component` 有已知 bug，**不能完全依赖**（详见下方「ltspice-mcp 工具已知 bug」）
- 工作目录建议：`D:\hermes\<项目名>\`
- **文件命名**：只用 `[a-z0-9_-]`，短名称（≤8 字符）。绝不包含 `...`、`*`、空格、中文。

## 黄金法则（违反 = 浪费大量轮次）

### ❌ 绝对不要做
1. **不要手写 .raw 二进制解析器** — 用 `spicelib.RawRead`
2. **不要手猜引脚坐标** — 用 `symbol_info` 查或用 Python 脚本计算
3. **不要用 `.cir` 当原理图给用户看** — 用 `.asc`
4. **不要重定义内置模型**（如 2N3904）— LTspice 自带
5. **不要用 `LTspice.exe -?`** — GUI 程序会弹窗卡死
6. **不要直接调用 LTspice.exe**（会阻塞）— batch 仿真用 `LTspice.exe -b file.asc`（subprocess capture_output），**绝不**用 `cmd.exe //c start` 打开 GUI（GUI 进程继承 pipe 导致 hermes 后台会话卡死不退出）
7. **不要在 .asc 的 TEXT 行写中文/Unicode** — `.asc`→`.net` 转换时 UTF-8 中文变成乱码注释，`-b` batch 解析器报 "Expected device instantiation or directive here" 并拒绝运行。标题、注释一律用英文；GUI 打开不受影响。
8. **不要在 .asc 中手动 .include standard.bjt** — `npn`/`pnp` 符号会自动 `.lib` 加载内置模型（`.net` 中可见 `.lib standard.bjt`），手动 `.include` 同一文件导致重复加载。仅纯 `.cir` netlist 需要手动加载（配合 `find_model(include_builtin=true)` 获取 `.include` 路径）。
9. **不要用特殊字符命名 SPICE 文件**（`...`、空格、中文、`*`）— LTspice `-b` 打不开含 `...` 的文件名，bash glob 把 `*` 当通配符。文件名只用 `[a-z0-9_-]`。
10. **不要用同名 FLAG 代替导线**（严重视觉问题）— 两个相邻引脚贴同名 `net()` 标签在电气上等效于连接，但 LTspice GUI 中会显示为两个散落的标签、看不到导线。规则：
    - **近距离元件（<200 grid 单位）**：必须用 `connect()` / `wire()` 画导线
    - **FLAG/`net()` 只用于**：电源（VCC/GND/Vee）、跨远距离信号总线（如 `out` 从电路左端引到右端负载）、测试点
    - 判断标准：打开 .asc 如果看到一堆散落元件+标签但没几条导线 = 做错了
11. **运放/非标准符号必须先查 `symbol_info` 补全 PIN_OFFSETS** — AscBuilder 的 `PIN_OFFSETS` 字典默认只含 voltage/res/cap/ind/npn/pnp/diode/opamp。用了不存在的符号 → `comp()` 会打印警告、`pin()`/`connect()` 抛 KeyError → 引脚悬空。遇到新符号先 `mcp_ltspice_symbol_info(symbol="xxx")` 查引脚坐标，手动加到脚本的 `PIN_OFFSETS` 字典里再继续。

### ✅ 正确做法
1. 生成 `.asc` 原理图（用户可在 LTspice GUI 中查看和编辑）
2. 用 Python 脚本程序化计算所有引脚坐标（见下方模板）
3. 用 `spicelib.RawRead` 读仿真结果
4. 用 `LTspice.exe -b file.asc` 跑 batch 仿真
5. 检查生成的 `.net` 文件确认无 NC 节点

## .asc 文件格式规范

```
VERSION 4
SHEET 1 <width> <height>
WIRE x1 y1 x2 y2          ; 导线（必须是正交的）
FLAG x y netname          ; 网络标签（坐标必须精确在引脚上）
SYMBOL symname x y R0     ; 放置元件
SYMATTR InstName R1       ; 元件编号
SYMATTR Value 10k         ; 元件值
TEXT px py Left 2 !.ac dec 200 1Meg 100Meg   ; SPICE 指令（!开头=directive）
```

**关键点**：
- `.model`/`.ac`/`.tran` 等指令必须放在 `TEXT` 行中，以 `!` 前缀标记为 SPICE Directive
- `FLAG` 的坐标必须**精确等于**目标引脚的绝对坐标
- 导线 `WIRE` 只能正交（水平或垂直），斜线用两段 L 形

## 符号引脚偏移量表（R0 旋转下，相对元件放置原点）

| 符号 | 名称 | 引脚 | 偏移 |
|------|------|------|------|
| `voltage` | 电压源 | +: (0,16) -: (0,96) | +在上，-在下 |
| `res` | 电阻 | A: (16,16) B: (16,96) | A在上，B在下 |
| `cap` | 电容 | A: (16,0) B: (16,64) | A在上，B在下 |
| `ind` | 电感 | A: (16,16) B: (16,96) | A在上，B在下 |
| `diode` | 二极管 | A:(16,0) K:(16,64) | A在上(anode)，K在下(cathode)，尺寸与 cap 相同 |
| `npn` | NPN三极管 | C: (64,0) B: (0,48) E: (64,96) | C右上，B左中，E右下 |
| `pnp` | PNP三极管 | C: (64,0) B: (0,48) E: (64,96) | 同NPN |
| `nmos`/`pmos` | MOSFET | D: (64,0) G: (0,48) S: (64,96) | 同三极管布局 |
| `opamp` | 3端理想运放 | invin:(-32,48) noninvin:(-32,80) out:(32,64) | ⚠️ 需 `.lib opamp.sub` |
| `opamp2` | 5端运放符号 | IN+:(-32,80) IN-:(-32,48) V+:(0,32) V-:(0,96) OUT:(32,64) | 需手动指定模型 |
| `UniversalOpAmp2` | 5端通用运放 | IN+:(-32,16) IN-:(-32,-16) V+:(0,-32) V-:(0,32) OUT:(32,0) | 自带 level2 模型 |

> **运放引脚别名**：AscBuilder 支持 `+`/`-`/`OUT`/`in+`/`in-` 等通用名，自动映射到实际引脚名。
> **始终用 `mcp_ltspice_symbol_info` 或上表验证坐标，不要猜。**

> ⚠️ **禁止擅自修改 skill 文件**（SKILL.md / gen_asc_template.py / references/）。除非用户明确要求"修改 skill"或"更新技能"，否则 skill 是只读的。发现 skill 有错或需要改进时，在回复中告诉用户，由用户决定是否修改。

## 生成 .asc 的 Python 模板

完整模板见 `scripts/gen_asc_template.py`，核心是 **`comp()` 记住元件位置 → `connect()` 自动算坐标布线，零手算**。

```python
import sys; sys.path.insert(0, r"<skill_dir>\scripts")
from gen_asc_template import AscBuilder

b = AscBuilder(width=1152, height=688)

# 放置元件（记住位置，后续 connect 自动查坐标）
b.comp("VBB", "voltage", "0",       64, 96)
b.comp("Rb1", "res",     "1k",     240, 96)
b.comp("Cc1", "cap",     "10n",    336, 256)
b.comp("Q1",  "npn",     "2N2222", 640, 336)

# 布线：直接按 "Ref.Pin" 连接，自动算坐标 + L 形弯折
b.connect("VBB.+", "Rb1.A")       # VBB正极 → Rb1上端
b.connect("Cc1.B",  "Q1.B")        # 耦合电容 → 基极

# 快捷操作
b.gnd("Q1", "E")                   # 发射极贴 GND 标签
b.net("Q1", "C", "out")            # 集电极贴 "out" 网络标签
b.text_directive(64, 600, ".tran 0 3m 0 20n")

# 一键保存 + 跑仿真
b.save_and_run("D:/hermes/circuit.asc")
```

**核心 API**：
| 方法 | 作用 | 示例 |
|------|------|------|
| `comp(ref, sym, val, x, y)` | 放置元件并记住位置 | `b.comp("R1", "res", "1k", 240, 96)` |
| `pin(ref, pin_name)` | 查引脚绝对坐标（不用手算） | `b.pin("Q1", "B")` → `(640, 384)` |
| `connect(from, to, prefer)` | 两引脚自动布线 | `b.connect("R1.B", "Q1.B")` |
| | prefer: `"auto"`(先水平) / `"v_first"`(先垂直) | `b.connect(p1, p2, prefer="v_first")` |
| `wire(p1, p2, prefer)` | 两坐标点手动布线 | `b.wire((256,192), (256,384))` |
| `wire_h(x1, x2, y)` / `wire_v(x, y1, y2)` | 水平/垂直直线 | `b.wire_h(100, 300, 200)` |
| `junction(pins, bus_y)` | 多引脚汇合到公共总线 | `b.junction(["Q1.E","Q2.E","Q4.C"])` |
| `gnd(ref, pin)` | 引脚贴 GND | `b.gnd("Q1", "E")` |
| `net(ref, pin, name)` | 引脚贴网络标签（**远距离信号专用**） | `b.net("Q1", "C", "out")` |
| `flag(x, y, net)` | 指定坐标贴标签 | `b.flag(704, 48, "vcc")` |
| `clone()` | 深拷贝（同一电路跑不同分析） | `b2 = b.clone()` |
| `save_and_run(path, timeout)` | 保存 + LTspice batch 仿真 | `b.save_and_run("circuit.asc")` |

### 布线策略（决定用 WIRE 还是 FLAG）

| 场景 | 用什么 | 原因 |
|------|--------|------|
| 相邻元件连接（<200 格） | `connect()` / `wire()` | GUI 中可见导线，清晰 |
| 同行/同列引脚 | `connect()` (auto) | 直线或 L 形 |
| L 形穿不过元件时 | `connect(prefer="v_first")` | 改变弯折方向绕开 |
| 多引脚汇合（如差分对 tail） | `junction(["Q1.E","Q2.E","Q4.C"])` | 自动画公共总线 |
| 电源/地 | `gnd()` / `flag()` | FLAG 是标准做法 |
| 输出节点引到远端负载 | `net()` + 同名 FLAG | 跨整张图布线会很乱 |
| **相邻元件代替布线** | ❌ **禁止用同名 net()** | GUI 看不到导线，视觉断裂 |

> **原则：所有坐标由代码计算，不要手算。** 放置元件时定一个大致坐标网格（16 的倍数），
> 连线、标签全部通过 `connect()`/`pin()`/`gnd()` 自动计算。

## 验证流程（每生成一个 .asc 后必做）

```bash
# 1. 跑 batch 仿真
"C:/Users/Wilsonzeng/AppData/Local/Programs/ADI/LTspice/LTspice.exe" -b circuit.asc

# 2. 检查 .net 文件无 NC 节点
cat circuit.net | grep NC && echo "ERROR: 有未连接引脚!" || echo "OK"

# 3. 检查 raw 文件（>0 bytes = 仿真成功；注意 .op 的 raw 天然很小~800B）
ls -la circuit.raw
```

### 仿真失败时的调试流程

> **交付前必跑**：`python scripts/check_wiring.py circuit.asc` — 自动检查浮空 FLAG、未连接引脚、FLAG 过度使用（飞线代替布线）。通过后再跑仿真。

```bash
# 1. 读 .net 文件确认网表正确（LTspice 从 .asc 自动生成 .net）
cat circuit.net          # .net 是 UTF-8，cat 可读

# 2. 读 .log 文件找错误（⚠️ .log 是 UTF-16LE 编码！cat 输出全是乱码）
# 必须用 Python 解码：
python -c "
with open('circuit.log', 'rb') as f:
    data = f.read()
text = data.decode('utf-16-le') if data[:2]==b'\\xff\\xfe' else data.decode('utf-8',errors='replace')
print(text[:2000])
"

# 3. 常见错误模式：
#    - "Expected device instantiation or directive here" → .asc 中有中文/乱码注释
#    - "Undefined model XXX" → .cir 缺 .include，或 .asc 用了非标准符号
#    - "multiple definitions" → 重复 .include 了 standard.bjt
#    - raw 文件 0 bytes → 看上一步 .log 找语法错误
```

## .include / .lib 路径规则

- **路径分隔符用正斜杠 `/`**，绝对不用反斜杠 `\`。Python→.asc 写入时 `\` 会被多重转义变成 `\\\\`，导致路径无效。
  - ✅ `.include "C:/Users/.../standard.bjt"`
  - ❌ `.include "C:\Users\...\standard.bjt"` （Python 写入后变 `C:\\\\Users\\\\...`）
- `.cir` 纯 netlist 需要手动 `.include` 或 `.lib` 加载模型库（batch 模式不自动加载）。
- `.asc` 用 `npn`/`pnp` 符号 + `Value=2N2222` 时**自动** `.lib standard.bjt`，不要重复手动 `.include`。
- 用 `find_model(name="2N2222", include_builtin=true)` 获取正确的 `.include` 路径和用法。

### 运放模型加载（与晶体管不同！）

| 符号 | 自动加载？ | 需要做什么 |
|------|-----------|-----------|
| `npn`/`pnp` | ✅ 自动 `.lib standard.bjt` | 直接用，Value 写型号 |
| `nmos`/`pmos` | ✅ 自动 `.lib standard.mos` | 直接用 |
| `opamp` | ❌ **不自动加载** | 必须加 `b.text_directive(x, y, ".lib opamp.sub")`，opamp.sub 在 LTspice lib.zip 内 |
| `opamp2` | ❌ **不自动加载** | 需手动指定模型并 `.lib` |
| `UniversalOpAmp2` | ✅ 自带模型 (`.lib UniversalOpAmp2.lib` 由 ModelFile 自动加载) | AscBuilder **自动处理**：`comp()` 检测到 UniversalOpAmp 系列时自动写 `SpiceModel level2` 而非 `Value`。如果手写 .asc，注意 `.subckt` 实名是 `level2` 不是符号名 |

## ltspice-mcp 工具已知 bug（v0.2.1）

| 工具 | Bug | 绕过方案 |
|------|-----|----------|
| `create_netlist` | `name` 参数长名称（>8字符或含特定模式）被截断为含 `...` 的路径，导致后续所有 MCP 调用 file not found | 直接用 `write_file` 写 `.cir`，跳过 MCP 命名层 |
| `plot_waveform` | `signals=["V(out)","V(mod)"]` 数组格式报 `'all' was expected` | 用 Python + spicelib + matplotlib 自行画图 |
| `run_simulation` | 传入含 `...` 或 `*` 的路径报 file not found | 确保路径纯 ASCII 短名称，或用 terminal 直接调 LTspice.exe -b |
| `add_component` / `apply_schematic_ops` | 某些版本会崩溃 | 用 Python 脚本直接生成 .asc 全文 |

> **优先策略**：用 `write_file` 直接生成 `.cir`/`.asc` 全文 + terminal 调 `LTspice.exe -b` 跑仿真，
> 比依赖 MCP 工具更可靠。MCP 工具适合读结果（`get_waveform`、`signal_stats`、`simulation_summary`）。

## 读取 .raw 仿真结果

```python
from spicelib import RawRead
import numpy as np

raw = RawRead("circuit.raw")

# ⚠️ 新版 spicelib: 用 get_trace_names() 而非 _traces 属性
print(raw.get_trace_names())  # 查看可用信号

freq = np.real(raw.get_trace('frequency').get_wave())  # 注意 np.real()！
vout = raw.get_trace('V(out)').get_wave()               # AC 分析返回 complex

mag_db = 20 * np.log10(np.abs(vout) + 1e-15)
phase = np.angle(vout, deg=True)
```

> 模板自带辅助函数 `read_raw()` 和 `get_wave()`，自动处理 API 适配和 frequency 的 complex dtype。

**坑**：
- `frequency` trace 是 complex dtype 但虚部=0，必须 `np.real()`
- 不要用 `.axis.data`，用 `.get_wave()`
- AC 分析的 V(out) 是复数，用 `np.abs()` 和 `np.angle()`
- 新版 spicelib 无 `_traces` 属性，必须用 `get_trace_names()` 和 `get_trace(name).get_wave()`

## 画 Bode 图

```python
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei']
plt.rcParams['axes.unicode_minus'] = False
```

## 常见 LTspice 内置模型（不需要自定义 .model）

2N3904, 2N2222, 2N3055, BD139, BD140, IRF150 等标准器件都在 `standard.bjt` / `standard.mos` 中。
自定义 .model 与同名内置模型冲突会报 "multiple definitions"。

**.asc vs .cir 模型加载差异**：
- `.asc` 中放置 `npn`/`pnp`/`nmos` 等符号 → LTspice **自动** `.lib standard.bjt` 加载模型（.net 中可见）
- `.cir` 纯 netlist → 模型**不自动加载**，必须手动 `.include`（用 `find_model(include_builtin=true)` 获取路径）

> 已验证的基极调幅电路模板：`circuit-simulation` skill 的 `templates/am-base-modulator.asc`

## LTspice batch mode 命令

```bash
# 跑仿真（.asc 或 .cir/.net 均可）— 这条不会卡，batch 模式无 GUI
LTspice.exe -b circuit.asc

# 打开原理图 GUI（⚠️ 仅用户明确要求时才执行！）
# 在 hermes chat -q / 后台会话中，GUI 进程继承 stdout pipe 导致进程卡死不退出。
# 自动化流程中绝不执行此命令，只生成 .asc 文件并告知路径让用户自己打开。
```

## 完整工作流模板

1. **（经典电路）先搜参考设计**：教材级拓扑（调幅/振荡器/滤波器/功放等）上网搜标准电路图和典型参数，直接借鉴成熟方案再微调，避免凭记忆猜拓扑导致多轮试错。搜索关键词用中文电路名+原理（如"大信号基极调幅电路 原理"）。
2. 设计电路（确定拓扑和参数——参考上一步搜索结果或自行推导）
3. 写 Python 脚本生成 `.asc`（程序化计算坐标）
4. `LTspice.exe -b` 跑仿真（batch 模式，不打开 GUI）
5. `grep NC circuit.net` 检查无断线
6. `spicelib.RawRead` 读结果 + matplotlib 画图
7. **告知用户 .asc 文件路径**，由用户自行在 LTspice GUI 打开查看（⚠️ 不要自动执行 `cmd.exe //c start` 打开 GUI——会卡死进程）

## 按电路类型索引（设计前按需加载 references/）

不同电路类型的设计参数和避坑经验放在 `references/` 子文件中，避免 SKILL.md 膨胀浪费上下文。
**触发某类电路时，用 `skill_view(name, file_path)` 加载对应文件。**

| 电路类型 | 参考文件 | 核心要点 |
|---------|----------|---------|
| 调幅/谐振/丙类放大 | `references/hf-circuit-design.md` | RFC 注入、Class C 偏置、谐振回路计算、Hilbert 包络提取 ma |
| 振荡器(LC/晶体) | `references/oscillator-design.md` | 起振条件、.ic 种子 vs startup、Rp 限幅、频率测量 |
| _(后续添加)_ | | 滤波器、混频器等 |

### 已验证电路模板（`templates/`）

| 模板文件 | 电路 | 验证结果 |
|---------|------|---------|
| `templates/am-base-modulator.asc` | 大信号基极调幅（Class C, f₀=1MHz, 2N2222） | ma≈50%, RFC 注入, `.tran` 验证通过 |

> 模板可直接 `write_file` 复制到工作目录后用 `LTspice.exe -b` 跑仿真，
> 或在 GUI 中打开修改参数。
