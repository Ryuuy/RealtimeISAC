DASH_20261128_activetp.zip —— 4 个文件：dash-js/bandwidth.js、DASHttp.js、adaptationlogic.js、isac.js
覆盖在已装好 10-25 三个包（DASH_20261025_code / 25b / 25c）的 DASH_html_old-main 上，解压时选"覆盖"。
不需要重启 server7.js（它每次请求都重新读文件）；浏览器 Ctrl+F5 强制刷新。

改了什么：
1) 新测速 activeTp（网址加 &est=active 才给 ABR 用；不加就是原来的 10 s 加权平均）
   网速 = 最近 1 秒"传输时间"内收到的字节数 × 8 ÷ 这段传输时间
   传输时间 = 至少有一个分片请求还没完成的时间（空闲不算 → 不会掉成 0；在飞但收不到数据照算 → 断线约 1 s 降到 0）
2) ISAC 触发（doppler_detected）时的码率：默认改成新逻辑，不再"强制最低码率 + 缓冲 30 s"
   触发那一刻算一次：要补 = 15 − 当前缓冲（向上取整到整片 2 s），码率上限 = 最近网速 × 1.4 s ÷ 要补的秒数，
   取不超过上限的最高档并立刻切过去；缓冲已经 ≥ 15 s 就不干预。离开警报后不丢弃缓冲。
   &isacold=1 退回旧逻辑；&alertbuf=15 / &alertt=1.4 可改参数。
   注意：normal 缓冲目标默认 20 s（≥15），网速好时缓冲一直在 20 s 附近，新规则不会出手；要让它起作用可加 &buf=10。

推荐网址：
  http://192.168.1.5:8080/?mpd=tos&est=active&autosave=off
检查（F12 控制台）：
  activeTp.enabled        → true（加了 est=active）
  activeTp.bps            → 下载过分片后是一个数（bps）
  isac.useOld             → false
  触发一次 doppler_detected 后控制台有一行 "ISAC alert plan {...}"
新增遥测字段：分片决策里 activeTpBps / estMode；ISAC 事件里 alertPlan（B/R/上限/选中档位）。
