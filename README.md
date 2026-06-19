# ltspice-schematic-generation

> 用 Python 程序化生成 LTspice 可读的 `.asc` 原理图，并跑仿真、分析结果。

为 [Hermes Agent](https://github.com/NousResearch/hermes-agent)（或任何支持 SKILL.md 的 AI agent 框架）设计的技能包。让 AI 能自主设计电路、生成原理图、运行 SPICE 仿真、分析波形——全程零手算坐标。

## 这是什么

传统上，让 AI 画 LTspice 原理图需要：
- 手算每个元件的引脚坐标（容易出错）
- 手写 `.asc` 文本（编码问题多）
- 处理模型加载、编码、命名等各种坑

这个 skill 封装了一个 `AscBuilder` Python 类，把上面全部自动化：

```python
from gen_asc_template import AscBuilder

b = AscBuilder(width=1152, height=688)

# 放置元件（记住位置，后续自动查坐标）
b.comp("R1", "res", "1k", 240, 96)
b.comp("Q1", "npn", "2N2222", 640, 336)

# 自动布线（零手算坐标）
b.connect("R1.B", "Q1.B")           # 自动 L 形弯折
b.connect("R2.A", "Q1.B", prefer="v_first")  # 可选弯折方向
b.junction(["Q1.E", "Q2.E", "Q4.C"])  # 多线汇合

b.gnd("Q1", "E")                    # 引脚贴 GND
b.net("Q1", "C", "out")             # 引脚贴网络标签

# 一键保存 + 跑仿真
b.save_and_run("circuit.asc")
```

## 核心特性

- **AscBuilder** — `comp()` 记住元件位置 → `connect()`/`pin()` 自动查引脚坐标并布线，零手算
- **碰撞检测** — 导线穿过其他元件引脚时自动告警，防止隐性短路
- **全器件支持** — 电阻/电容/电感/二极管/BJT/MOSFET/JFET/运放（opamp/opamp2/UniversalOpAmp2）
- **运放自动适配** — UniversalOpAmp 系列自动写 SpiceModel（level2）而非 Value，避免 subcircuit 报错
- **按需参考文档** — 高频电路（AM 调制）、振荡器设计经验放在 `references/` 按需加载，不浪费上下文
- **编码安全** — UTF-16LE log 解码、无中文 .asc、正斜杠路径，避免 Windows 编码地狱

## 文件结构

```
├── SKILL.md                         # 技能定义：黄金法则、引脚偏移量表、布线策略、API 文档
├── scripts/
│   ├── gen_asc_template.py          # AscBuilder 核心类（~300 行，零依赖）
│   └── check_wiring.py              # .asc 布线检查脚本（浮空 FLAG、未连接引脚、飞线检测）
├── references/
│   ├── hf-circuit-design.md         # 高频电路（调幅/谐振/丙类放大）设计参数与避坑
│   └── oscillator-design.md         # LC 振荡器起振方法、频率测量、仿真参数
└── templates/
    └── am-base-modulator.asc        # 已验证模板：大信号基极调幅电路（Class C, f₀=1MHz）
```

## 环境要求

- **LTspice** (Windows) — [下载](https://www.analog.com/en/resources/design-tools-and-calculators/ltspice-simulator.html)
- **Python 3.11+** + `spicelib`（读 .raw 仿真结果）
- **Python 3.12**（可选，用于 matplotlib 画图）

## 安装

### 作为 Hermes Agent 技能安装

```bash
# 复制到 Hermes skills 目录
git clone https://github.com/Wilsonzeng1228/ltspice-schematic-generation.git
cp -r ltspice-schematic-generation ~/.hermes/skills/embedded-dev/

# 或用 Hermes CLI 安装
hermes skills install https://github.com/Wilsonzeng1228/ltspice-schematic-generation
```

### 独立使用 AscBuilder

```bash
git clone https://github.com/Wilsonzeng1228/ltspice-schematic-generation.git
cd ltspice-schematic-generation
# 直接 import scripts/gen_asc_template.py 即可
```

## 已验证的电路类型

| 电路 | 类型 | 测试结果 |
|------|------|---------|
| RC 一阶低通滤波器 | 无源/频域 | 截止频率 1000Hz（误差 0%），-20dB/dec ✅ |
| 共射极放大器 | 模电/三极管 | 增益 155x，工作点 Ic=1.98mA ✅ |
| 差分放大器 + 电流镜像 | 模电/多管 | CMRR=66dB，对称误差 0% ✅ |
| Colpitts 振荡器 | 高频/LC振荡 | 振荡频率 1.0003MHz，THD=2.1% ✅ |
| Sallen-Key 二阶低通 | 有源滤波 | 截止 1000Hz，-40dB/dec 巴特沃斯 ✅ |
| 文氏电桥振荡器 | RC振荡 | 振荡频率 ~1.5kHz，起振过程清晰 ✅ |
| 大信号基极调幅 | 通信/丙类 | 调幅深度 51.6%，RFC 注入 ✅ |

## 技术细节

### AscBuilder API

| 方法 | 作用 |
|------|------|
| `comp(ref, sym, val, x, y)` | 放置元件并记住位置 |
| `pin(ref, pin_name)` | 查引脚绝对坐标 |
| `connect(from, to, prefer)` | 两引脚自动布线（`auto`/`v_first`） |
| `junction(pins, bus_y)` | 多引脚汇合到公共总线 |
| `gnd(ref, pin)` / `net(ref, pin, name)` | 引脚贴 GND / 网络标签 |
| `clone()` | 深拷贝（同电路跑不同分析） |
| `save_and_run(path, timeout)` | 保存 + LTspice batch 仿真 |
| `_add_wire(x1,y1,x2,y2)` | 内部方法：带碰撞检测的布线 |

### 支持的 LTspice 符号及引脚偏移量

| 符号 | 引脚 |
|------|------|
| `voltage` | `+`:(0,16) `-`:(0,96) |
| `res` | `A`:(16,16) `B`:(16,96) |
| `cap` | `A`:(16,0) `B`:(16,64) |
| `ind` | `A`:(16,16) `B`:(16,96) |
| `diode` | `A`:(16,0) `K`:(16,64) |
| `npn`/`pnp` | `C`:(64,0) `B`:(0,48) `E`:(64,96) |
| `nmos`/`pmos` | `D`:(64,0) `G`:(0,48) `S`:(64,96) |
| `opamp` | `invin`:(-32,48) `noninvin`:(-32,80) `out`:(32,64) |
| `opamp2` | `IN+`/`IN-`/`V+`/`V-`/`OUT` (5 端) |
| `UniversalOpAmp2` | `IN+`/`IN-`/`V+`/`V-`/`OUT` (5 端，自带模型) |

## License

MIT
