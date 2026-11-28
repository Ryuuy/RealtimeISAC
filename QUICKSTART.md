# RealtimeISAC 新手上手（QUICKSTART）

目标：用 USRP B210 被动旁听 NTG-2501 的发射，实时算多普勒，判断 LOS 附近有没有人在动，并把结果推给 DASH 网页。

> 本文由现有的 `README.md`、`SETUP_20261025.md`、`每次做实验前都要确认的事.md`、`memo/run_commands.md` 整理而来。
> 命令均来自现有脚本；**没有在写这份文档时重新跑过真机**。不确定的地方标了"未确认"。

---

## 0. 先记住两条铁律

1. **`import uhd` 的脚本只能用 `/usr/bin/python3`**。直接敲 `python3` 会指到 miniconda，里面没有 uhd，运行会报错或崩溃。
2. **`isac_bridge.py` 反过来，用 miniconda 的 `python3`**，因为 fastapi/uvicorn 装在那边。

所以一次实验要开**两个终端**，各用各的解释器，中间用 UDP（端口 9099）连起来。

---

## 1. 硬件和网络（开始前确认）

| 设备 | 地址 | 作用 |
|---|---|---|
| Ubuntu 实验室电脑 | 有线 `192.168.1.50` | 跑 B210 实时处理、bridge、浏览器 |
| NTG-2501 **Master** | `192.168.1.101` | 持续发射。B210 的参考通道 ch0 听的就是它 |
| NTG-2501 Slave | `192.168.1.201` | 被遮挡时会停发 |
| Windows server | `192.168.1.5:8080` | 提供 DASH 页面和视频（`node server7.js`） |
| USRP B210 | serial `32392D3` | 只接收，不发射 |

- Master 和 Slave 在 2026-10-25 对调过，**Master 现在是 `.101`**。更早的数据里 `.201` 才是 Master，别混着比。
- 天线位置、距离、线缆连法没有文字记录（见 `SETUP_20261025.md` 第 7 节的补全清单）。

---

## 2. 每天第一次实验前：体检（约 1 分钟）

换了天线、线缆、增益或设备位置之后也要重做。体检和实时处理**都要占 B210，不能同时跑**。

```bash
cd ~/sdr_workspace/RealtimeISAC
./run_preflight.sh              # 增益 0 dB（和 run_rt.sh 一致），抓 10 s，查 NTG，出图
./run_preflight.sh --no-ntg     # 没接 NTG 网线时
./run_preflight.sh --gain 10    # 想试别的增益时
```

- 抓的这 10 s 里，**前 2 s 请保持静止**，这段用来取噪声基准。
- 输出在 `preflight_runs/<时间戳>/`：`preflight.png` 和 `report.json`。

看三件事：

| 检查 | 正常 | 不正常怎么办 |
|---|---|---|
| ch0 离满量程的余量 | ≥ 12 dB 为好；6–12 dB 注意；< 6 dB 或削顶则先别做实验 | 增益由实验负责人定，规则是"削顶才降 10 dB"，**不要自己改** |
| NTG 发射功率 | 两个方向约 5 ±1 dBm | 如实记录，别猜原因 |
| TDD 对齐 | 锁定 100%，占空约 70–71.5%，ch0 ON 突发数为 1 | 占空只有 29% 或 39%，或突发数为 2，说明锁错了突发，先别做实验 |

详细判断表见 `每次做实验前都要确认的事.md`。

---

## 3. 正式跑实验

### 终端 A：bridge

```bash
cd ~/sdr_workspace/RealtimeISAC
./run_bridge.sh
```

它做的事：
- 接收 rt_main 发来的判决（UDP 9099），起 websocket 服务给网页用。
- 启动 NTG logger（Master `192.168.1.101`），记录链路状态。
- 回车打点：每按一次回车记一个事件时间戳，用来标注"我现在开始走"这类动作。

### 终端 B：实时多普勒

```bash
cd ~/sdr_workspace/RealtimeISAC
./run_rt.sh            # 默认跑 3600 秒
./run_rt.sh 600        # 跑 600 秒
```

等价于：`cd realtime && /usr/bin/python3 rt_main.py --duration <秒> --gain 0 --isac --save-h`

- 增益 0 dB（2026-11-28 起；之前是 20 dB。NTG 发射调到 5 dBm 后 20 dB 下 ch0 削顶）。

- `--isac`：把判决推给终端 A 的 bridge。
- `--save-h`：保存每帧的复数 dec、ch0/ch1 幅度和时间戳，约 58 MB/小时，存到 `h_logs/`。
- `Ctrl+C` 随时停。停止后 bridge 约 6 秒会自动回到 normal 状态。

两个终端谁先起都行，UDP 是发完就走。习惯上先 A 后 B。

### 网页端

网页连 `ws://<本机IP>:8765/isac`。不用网页也可以直接查状态：

```bash
curl http://127.0.0.1:8765/isac/state
```

DASH 页面在 Windows server 上，用 `?mpd=tos` 可切换到 Tears of Steel 的 22 档码率视频：
`http://192.168.1.5:8080/dashtest_2sDASH_1080p-public-access.html?mpd=tos`

---

## 4. 怎么看运行输出

`rt_main` 每隔一段时间打印状态，重点看：

| 输出 | 含义 |
|---|---|
| `TDD锁定 对比度=1.00 占空=71.5% ...` | 门控正常 |
| `对比度<0.30` | 同步放弃，TX 或前端没开 |
| `无 overflow`、`主动丢步=0` | 采集和计算跟得上 |
| `ch0=… dBFS ch1=… dBFS` | 两路接收电平。ch0 是强的参考，ch1 弱很多属正常 |

判决现在用 **DC 脊宽**（2026-11-28 起：高出中位数 4 dB、±150 Hz 内、≥ 50 Hz 命中，证据累积、退出保持 15 步；旧值 6 dB/±100/90 Hz/4 步，可用 `--ridge-thresh-db 6 --ridge-thresh-hz 90 --ridge-search-hz 100 --ridge-acc-hold 4` 退回）。想退回旧判据，在 `rt_main.py` 后加 `--legacy-judge`。具体参数见 `realtime/rt_config.py`。

---

## 5. 动作怎么做才好分析

录的时候分段做动作，出图后一眼能对上：
站着不动 10 s → 朝天线走 10 s → 走开 10 s → 离开。

- 回车打点，配合时间戳对照。
- 符号和靠近/远离的对应关系**还没有标定**，别把正负频率直接当方向。
- 完全静止的人探测不到，多普勒只看运动。

---

## 6. 不连硬件的自检

```bash
cd ~/sdr_workspace/RealtimeISAC/realtime
/usr/bin/python3 rt_main.py --dry-run --duration 8
```

用合成数据，不碰 B210。用来确认代码改动没弄坏频率轴和判决。

---

## 7. 常见问题

| 现象 | 原因和处理 |
|---|---|
| `ImportError … GLIBCXX` 或找不到 `uhd` | 用了 conda 的 `python3`。改用 `/usr/bin/python3` |
| `rt_main.py: No such file` | 没有 `cd realtime`。模块是平铺 import，必须在 `realtime/` 里跑（`run_rt.sh` 已经帮你 cd） |
| 打不开 B210 | 体检或别的进程还占着它。先停掉另一个 |
| 多普勒谱左右对称、像噪声 | 积分窗落在 ch0 的 OFF 段。先看 preflight 的占空和突发数 |
| ch0 一直满量程 | 增益太高。向实验负责人报告，不要自己改 |
| NTG 状态页没反应但 ping 通 | 管理口被轮询压住（10-25 出现过约 14 分钟）。数据面通常不受影响 |
| `--debug` 内存涨到好几 GB | `--debug` 按 `--duration` 预分配内存，86400 s 约 9 GB。长时间运行用 `--save-h`，别用 `--debug` |
| 采原始 IQ 时被 kill | 30 s 会爆内存（可用约 4 GB）。用 `experiments/20261025_b210_doppler_checks/scripts/cap_iq_30s.py` |

---

## 8. 文件在哪

| 要找的东西 | 位置 |
|---|---|
| 入口 | `realtime/rt_main.py` |
| 采集 / TDD 同步 / 多普勒 / 判决 | `realtime/rt_source.py`、`rt_sync.py`、`rt_dsp.py`、`rt_detect.py` |
| 参数 | `realtime/rt_config.py` |
| bridge | `isac_bridge.py` |
| 每帧数据（`--save-h`） | `h_logs/`，读取用 `debug/load_h.py` |
| 体检结果 | `preflight_runs/<时间戳>/` |
| 命令备忘（更详细，面向熟手） | `memo/run_commands.md` |

注意：原始 IQ（`debug/iq_*.npz`）每份 1.6–2.4 GB，不入 git，用完记得问要不要删。
