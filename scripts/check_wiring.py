"""
.asc 布线质量检查器 — 在交付前运行，防止 "电气对但视觉断裂" 问题。

用法：
    python check_wiring.py circuit.asc

检查项：
1. FLOATING FLAG — FLAG 坐标不在任何引脚或导线上
2. UNCONNECTED PIN — 引脚既无 FLAG 也无 WIRE 碰触
3. FLAG-OVERUSE — FLAG 数量 > WIRE 数量 × 1.5（说明过度依赖飞线代替布线）

退出码：0=通过，1=有问题
"""
import sys, os

PIN_OFFSETS = {
    "voltage": {"+": (0, 16), "-": (0, 96)},
    "res":     {"A": (16, 16), "B": (16, 96)},
    "cap":     {"A": (16, 0),  "B": (16, 64)},
    "ind":     {"A": (16, 16), "B": (16, 96)},
    "npn":     {"C": (64, 0),  "B": (0, 48),  "E": (64, 96)},
    "pnp":     {"C": (64, 0),  "B": (0, 48),  "E": (64, 96)},
    "diode":   {"A": (16, 16), "K": (16, 96)},
    "opamp":   {"IN+": (0, 0),  "IN-": (0, 64), "OUT": (96, 32)},
    "UniversalOpAmp2": {"IN+": (0, 0), "IN-": (0, 64), "OUT": (96, 32),
                        "V+": (48, 0), "V-": (48, 64)},
}

def check_asc(path):
    with open(path, "r") as f:
        lines = f.read().split("\n")

    components = {}
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("SYMBOL "):
            parts = line.split()
            sym, x, y = parts[1], int(parts[2]), int(parts[3])
            ref = "?"
            if i + 1 < len(lines) and "InstName" in lines[i + 1]:
                ref = lines[i + 1].split("InstName ")[1].strip()
            components[ref] = (sym, x, y)
            i += 3
            continue
        i += 1

    pins = {}
    unknown_syms = []
    for ref, (sym, x, y) in components.items():
        if sym in PIN_OFFSETS:
            for pn, (ox, oy) in PIN_OFFSETS[sym].items():
                pins[(x + ox, y + oy)] = ref + "." + pn
        else:
            unknown_syms.append((ref, sym))

    wires = []
    flags = []
    for line in lines:
        line = line.strip()
        if line.startswith("WIRE "):
            p = line.split()
            wires.append((int(p[1]), int(p[2]), int(p[3]), int(p[4])))
        elif line.startswith("FLAG "):
            p = line.split()
            fx, fy = int(p[1]), int(p[2])
            net = p[3] if len(p) > 3 else "?"
            flags.append((fx, fy, net))

    def on_wire(fx, fy):
        for x1, y1, x2, y2 in wires:
            if x1 == x2 and fx == x1 and min(y1, y2) <= fy <= max(y1, y2):
                return True
            if y1 == y2 and fy == y1 and min(x1, x2) <= fx <= max(x1, x2):
                return True
        return False

    issues = []

    # 1. Unknown symbols
    for ref, sym in unknown_syms:
        issues.append("UNKNOWN_SYMBOL: %s uses '%s' not in PIN_OFFSETS — "
                      "pins cannot be verified" % (ref, sym))

    # 2. Floating flags
    for fx, fy, net in flags:
        if (fx, fy) not in pins and not on_wire(fx, fy):
            issues.append("FLOATING_FLAG: (%d,%d) net=%s not on any pin/wire" % (fx, fy, net))

    # 3. Unconnected pins
    for (px, py), rp in pins.items():
        has_flag = any(fx == px and fy == py for fx, fy, _ in flags)
        has_wire = any((x1 == px and y1 == py) or (x2 == px and y2 == py)
                       for x1, y1, x2, y2 in wires)
        if not has_flag and not has_wire:
            issues.append("UNCONNECTED_PIN: %s at (%d,%d)" % (rp, px, py))

    # 4. FLAG overuse (飞线代替布线)
    if len(flags) > len(wires) * 1.5 and len(wires) > 0:
        issues.append("FLAG_OVERUSE: %d flags vs %d wires — likely using labels "
                      "instead of drawing wires (visually broken in GUI)" %
                      (len(flags), len(wires)))

    print("=== %s ===" % os.path.basename(path))
    print("Components: %d, Wires: %d, Flags: %d" %
          (len(components), len(wires), len(flags)))
    if issues:
        print("FAIL — %d issues:" % len(issues))
        for iss in issues:
            print("  - " + iss)
        return 1
    else:
        print("PASS")
        return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python check_wiring.py circuit.asc [circuit2.asc ...]")
        sys.exit(2)
    exit_code = 0
    for path in sys.argv[1:]:
        if check_asc(path) != 0:
            exit_code = 1
    sys.exit(exit_code)
