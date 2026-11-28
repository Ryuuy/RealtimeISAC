#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 11-28 当天的实验数据整理进 data_archive/20261128/（在家分析用）。可以重复运行：只复制变化过的文件（边录边增长的 h_logs/isac_logs 会更新）。

    /usr/bin/python3 sync_archive_20261128.py            # 复制 + 重写 MANIFEST.md

布局（沿用 data_archive/MANIFEST.md 的约定：isac_logs 被 .gitignore 忽略，所以存档时叫 sessions_raw）：
  h_logs/              rt_main --save-h：dec(复数) / 每帧 ch0 ch1 幅度 / 时间戳 / 标志
  sessions_raw/        bridge 的会话(.npz)、NTG XML csv(10 Hz)、六状态 csv、ping csv、日志
  dash_snapshots_gz/   浏览器 Save Full Snapshot（无损 gzip -9）
  probe_runs/          无头页面 + 数据面探测（不含 chrome_profile）
  dash_update_packages/ 给 Windows server 的更新包（DASH 客户端代码）
没有存的：原始 IQ（当天没录）。preflight_runs/20261128_* 和 experiments/ 直接在仓库里，不复制。
"""
import argparse
import glob
import gzip
import hashlib
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ARC = os.path.join(ROOT, "data_archive", "20261128")
HOME = os.path.expanduser("~")
DAY = "20261128"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def copy_if_changed(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst) and os.path.getsize(dst) == os.path.getsize(src) and os.path.getmtime(dst) >= os.path.getmtime(src) - 1:
        return False
    shutil.copy2(src, dst); return True


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--events", action="store_true"); a = ap.parse_args()
    n_new = 0
    for f in sorted(glob.glob(os.path.join(ROOT, "h_logs", f"h_{DAY}_*"))):
        if os.path.getsize(f) == 0:
            continue
        n_new += copy_if_changed(f, os.path.join(ARC, "h_logs", os.path.basename(f)))
    for f in sorted(glob.glob(os.path.join(ROOT, "isac_logs", f"*{DAY}*"))):
        n_new += copy_if_changed(f, os.path.join(ARC, "sessions_raw", os.path.basename(f)))
    for f in sorted(glob.glob(os.path.join(HOME, "Downloads", "dashSnapshot_2026-11-28_*.json"))):
        dst = os.path.join(ARC, "dash_snapshots_gz", os.path.basename(f) + ".gz")
        if not (os.path.exists(dst) and os.path.getmtime(dst) >= os.path.getmtime(f)):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(f, "rb") as fi, gzip.GzipFile(dst, "wb", compresslevel=9, mtime=0) as fo:
                shutil.copyfileobj(fi, fo)
            n_new += 1
    for d in sorted(glob.glob(os.path.join(ROOT, "probe_runs", f"{DAY}_*"))):
        for dp, dn, fn in os.walk(d):
            dn[:] = [x for x in dn if x != "chrome_profile"]
            for f in fn:
                src = os.path.join(dp, f); rel = os.path.relpath(src, os.path.join(ROOT, "probe_runs"))
                n_new += copy_if_changed(src, os.path.join(ARC, "probe_runs", rel))
    for f in sorted(glob.glob(os.path.join(HOME, "DASH_update_20261128", "*.zip")) + glob.glob(os.path.join(HOME, "DASH_update_20261128", "README*")) + glob.glob(os.path.join(HOME, "DASH_update_20261128", "SHA256SUMS*"))):
        n_new += copy_if_changed(f, os.path.join(ARC, "dash_update_packages", os.path.basename(f)))
    print(f"copied/updated {n_new} files")


    rows = []; big = []
    for dp, dn, fn in os.walk(ARC):
        for f in sorted(fn):
            p = os.path.join(dp, f)
            if f == "MANIFEST.md":
                continue
            sz = os.path.getsize(p); rows.append((os.path.relpath(p, ARC), sz, sha256(p)))
            if sz > 90 * 1024 * 1024:
                big.append((p, sz))
    rows.sort()
    with open(os.path.join(ARC, "MANIFEST.md"), "w", encoding="utf-8") as m:
        m.write(f"# data_archive/20261128 — 2026-11-28 实验数据（在家分析用）\n\n生成于 {time.strftime('%Y-%m-%d %H:%M:%S')}（`sync_archive_20261128.py`，可重复运行）。\n\n")
        m.write("先读 `WALK_LOG_20261128.md`（每一轮几点到几点、条件、要排除的时段）和 `../../20261128_今天做了什么.md`（做法和结论）。\n\n")
        m.write("- `h_logs/h_20261128_<时间戳>.*`：dec（complex64，1 kHz）、每帧 ch0/ch1 幅度、时间戳、可用标志，用 `debug/load_h.py` 读。\n")
        m.write("- `sessions_raw/`：`isac_*.npz`（多普勒瀑布、检测、ch0/ch1 dBFS、页面遥测）、`ntg_*.csv`（NTG XML 10 Hz，`master_valid`）、`ntgstate_*.csv`（六状态 1 Hz，认证过程）、`dataplane_*.csv`（ping 5 Hz）。**18:13–约 18:25 NTG 管理口过载，19:12:57–19:30:40 Ubuntu NTG logger 停了（那段只有六状态和 ping）。**\n")
        m.write("- `dash_snapshots_gz/`：浏览器快照（gzip -9）。注意快照只含该次打开页面以来的数据。\n")
        m.write("- `dash_update_packages/`：当天装到 Windows server 的 DASH 客户端更新包。\n")
        m.write("- 体检结果在仓库的 `preflight_runs/20261128_*`；判据离线调参在 `experiments/20261128_ridge_tuning/`。\n\n")
        m.write("| 文件 | 大小 [B] | sha256 |\n|---|---:|---|\n")
        for rel, sz, sh in rows:
            m.write(f"| `{rel}` | {sz} | `{sh}` |\n")
    tot = sum(r[1] for r in rows)
    print(f"archive: {len(rows)} files, {tot/1e6:.1f} MB; files > 90 MB: {big or 'none'}")
    return 1 if big else 0


if __name__ == "__main__":
    sys.exit(main())
