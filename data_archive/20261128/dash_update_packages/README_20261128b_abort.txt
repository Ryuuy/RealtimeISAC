DASH_20261128b_abort.zip —— 2 个文件：dash-js/DASHttp.js、dash-js/isac.js（覆盖在 20261128_activetp 之上）
解压到 DASH_html_old-main 本身（同 server7.js 那层），替换；不用重启 node；浏览器 Ctrl+F5。
改了什么：ISAC 触发时，正在下的分片码率比计划高 → 中断它，马上按计划码率重下同一片。
检查：F12 控制台输入 typeof abortSegmentIfAbove → "function"；触发时控制台 "ISAC alert plan {...,"aborted":true}"
      和 "segment aborted by ISAC alert"；快照 requests 里会有 state=aborted。
