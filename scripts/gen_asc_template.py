"""
LTspice .asc 原理图程序化生成器（v3）

变更日志:
  v3: 补充运放引脚(opamp/opamp2/UniversalOpAmp2)；
      connect() 支持 prefer="h_first"|"v_first"|"auto"；
      新增 junction() 多线汇合、clone() 深拷贝；
      save_and_run 判断改为 >0 bytes + 超时保护；
      spicelib API 适配 (get_trace_names)。
  v2: comp() 记忆位置 → connect()/pin() 自动查坐标
  v1: 基础 AscBuilder

用法:
    b = AscBuilder()
    b.comp("R1", "res", "1k", 240, 96)
    b.comp("Q1", "npn", "2N2222", 640, 336)
    b.connect("R1.B", "Q1.B")              # 自动算坐标+L形布线
    b.connect("R2.A", "Q1.B", prefer="v_first")  # 指定先垂直
    b.junction(["Q1.E", "Q2.E", "Q4.C"])   # 多线汇合到公共节点
    b.gnd("Q1", "E")                       # 引脚上贴 GND
    b.net("Q1", "C", "out")                # 引脚上贴网络标签
    b.text_directive(64, 600, ".tran 0 3m 0 20n")
    b.save_and_run("circuit.asc")

核心优势: comp() 记住元件位置 → connect()/pin() 按 "Ref.Pin" 自动查坐标，零手算。
"""
import os
import copy

# ===== 符号引脚偏移量（R0 旋转，来自 symbol_info / .asy 文件实测）=====
# 数据源: LTspice lib.zip 内 lib/sym/*/ 下的 .asy 符号文件
PIN_OFFSETS = {
    # --- 无源器件 (2 端) ---
    "voltage": {"+": (0, 16),  "-": (0, 96)},
    "res":     {"A": (16, 16), "B": (16, 96)},
    "cap":     {"A": (16, 0),  "B": (16, 64)},
    "ind":     {"A": (16, 16), "B": (16, 96)},
    "diode":   {"A": (16, 0),  "K": (16, 64)},
    # --- 晶体管 (3 端) ---
    "npn":     {"C": (64, 0),  "B": (0, 48),  "E": (64, 96)},
    "pnp":     {"C": (64, 0),  "B": (0, 48),  "E": (64, 96)},
    "njf":     {"D": (64, 0),  "G": (0, 48),  "S": (64, 96)},
    "pjf":     {"D": (64, 0),  "G": (0, 48),  "S": (64, 96)},
    "nmos":    {"D": (64, 0),  "G": (0, 48),  "S": (64, 96)},
    "pmos":    {"D": (64, 0),  "G": (0, 48),  "S": (64, 96)},
    # --- 运放 (从 opamp.asy / opamp2.asy / UniversalOpAmp2.asy 提取) ---
    # opamp: 3 端理想运放（需 .lib opamp.sub），引脚名是 invin/noninvin/out
    "opamp":   {"invin": (-32, 48), "noninvin": (-32, 80), "out": (32, 64)},
    # opamp2: 5 端运放符号（需手动指定模型），引脚名 In+/In-/V+/V-/OUT
    "opamp2":  {"IN+": (-32, 80), "IN-": (-32, 48), "V+": (0, 32), "V-": (0, 96), "OUT": (32, 64)},
    # UniversalOpAmp2: 5 端通用运放（自带 level2 模型，无需 .lib），引脚名 In+/In-/V+/V-/OUT
    # 注意: UniversalOpAmp2 的坐标与 opamp2 不同（原点在符号中心）
    "UniversalOpAmp2": {"IN+": (-32, 16), "IN-": (-32, -16), "V+": (0, -32), "V-": (0, 32), "OUT": (32, 0)},
}

# 运放引脚别名映射（允许用 + / - / OUT 等通用名）
PIN_ALIASES = {
    "opamp": {"-": "invin", "+": "noninvin", "out": "out",
              "in-": "invin", "in+": "noninvin", "OUT": "out",
              "IN-": "invin", "IN+": "noninvin"},
    "opamp2": {"-": "IN-", "+": "IN+", "out": "OUT", "OUT": "OUT",
               "in-": "IN-", "in+": "IN+"},
    "UniversalOpAmp2": {"-": "IN-", "+": "IN+", "out": "OUT", "OUT": "OUT",
                        "in-": "IN-", "in+": "IN+"},
}


def _resolve_pin(sym, pin_name):
    """解析引脚名，支持别名（运放的 +/- / in+/in- 等）"""
    if sym in PIN_OFFSETS and pin_name in PIN_OFFSETS[sym]:
        return pin_name
    if sym in PIN_ALIASES and pin_name in PIN_ALIASES[sym]:
        return PIN_ALIASES[sym][pin_name]
    # 大小写不敏感回退
    for k in PIN_OFFSETS.get(sym, {}):
        if k.lower() == pin_name.lower():
            return k
    return pin_name  # 返回原名，让后续 KeyError 暴露问题


# UniversalOpAmp 系列：.subckt 实名不是符号名，用 SpiceModel 而非 Value
# 如果在这里写 Value=<符号名>，网表会生成两个模型名 → "sub-circuit name not defined"
# 数据源：各 UniversalOpAmp*.lib 第一行 .subckt 定义
SPICE_MODEL_SYMBOLS = {
    "UniversalOpAmp":  "level1",
    "UniversalOpAmp1": "level1",
    "UniversalOpAmp2": "level2",
    "UniversalOpAmp3": "level3",
    "UniversalOpAmp3a": "level3a",
    "UniversalOpAmp3b": "level3b",
    "UniversalOpAmp4": "level4",
    "UniversalOpAmp5": "level5",
}


class AscBuilder:
    """LTspice .asc 原理图程序化生成器"""

    def __init__(self, width=960, height=720):
        self.wires = []
        self.flags = []
        self.symbols = []
        self.texts = []
        self.width = width
        self.height = height
        self._parts = {}    # ref -> (sym, x, y, rot)

    # ---- 放置元件 ----
    def comp(self, ref, sym, val, x, y, rot="R0"):
        """放置元件，记住位置供后续 connect/pin 查询。
        对 UniversalOpAmp 系列，自动写 SpiceModel 而非 Value
        （这些符号的 .subckt 实名如 level2 不是符号名，写 Value 会导致网表双模型名报错）。
        """
        self._parts[ref] = (sym, x, y, rot)
        self.symbols.append("SYMBOL %s %d %d %s" % (sym, x, y, rot))
        self.symbols.append("SYMATTR InstName %s" % ref)
        if sym in SPICE_MODEL_SYMBOLS:
            self.symbols.append("SYMATTR SpiceModel %s" % SPICE_MODEL_SYMBOLS[sym])
        else:
            self.symbols.append("SYMATTR Value %s" % val)

    def set_attr(self, ref, attr, value):
        """给已放置的元件追加 SYMATTR（如 SpiceLine, Value2, ModelFile）"""
        self.symbols.append("SYMATTR %s %s" % (attr, value))

    # ---- 查引脚绝对坐标 ----
    def pin(self, ref, pin_name=None):
        """查引脚绝对坐标。两种调用方式:
        b.pin("Q1", "B")  或  b.pin("Q1.B")
        返回 (x, y) 元组。
        """
        if pin_name is None:
            ref, pin_name = ref.split(".")
        sym, x, y, rot = self._parts[ref]
        pin_name = _resolve_pin(sym, pin_name)
        ox, oy = PIN_OFFSETS[sym][pin_name]
        # R0 不需要变换；其他旋转暂不支持（skill 建议用 R0 + 手动布局）
        return (x + ox, y + oy)

    # ---- 碰撞检测 ----
    def _all_pins(self):
        """返回所有已放置元件的引脚坐标列表: [(x, y, 'Ref.Pin'), ...]"""
        pins = []
        for ref, (sym, x, y, rot) in self._parts.items():
            if sym in PIN_OFFSETS:
                for pin_name, (ox, oy) in PIN_OFFSETS[sym].items():
                    pins.append((x + ox, y + oy, "%s.%s" % (ref, pin_name)))
        return pins

    def _add_wire(self, x1, y1, x2, y2):
        """添加导线段，自动检测是否穿过其他元件引脚（导致隐性短路）。
        在 LTspice 中，导线经过一个引脚坐标就会自动电气连接——如果该引脚
        属于另一个元件，就会造成意外短路。打印警告但不阻止（有时是有意的）。
        """
        for px, py, label in self._all_pins():
            hit = False
            if x1 == x2:  # 垂直线
                hit = (px == x1 and min(y1, y2) < py < max(y1, y2))
            elif y1 == y2:  # 水平线
                hit = (py == y1 and min(x1, x2) < px < max(x1, x2))
            if hit:
                print("WARNING: wire (%d,%d)-(%d,%d) passes through %s at (%d,%d)!"
                      % (x1, y1, x2, y2, label, px, py))
        self.wires.append("WIRE %d %d %d %d" % (x1, y1, x2, y2))

    # ---- 布线 ----
    def wire(self, p1, p2, prefer="auto"):
        """两点之间布线（自动 L 形弯折）。
        prefer: "auto"(默认先水平) | "h_first" | "v_first"
        """
        x1, y1 = p1
        x2, y2 = p2
        if x1 == x2 or y1 == y2:
            self._add_wire(x1, y1, x2, y2)
        elif prefer == "v_first":
            self._add_wire(x1, y1, x1, y2)
            self._add_wire(x1, y2, x2, y2)
        else:
            self._add_wire(x1, y1, x2, y1)
            self._add_wire(x2, y1, x2, y2)

    def wire_h(self, x1, x2, y):
        """水平线"""
        self._add_wire(x1, y, x2, y)

    def wire_v(self, x, y1, y2):
        """垂直线"""
        self._add_wire(x, y1, x, y2)

    def connect(self, from_pin, to_pin, prefer="auto"):
        """直接按元件编号连接两个引脚，自动算坐标+布线。
        b.connect("R1.B", "Q1.B")
        b.connect("R2.A", "Q1.B", prefer="v_first")
        """
        p1 = self.pin(from_pin)
        p2 = self.pin(to_pin)
        self.wire(p1, p2, prefer=prefer)

    def connect_to_point(self, from_pin, point, prefer="auto"):
        """引脚连接到指定坐标点"""
        p1 = self.pin(from_pin)
        self.wire(p1, point, prefer=prefer)

    def junction(self, pins, bus_y=None):
        """多个引脚汇合到一条公共总线线。
        pins: ["Q1.E", "Q2.E", "Q4.C"] — 第一个引脚决定总线 x 位置
        bus_y: 总线 y 坐标（可选，默认取所有引脚 y 的最小值-48）
        生成: 每个引脚垂直下到 bus_y → 水平总线连接

        b.junction(["Q1.E", "Q2.E", "Q4.C"])
        """
        pts = [self.pin(p) for p in pins]
        if bus_y is None:
            bus_y = min(py for _, py in pts) - 48
        bus_y = (bus_y // 16) * 16  # 对齐到网格
        bus_xs = sorted(set(px for px, _ in pts))
        # 每个引脚垂直下到 bus_y
        for px, py in pts:
            if py != bus_y:
                self.wire_v(px, py, bus_y)
        # 水平总线
        if len(bus_xs) > 1:
            self.wire_h(bus_xs[0], bus_xs[-1], bus_y)
        return (bus_xs[0], bus_y)  # 返回总线左端坐标

    # ---- 网络标签 ----
    def flag(self, x, y, net):
        """在指定坐标贴网络标签"""
        self.flags.append("FLAG %d %d %s" % (x, y, net))

    def gnd(self, ref, pin_name=None):
        """在引脚上贴 GND 标签（net="0"）"""
        px, py = self.pin(ref, pin_name)
        self.flag(px, py, "0")

    def net(self, ref, pin_name, net_name):
        """在引脚上贴自定义网络标签"""
        px, py = self.pin(ref, pin_name)
        self.flag(px, py, net_name)

    # ---- SPICE 指令 ----
    def text_directive(self, x, y, content):
        """添加 SPICE 指令（如 .tran / .ac / .dc / .lib）"""
        self.texts.append("TEXT %d %d Left 2 !%s" % (x, y, content))

    def text_comment(self, x, y, content):
        """添加注释文本（英文！中文会导致 .net 乱码）"""
        self.texts.append("TEXT %d %d Left 2 ;%s" % (x, y, content))

    # ---- clone ----
    def clone(self):
        """返回 AscBuilder 的深拷贝，用于在同一核心电路上跑不同分析。
        b2 = b.clone()
        b2.text_directive(64, 600, ".ac dec 100 10 100Meg")
        b2.save_and_run("circuit_ac.asc")
        """
        return copy.deepcopy(self)

    # ---- 输出 ----
    def save(self, path):
        lines = ["VERSION 4", "SHEET 1 %d %d" % (self.width, self.height)]
        lines.extend(self.wires)
        lines.extend(self.flags)
        lines.extend(self.symbols)
        lines.extend(self.texts)
        with open(path, "w") as f:
            f.write("\n".join(lines) + "\n")
        print("Saved %s: %d comps, %d wires, %d flags" % (
            path, len(self._parts), len(self.wires), len(self.flags)))

    def save_and_run(self, asc_path, ltspice_exe=None, timeout=300):
        """保存 + 用 LTspice batch 跑仿真，返回 .raw 路径。
        timeout=300s（复杂 .tran 可能需要几分钟）。
        成功判断: .raw 文件存在且 > 0 bytes（.op 分析的 .raw 天然很小）。
        """
        self.save(asc_path)
        if ltspice_exe is None:
            ltspice_exe = r"C:\Users\Wilsonzeng\AppData\Local\Programs\ADI\LTspice\LTspice.exe"
        import subprocess
        try:
            subprocess.run(
                [ltspice_exe, "-b", asc_path],
                capture_output=True, timeout=timeout
            )
        except subprocess.TimeoutExpired:
            print("WARNING: LTspice batch timed out after %ds" % timeout)
        raw_path = os.path.splitext(asc_path)[0] + ".raw"
        if os.path.exists(raw_path) and os.path.getsize(raw_path) > 0:
            size_kb = os.path.getsize(raw_path) // 1024
            print("Simulation OK: %s (%d KB)" % (raw_path, size_kb))
        else:
            print("WARNING: Simulation may have failed (raw=0 or missing). "
                  "Check .log (UTF-16LE encoded, use Python to decode).")
        return raw_path


# ===== 辅助函数: 读仿真结果 =====

def read_raw(raw_path):
    """读取 .raw 仿真结果，返回 (raw_obj, trace_names)。
    适配新版 spicelib API (get_trace_names 而非 _traces)。
    """
    from spicelib import RawRead
    raw = RawRead(raw_path)
    names = raw.get_trace_names()
    return raw, names


def get_wave(raw, trace_name):
    """从 raw 对象获取波形数据。
    AC 分析的 frequency trace 是 complex dtype（虚部=0），自动 np.real()。
    AC 分析的 V()/I() 是复数，返回原始 complex array（调用方用 np.abs/np.angle）。
    """
    import numpy as np
    wave = raw.get_trace(trace_name).get_wave()
    if trace_name == "frequency":
        return np.real(wave)
    return wave
