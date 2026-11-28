#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实时多普勒入口。不写任何文件，不存任何历史。

必须用 /usr/bin/python3 跑（默认的 python3 是 miniconda，没有 uhd）：

    cd RealtimeISAC/realtime
    /usr/bin/python3 rt_main.py --duration 30
    /usr/bin/python3 rt_main.py --duration 30 --waterfall
    /usr/bin/python3 rt_main.py --dry-run          # 不碰硬件，用合成数据自检
"""

import argparse
import os
import resource
import sys
import time

import numpy as np

from rt_config import RtConfig
from rt_detect import (PowerMonitor, PresenceDetector, DownlinkPower,
                        SimpleDownlinkShadowJudge)
from rt_display import PeakLine, Waterfall
from rt_dsp import DopplerEngine, to_db
from rt_live import LiveWaterfallProc
from rt_publish import (Publisher, UdpSink, stdout_sink, encode_spec,
                        SPEC_DB_MIN, SPEC_DB_MAX)
from rt_record import DopplerRecorder, HRecorder
from rt_sync import TddSync

DEBUG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "debug")


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


class Stats:
    """耗时/RSS 统计。只保留固定长度的环形样本，不无限增长。"""

    def __init__(self, cap: int = 4096):
        self._t = np.zeros(cap, dtype=np.float64)
        self._n = 0
        self._cap = cap
        self.rss_start = rss_mb()

    def add(self, dt_ms: float) -> None:
        self._t[self._n % self._cap] = dt_ms
        self._n += 1

    def summary(self, budget_ms: float) -> str:
        if self._n == 0:
            return "无样本"
        v = self._t[:min(self._n, self._cap)]
        p50, p99, mx = np.percentile(v, 50), np.percentile(v, 99), v.max()
        return (f"步数={self._n}  p50={p50:.3f}ms  p99={p99:.3f}ms  max={mx:.3f}ms  "
                f"预算={budget_ms:.0f}ms  余量={budget_ms/max(p99,1e-9):.0f}x\n"
                f"RSS: {self.rss_start:.0f} -> {rss_mb():.0f} MB "
                f"(增长 {rss_mb()-self.rss_start:+.1f} MB)")


def run(cfg: RtConfig, duration: float, waterfall: bool, dry_run: bool,
        publish: bool = False, debug_dir: str | None = None,
        debug_max_sec: float = 0.0, live: bool = False,
        live_sec: float = 15.0, live_fps: float = 12.0,
        live_fmax: float | None = None, sink=None,
        heartbeat_sec: float = 2.0, h_dir: str | None = None) -> int:
    print("=== 实时多普勒 + 有无检测 (RealtimeISAC) ===")
    print(cfg.describe())
    if cfg.use_ridge:
        print(f"判据: DC脊宽 (阈 +{cfg.ridge_thresh_db:g}dB 于全谱中位数, "
              f"脊宽>={cfg.ridge_thresh_hz:g}Hz 命中, 纯多普勒不看功率)  [--legacy-judge 退回 Energy+CFAR]")
    print(f"DC保护带 ±{cfg.dc_guard_hz:.0f}Hz  "
          f"{'(旧)' if cfg.use_ridge else ''}能量判据: {'基线(环' + f'{cfg.energy_ring_sec:.0f}s p{cfg.energy_pct:.0f}+棘轮' + f'{cfg.energy_rise_db_s}dB/s) +{cfg.energy_margin_db:.0f}dB' if cfg.use_energy else '屏蔽(debug CFAR用)'}  "
          f"{'OR CFAR' if cfg.use_cfar else 'CFAR关'}(门限+{cfg.cfar_threshold_db:g}dB,"
          f"连续游程>={cfg.cfar_min_run}bin)")
    _dn, _de, _dx = ((cfg.ridge_debounce_n, cfg.ridge_debounce_enter, cfg.ridge_debounce_exit)
                     if cfg.use_ridge else (cfg.debounce_n, cfg.debounce_enter, cfg.debounce_exit))
    if cfg.use_ridge and cfg.ridge_verdict == "accum":
        print(f"判决: 证据累积 W={cfg.ridge_acc_w}步 进入E>={cfg.ridge_acc_enter:g}Hz "
              f"退出E<{cfg.ridge_acc_exit:g}连续{cfg.ridge_acc_hold}步  [--verdict mofn 退回 M-of-N]")
    else:
        print(f"去抖 进入{_de}/退出<{_dx} of {_dn} (窗 {_dn*cfg.step_sec:.2f}s)")
    print(f"数据率: {cfg.sample_rate*4*cfg.num_channels/1e6:.0f} MB/s"
          f"{'  <-- 接近 B210 USB3 上限' if cfg.sample_rate*4*cfg.num_channels > 200e6 else ''}")
    print("-" * 68)

    sync = TddSync(cfg)
    engine = DopplerEngine(cfg)
    power_mon = PowerMonitor(cfg)
    detector = PresenceDetector(cfg, engine.dc_mask, engine.freqs)
    # 20260826 新增：task2/3——下行（Master 方向，sensing channel）功率判遮挡，
    # 见 rt_detect.py 里 DownlinkPower/SimpleDownlinkShadowJudge 的说明
    downlink_power = DownlinkPower(cfg)
    dl_judge = SimpleDownlinkShadowJudge(cfg)
    if sink is None and publish:
        sink = stdout_sink
    pub = Publisher(sink=sink).start()
    if sink is not None:
        print(f"📡 判决外发: {sink!r}  心跳 {heartbeat_sec:.0f}s"
              f"  + dBFS 每步都发 (~{1.0/cfg.step_sec:.0f}Hz，20260826 新增)")
    stats = Stats()
    peak_line = PeakLine(every=5)
    wf = Waterfall(engine.freqs, every=2) if waterfall else None
    if wf:
        print(wf.header)

    lw = LiveWaterfallProc(engine.freqs, cfg, live_sec, live_fps, live_fmax) if live else None
    if lw is not None and lw.enabled:
        print(f"📈 实时瀑布图已开：{live_sec:.0f}s 窗口, 目标 {live_fps:.0f}fps"
              f"{f', ±{live_fmax:.0f}Hz' if live_fmax else ''}  (关窗口即停止绘图)")

    # debug 录制：默认不建对象，热路径上没有任何额外开销
    rec = None
    if debug_dir:
        rec = DopplerRecorder(cfg, debug_dir, debug_max_sec or (duration + 5.0))
        print(f"🔴 debug 录制已开启 -> {debug_dir}  "
              f"(上限 {rec.n_max} 帧, 预分配 {rec.nbytes/1e6:.1f} MB)")

    # --save-h：H（STFT 之前的 1kHz 复数序列）本体边录边写盘，默认不建对象
    hrec = None
    if h_dir:
        hrec = HRecorder(cfg, h_dir)
        print(f"🔴 save-h 已开启 -> {hrec.prefix}.*  (~58 MB/小时，后台线程追加写)")

    spec_every = 2          # 频谱列每 2 步发一次 = 25 列/秒（给网页瀑布图 + 落盘），不影响 DSP 速率
    spec_k = 0
    last_meta = 0.0
    src = None
    last_drop = 0
    last_ovf = 0
    ovf_times = []
    guard = 0          # 丢步后还要冻结判决的步数（环里还有断裂的数据）
    last_present = None
    last_beat = 0.0
    try:
        if dry_run:
            stream = _synthetic_steps(cfg, duration)
            errors = None
        else:
            from rt_source import UsrpSource
            src = UsrpSource(cfg).open()
            print(f"设备已开流: 实际采样率={src.actual_rate/1e6:.4f}MHz  spb={src.spb}")
            print("-" * 68)
            stream = src.steps()
            errors = src.errors

        t_run0 = time.monotonic()
        t_end = t_run0 + duration
        for raw in stream:
            t0 = time.perf_counter()
            sync.update(raw)
            power_mon.update(raw)

            # 20260826 新增：每一步（跟下面 Doppler 计算同一个窗口）都把这步的
            # dBFS 发出去，不做任何 debounce/节流——目的是拿来跟 present 判决
            # （debounce 后天生有 ~0.2~0.6s 延迟，见 rt_config.py 的 debounce_*
            # 注释）比反应速度，任何一步被吞掉都会让这个对比失真。
            #
            # 用 power_mon.inst（瞬时值），不用 power_mon.dbfs（EMA 平滑过，
            # alpha=0.05 时间常数 0.4s——PowerMonitor 自己的注释就说了 EMA 是
            # 给人看的，只有瞬时值才看得出遮挡这种零点几秒的事件，见 rt_detect.py）。
            #
            # 两路各自的 inst 都发（dBFS_channels），单一的 dBFS 字段（喂给网页
            # 现成的 feedDBFS() 判断接口）取两路均值——两路哪个更能代表"有没有
            # 遮挡"是后续判决算法要定的事，这里先把两路原始值都保留下来。
            #
            # Publisher 本身非阻塞（队列满就丢最旧的，不阻塞 DSP 循环；sink 是
            # None 时 send() 内部直接 return），50Hz 量级（step_sec 默认 0.02s）
            # 随便发不会拖慢这个循环，也跟下面 present 那次 pub.send() 一样不用
            # 额外判断 sink 存不存在。
            pub.send({
                "dBFS": round(sum(power_mon.inst) / len(power_mon.inst), 2),
                "dBFS_channels": [round(d, 2) for d in power_mon.inst],
                "wallClock": round(time.time() * 1000),
            })

            engine.ingest(raw)

            # 20260826 新增：task2/3/4——下行（Master 方向）功率判遮挡。必须放在
            # engine.ingest(raw) 之后（要读 engine.work，这份 carry 缓冲要先被
            # 这一步的新数据更新过）、但不用等 engine.process() 那堆 FFT/CAF 算完——
            # 尽量早发，跟上面 dBFS 那段一样是为了不要给"反应速度"对比引入
            # 不必要的延迟。字段名用 "power"（不是 "dBFS"）——见 dash-js/
            # shadowInputs.js 的 feedPowerShadow()，这是它专门等的那路输入，
            # 跟上面 uplink 的 "dBFS" 是两个独立的判断通道，故意不共用。
            # 只在 valid 时发（TDD 没锁定时，下行窗口这个概念本身不成立，
            # 发一个没意义的数字出去比不发更容易误导）。
            downlink_power.update(engine.work, sync)
            dl_judge.update(downlink_power)
            if downlink_power.valid:
                pub.send({
                    "power": round(downlink_power.inst, 2),
                    "wallClock": round(time.time() * 1000),
                })

            power = engine.process(sync.phase, sync.n_integrate)
            fd, pk = engine.peak(power)
            # ring 灌满前谱里还混着初始零值，判决不可信，这段不喂给检测器
            # 丢步 = 环形缓冲相位断裂，之后 n_ring 帧的谱是假的（单帧全频段能量爆、脊宽假命中）。
            # 丢步后冻结判决 n_ring 帧（0.2s）：不喂检测器，present 保持原值。
            # UHD overflow 也一样：采集侧丢了一小段采样，帧栅格/相位在那里不连续。errors.overflow
            # 在生产者线程 recv 时就计数，而消费者最多落后 4 步(80ms)才处理到那一步，所以冻结时间
            # 比 n_ring 多留 6 步余量。
            if src is not None and (src.dropped + src.errors.overflow) != last_drop:
                lost_total = src.dropped + src.errors.overflow
                if src.errors.overflow != last_ovf:
                    last_ovf = src.errors.overflow
                    ovf_times.append(time.monotonic() - t_run0)
                    print(f"\n⚠️  t={ovf_times[-1]:.1f}s: UHD overflow(第{last_ovf}次)，冻结判决 "
                          f"{(cfg.n_ring // cfg.n_frames_per_step + 7) * cfg.step_sec:.2f}s", flush=True)
                last_drop = lost_total
                guard = cfg.n_ring // cfg.n_frames_per_step + 7
            if guard > 0:
                guard -= 1
                present = detector.present
            else:
                present = detector.update(power, engine.freqs) if engine.ready else False
            # ---- 频谱列 + meta 外发（网页瀑布图、isac_bridge 落盘用）----
            # 时间戳 = 本机 time.time()（ms），与 present 翻转事件、dBFS/power 用同一个钟；
            # 这一列覆盖的是 [wallClock-0.2s, wallClock] 的数据（Blackman 窗中心≈wallClock-0.1s）。
            if isinstance(sink, UdpSink) and engine.ready:      # --publish(stdout) 不发，免得刷屏
                spec_k += 1
                if spec_k % spec_every == 0:
                    pub.send({"spec": encode_spec(to_db(power)),
                              "wallClock": round(time.time() * 1000, 1),
                              "ridge": round(detector.ridge_hz, 1),
                              "hit": int(detector.ridge_hit),
                              "v": int(present),
                              "E": int(detector.score)})
                now_m = time.monotonic()
                if now_m - last_meta >= 5.0:
                    last_meta = now_m
                    pub.send({"meta": {
                        "ridge_thresh_hz": cfg.ridge_thresh_hz, "ridge_thresh_db": cfg.ridge_thresh_db,
                        "ridge_search_hz": cfg.ridge_search_hz,
                        "verdict": (cfg.ridge_verdict if cfg.use_ridge else "legacy_energy_cfar"),
                        "acc_w": cfg.ridge_acc_w, "acc_cap": cfg.ridge_acc_cap,
                        "acc_enter": cfg.ridge_acc_enter, "acc_exit": cfg.ridge_acc_exit,
                        "acc_hold": cfg.ridge_acc_hold,
                        "mofn": [cfg.ridge_debounce_n, cfg.ridge_debounce_enter, cfg.ridge_debounce_exit],
                        "step_sec": cfg.step_sec, "window_sec": cfg.window_sec,
                        "spec_every_steps": spec_every, "col_rate_hz": 1.0 / (cfg.step_sec * spec_every),
                        "fs_out_hz": cfg.fs_out, "nfft": cfg.nfft, "dc_guard_hz": cfg.dc_guard_hz,
                        "db_min": SPEC_DB_MIN, "db_max": SPEC_DB_MAX,
                        "sample_rate_hz": cfg.sample_rate, "gain_db": cfg.gain,
                        "sync_locked": bool(sync.locked)}})
            # 录制放在计时区**内**：它确实占用每步预算，藏起来只会让 p99 骗人。
            # 实测开销 ~1µs（一次 2KB memcpy），对 4ms 的步长可以忽略。
            if rec is not None:
                rec.add(time.monotonic() - t_run0, engine.last_spectrum, present,
                        detector.n_hits, detector.max_run, detector.peak_hz, engine.ready,
                        power_mon.inst, detector.energy.e_db,
                        detector.energy.floor_db or 0.0)
            if hrec is not None:
                hrec.add(engine.last_dec, engine.last_amp, engine.ready, guard > 0)
            tag = "[丢步,冻结判决]" if guard > 0 else ("" if engine.ready else "[灌注中]")
            # 实时图也算进计时区：它每 4 步要花几毫秒，是本方案里最贵的一项，
            # 挪到计时区外面只会让 p99 好看而不解决丢步。分项耗时见 lw.status()。
            if lw is not None:
                lw.update(power, fd, f"{detector.status()} {power_mon.status()} "
                                     f"{downlink_power.status()} {dl_judge.status()} {tag}",
                          present, ridge_hz=detector.ridge_hz if cfg.use_ridge else None,
                          raw_hit=detector.ridge_hit if cfg.use_ridge else None)
            dt_ms = (time.perf_counter() - t0) * 1e3
            stats.add(dt_ms)

            # 状态翻转时立即发；另外每 heartbeat_sec 重发一次当前状态。
            # 心跳是给下游用的：桥接进程后启动、或丢了个 UDP 包时，最多一个
            # 心跳周期就能同步回来；下游也能靠"多久没收到"判断本进程还活着没。
            now = time.monotonic()
            if engine.ready and (present != last_present
                                 or now - last_beat >= heartbeat_sec):
                pub.send({"present": bool(present),
                          "doppler_hz": round(detector.peak_hz, 1),
                          "bins": detector.n_hits, "run": detector.max_run,
                          "score": detector.score,
                          "energy_db": round(detector.energy.margin_db, 1),
                          "ridge_hz": round(detector.ridge_hz, 1),
                          "t": round(time.time(), 3),
                          "wallClock": round(time.time() * 1000, 1)})
                last_present = present
                last_beat = now

            if wf:
                wf.update(to_db(power), f"{fd:+7.1f}Hz {detector.status()} {tag}")
            else:
                peak_line.update(fd, pk, f"{dt_ms:5.2f}ms {detector.status()} "
                                         f"{power_mon.status()} "
                                         f"{downlink_power.status()} {dl_judge.status()} {tag}")
            if time.monotonic() >= t_end:
                break
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C，停止。")
    finally:
        if src is not None:
            src.close()
        pub.stop()
        if lw is not None:
            lw.close()

    print("\n" + "-" * 68)
    print(stats.summary(cfg.step_sec * 1e3))
    print(sync.status())
    print(power_mon.status())
    print(f"{downlink_power.status()}  {dl_judge.status()}")
    print(f"判决: {'有人' if detector.present else '无人'}  "
          f"score={detector.score}/{detector._n}")
    print(pub.status())
    if lw is not None:
        print(lw.status())
    if hrec is not None:
        hrec.close(extra={"sync_locked": sync.locked, "sync_phase": sync.phase,
                          "sync_n_integrate": sync.n_integrate, "dry_run": dry_run,
                          "uhd_errors": str(errors) if errors is not None else None})
        print(f"💾 {hrec.status()}  (读取: /usr/bin/python3 {os.path.join(DEBUG_DIR, 'load_h.py')} {hrec.prefix})")
    if rec is not None:
        print(rec.status())
        path = rec.save(engine.freqs, extra={
            "sync_locked": sync.locked, "sync_contrast": round(sync.contrast, 4),
            "sync_duty": round(sync.duty, 4), "sync_phase": sync.phase,
            "sync_n_integrate": sync.n_integrate,
            "power_dbfs": [round(d, 2) for d in power_mon.dbfs if d is not None],
            "dry_run": dry_run,
            "uhd_errors": str(errors) if errors is not None else None,
        })
        if path:
            print(f"💾 已存 {path}")
            print(f"   出图: /usr/bin/python3 {os.path.join(DEBUG_DIR, 'plot_doppler.py')}")
    if not dry_run and errors is not None:
        print(f"UHD 错误: {errors}   主动丢步={src.dropped if src else 0}"
              + (f"   overflow 发生在 t={[round(x, 1) for x in ovf_times]}s" if ovf_times else ""))
        if errors.overflow:
            print("⚠️  出现 overflow：采集侧跟不上。先排查 USB 控制器/线缆，"
                  "再考虑降采样率——计算侧余量见上方 p99。")
        else:
            print("✅ 无 overflow")
    return 0


def _synthetic_steps(cfg: RtConfig, duration: float, target_period: float = 4.0):
    """不碰硬件的自检数据源：造带 TDD 结构 + 一个多普勒分量的假数据。

    目标按 target_period 的周期**开一半关一半**（默认 2s 有 / 2s 无），不是全程常开。
    这不只是为了好看——全程恒定的单音会在 ~4s 内被 ClutterMap 学进背景然后消失
    （匀速不变的目标本来就是它的设计盲区），自检会假阴性。有开有关才真正走通
    「基线学习 -> 目标出现 -> 检出 -> 目标消失 -> 释放」这条完整链路。
    """
    rng = np.random.default_rng(0)
    n = cfg.n_step
    buf = np.zeros((cfg.num_channels, n * 2), dtype=np.int16)
    on = np.zeros(n, dtype=bool)
    for k in range(cfg.n_frames_per_step):
        on[k * cfg.n_period:k * cfg.n_period + cfg.n_on] = True
    on2 = np.repeat(on, 2)
    t_end = time.monotonic() + duration
    phase = 0.0
    while time.monotonic() < t_end:
        # 两路必须灌**同一份**波形（各自再叠独立噪声），否则 conj(ch0)*ch1 是
        # 噪声乘噪声，下面注入的 120Hz 多普勒根本出不来，频率轴就白验了。
        sig = rng.integers(-8000, 8000, n * 2).astype(np.int16)
        for ch in range(cfg.num_channels):
            buf[ch, on2] = sig[on2] + rng.integers(-400, 400, on2.sum(), dtype=np.int16)
        buf[:, ~on2] = rng.integers(-200, 200, (cfg.num_channels, (~on2).sum()),
                                    dtype=np.int16)
        # 给 ch1 叠一个 120Hz 的多普勒旋转，验证频率轴是否正确
        on = (phase % target_period) >= (target_period / 2)
        if on:
            t = np.arange(n) / cfg.sample_rate + phase
            rot = np.exp(1j * 2 * np.pi * 120.0 * t)
            c1 = (buf[1, 0::2].astype(np.float32)
                  + 1j * buf[1, 1::2].astype(np.float32)) * rot
            buf[1, 0::2] = np.clip(c1.real, -32767, 32767).astype(np.int16)
            buf[1, 1::2] = np.clip(c1.imag, -32767, 32767).astype(np.int16)
        phase += cfg.step_sec
        yield buf
        time.sleep(cfg.step_sec)


def main() -> int:
    p = argparse.ArgumentParser(description="实时多普勒 (不落盘)")
    p.add_argument("--duration", type=float, default=20.0, help="运行秒数")
    p.add_argument("--fs", type=float, default=10.0, help="采样率 MHz")
    p.add_argument("--gain", type=float, default=30.0)
    p.add_argument("--serial", type=str, default="32392D3")
    p.add_argument("--step", type=float, default=0.02, help="步进秒")
    p.add_argument("--window", type=float, default=0.2, help="窗长秒")
    p.add_argument("--waterfall", action="store_true", help="ASCII 瀑布图")
    p.add_argument("--dry-run", action="store_true", help="不碰硬件，用合成数据自检")
    p.add_argument("--publish", action="store_true",
                   help="把有人/无人判决以 JSON 外发（默认打到 stdout，换成你的 IP 推送即可）")
    p.add_argument("--debug", action="store_true",
                   help="录制多普勒谱到 debug/（唯一会落盘的开关，默认关）")
    p.add_argument("--debug-dir", type=str, default=DEBUG_DIR,
                   help=f"录制输出目录（默认 {DEBUG_DIR}）")
    p.add_argument("--debug-max-sec", type=float, default=0.0,
                   help="录制缓冲上限秒数（默认 = duration + 5）")
    p.add_argument("--save-h", action="store_true",
                   help="把 H（1kHz 复数相关系数，STFT 之前）+ 每帧幅度 + 时间戳边录边存（~58MB/小时）；"
                        "可和 --isac / --debug 同用")
    p.add_argument("--h-dir", type=str, default=os.path.join(os.path.dirname(DEBUG_DIR), "h_logs"),
                   help="--save-h 输出目录（默认 RealtimeISAC/h_logs）")
    p.add_argument("--live", action="store_true",
                   help="弹一个实时滚动多普勒瀑布图（数据从右往左填）")
    p.add_argument("--live-sec", type=float, default=15.0, help="实时图时间窗(秒)")
    p.add_argument("--live-fps", type=float, default=20.0, help="实时图目标刷新率")
    p.add_argument("--live-fmax", type=float, default=None,
                   help="实时图只画 ±这么多 Hz（默认全量程 ±500）")
    p.add_argument("--isac", action="store_true",
                   help="把有人/无人 + 每步的 dBFS 以 UDP 发给 isac_bridge.py"
                        "（-> 网页 shadowing/normal + dBFS 判断通道）")
    p.add_argument("--isac-host", type=str, default="127.0.0.1")
    p.add_argument("--isac-port", type=int, default=9099)
    p.add_argument("--heartbeat", type=float, default=2.0,
                   help="每隔这么多秒重发一次当前状态（0 = 只在翻转时发）")
    p.add_argument("--n-on-us", type=float, default=0.0,
                   help="强制每帧积分多少微秒（0=用实测的 ON 段长度，对比实验用）")
    p.add_argument("--clutter-map", action="store_true",
                   help="打开 CFAR 前的逐bin背景归一化（默认关，实测帮助不大）")
    p.add_argument("--no-tracking-cal", action="store_true",
                   help="关掉 AD9361 的 DC offset / IQ 平衡跟踪校准（默认开；"
                        "关掉实测会制造虚警，只用于对比实验）")
    p.add_argument("--legacy-judge", action="store_true",
                   help="退回旧判据 Energy+CFAR（默认是 DC 脊宽，与 debug/full_analysis.py 一致）")
    # 20261128：默认 90 Hz / 6 dB / ±100 Hz / 退出 4 步 → 50 Hz / 4 dB / ±150 Hz / 15 步（提前量对 ping 中位 0.32 → 1.00 s，
    # 见 experiments/20261128_ridge_tuning/README.md）。退回旧值：--ridge-thresh-hz 90 --ridge-thresh-db 6 --ridge-search-hz 100 --ridge-acc-hold 4
    p.add_argument("--ridge-thresh-hz", type=float, default=50.0,
                   help="DC 脊宽 >= 这个值判命中（默认 50，20261128 调；旧值 90 是 20260930 标定）")
    p.add_argument("--ridge-thresh-db", type=float, default=4.0,
                   help="脊线 bin 须高出全谱中位数这么多 dB（默认 4；旧值 6）")
    p.add_argument("--ridge-search-hz", type=float, default=150.0,
                   help="脊宽从 0 Hz 往两侧最多扩到这里（默认 150；旧值 100）")
    p.add_argument("--ridge-acc-hold", type=int, default=15,
                   help="accum 判决：证据连续这么多步低于退出门限才退出（默认 15 ≈ 0.3 s；旧值 4）")
    p.add_argument("--debounce", type=str, default=None, metavar="N,ENTER,EXIT",
                   help="脊宽判据的 M-of-N 去抖，格式 N,ENTER,EXIT。默认 20,10,3：最近 20 步里 "
                        ">=10 步命中进入有人，<3 步才退出。更快的例子：12,6,2")
    p.add_argument("--verdict", choices=("accum", "mofn"), default=None,
                   help="脊宽判决形式：accum=证据累积（默认，进入更快），mofn=M-of-N 去抖")
    p.add_argument("--no-energy", action="store_true",
                   help="关掉宽带能量主判据，只看 CFAR 裸跑（默认开；"
                        "仅用于单独 debug CFAR，别用来跑生产）")
    a = p.parse_args()
    cfg = RtConfig(serial=a.serial, sample_rate=a.fs * 1e6, gain=a.gain,
                   step_sec=a.step, window_sec=a.window,
                   force_n_on_us=a.n_on_us,
                   use_clutter_map=a.clutter_map,
                   rx_tracking_cal=not a.no_tracking_cal,
                   use_energy=not a.no_energy,
                   use_ridge=not a.legacy_judge,
                   ridge_thresh_hz=a.ridge_thresh_hz,
                   ridge_thresh_db=a.ridge_thresh_db,
                   ridge_search_hz=a.ridge_search_hz,
                   ridge_acc_hold=a.ridge_acc_hold)
    if a.verdict:
        cfg.ridge_verdict = a.verdict
    if a.debounce:
        cfg.ridge_verdict = "mofn"       # 显式给了去抖参数就是要 M-of-N
        n_, e_, x_ = (int(v) for v in a.debounce.split(","))
        cfg.ridge_debounce_n, cfg.ridge_debounce_enter, cfg.ridge_debounce_exit = n_, e_, x_
    sink = UdpSink(a.isac_host, a.isac_port) if a.isac else None
    return run(cfg, a.duration, a.waterfall, a.dry_run, a.publish,
               debug_dir=a.debug_dir if a.debug else None,
               debug_max_sec=a.debug_max_sec, live=a.live, live_sec=a.live_sec,
               live_fps=a.live_fps, live_fmax=a.live_fmax, sink=sink,
               heartbeat_sec=a.heartbeat, h_dir=a.h_dir if a.save_h else None)


if __name__ == "__main__":
    sys.exit(main())
