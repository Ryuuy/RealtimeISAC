#!/bin/bash
# 实验前 10 s 体检（增益 0 dB，和 run_rt.sh 一致；要试别的增益就加 --gain N），不能和 run_rt.sh 同时跑（都要占 B210）。
cd "$(dirname "$0")" && exec /usr/bin/python3 preflight/preflight.py --gain 0 "$@"
