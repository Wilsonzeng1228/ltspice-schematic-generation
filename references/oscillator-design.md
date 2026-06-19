# LC 振荡器设计避坑（Colpitts / Hartley / Clapp）

> SKILL.md 索引：当设计 LC 振荡器、晶体振荡器、需要观察起振过程时加载本文件。
> 内容来自 Task 3 Colpitts 振荡器的 4 轮实战调试经验。

## 起振问题：这是振荡器仿真最难的部分

振荡器在 SPICE 中**不会自动起振**——理想对称电路没有噪声种子。必须人为注入扰动。

### 三种起振方法对比

| 方法 | 写法 | 效果 | 推荐度 |
|------|------|------|--------|
| **`.ic` 初始电流种子** | `.ic I(L1)=1u` | 给谐振电感注入微小初始电流，最可靠 | ✅ **首选** |
| `.tran ... startup` | `.tran 0 200u 0 5n startup` | 电源从 0 斜坡上升，激发杂散模 | ⚠️ 不可靠 |
| 初始电压 `.ic V(out)=0.1` | `.ic V(out)=0.1` | 给电容注入初始电压 | ✅ 可用 |

**Task 3 实测**：`.ic I(L1)=1u` 在 200us 内稳定起振；`startup` 在 190us 才勉强可见振荡且增长极慢。

### 为什么 startup 不可靠？

`startup` 让电源从 0 缓慢上升，激发的是**杂散模**（寄生的快速衰减分量），而非目标振荡模。
真正的振荡模增长依赖环路增益 > 1，但增长速度取决于环路增益余量。
如果发射极低输入阻抗（1/gm ~ 2.8 Ohm @ Ie=9mA）严重加载反馈分压点，环路增益被压到临界值附近，增长极慢。

## 共基 Colpitts 振荡器设计要点

### 拓扑

```
Vcc --+-- L1(谐振电感) --+-- out(集电极)
      |                   |
      R1,R2(基极分压)    C1 +
      |                   |   | Ceq = C1//C2
      Cb(基极旁路)        C2 +
      |                   |
      Q1.base             Q1.emit <- RFC2 -> Re -> GND
```

### 关键元件作用

| 元件 | 作用 | 典型值(f0=1MHz) |
|------|------|-----------------|
| L1 | 谐振电感(兼集电极直流馈电) | 10uH |
| C1, C2 | 电容分压反馈 | Ceq=2.5nF -> C1=C2=5nF |
| Rp | 回路并联损耗(定义Q值,限摆幅) | 3k |
| RFC2 | 发射极射频扼流圈(隔离Re对回路加载) | 1mH |
| Re | 发射极直流偏置电阻 | 150 (Ie~9mA) |
| R1/R2 | 基极分压偏置 | 22k/4.7k (Vb~2.0V) |
| Cb | 基极交流旁路(共基组态) | 100nF |

### 谐振频率计算

```
f0 = 1 / (2*pi*sqrt(L * Ceq))
Ceq = C1*C2/(C1+C2)  (串联等效)
```

验证: L=10uH, C1=C2=5nF -> Ceq=2.5nF -> f0 = 1/(2*pi*sqrt(10u*2.5n)) = 1.006 MHz

> 放置 LC 元件后必须验证 f0 是否符合设计目标。

### 起振失败的三个常见原因

**1. 发射极电阻直接并联在反馈电容上(Q值崩溃)**
- 错误: Re 直接并在 C2 两端 -> Q值极低 -> 环路增益<1 -> 振荡衰减死亡
- 正确: 用 RFC 隔离: Re 只提供直流偏置, RFC 对射频高阻不加载回路

**2. 无并联损耗电阻(理想无损 -> 摆幅发散)**
- 无 Rp 时集电极摆幅可达 +-38V(远超12V电源), 不真实
- 加 Rp=3k 定义有限 Q 值, 摆幅限制在合理范围

**3. 环路增益不足(发射极低输入阻抗加载)**
- 共基组态发射极输入阻抗 = 1/gm ~ 2.8 Ohm (@ Ie=9mA)
- 直接加载 C2 分压点, 压低环路增益
- 解决: RFC 隔离 + 适当增大 Ie(提高gm, 降低输入阻抗)

## 振荡频率测量

### 方法 1: FFT(推荐)

```python
import numpy as np
from numpy import interp

mask = t >= (t[-1] - 10e-6)
ts, vs = t[mask], vout[mask]
dt = np.mean(np.diff(ts))
te = np.arange(ts[0], ts[-1], dt)
ve = interp(te, ts, vs)
ve -= ve.mean()
N = len(ve)
Vf = np.fft.rfft(ve * np.hanning(N))
freqs = np.fft.rfftfreq(N, dt)
peak_freq = freqs[np.argmax(np.abs(Vf[1:])) + 1]
```

### 方法 2: 过零周期测量

```python
threshold = vo_ss.mean()
crossings = np.where(np.diff(np.sign(vo_ss - threshold)) > 0)[0]
periods = np.diff(t_ss[crossings])
avg_freq = 1.0 / np.mean(periods)
```

### THD 测量

```python
thd2 = 0
for h in (2, 3, 4, 5):
    ih = np.argmin(np.abs(freqs - peak_freq * h))
    thd2 += (np.abs(Vf[ih]) / np.abs(Vf[peak_idx]))**2
thd = np.sqrt(thd2) * 100
```

Task3 实测: I(L1) THD=2.1%; V(out) THD=5.0%.

## 仿真参数建议

| 参数 | 建议值 | 原因 |
|------|--------|------|
| 总仿真时间 | >= 200us | 振荡建立需要时间 |
| 最大步长 | <= 5ns | 1MHz 每周期至少200采样点 |
| 稳态分析窗口 | 最后10~20us | 跳过起振暂态 |
| .ic 种子 | I(L1)=1u 或 V(out)=0.1 | 比 startup 可靠 |
