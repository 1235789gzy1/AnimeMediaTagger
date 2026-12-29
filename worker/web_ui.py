from __future__ import annotations

import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


def query_nvidia_gpu_stats() -> dict[str, Any]:
    """Query live NVIDIA GPU temperature, utilization, VRAM, power & fan via nvidia-smi."""
    try:
        res = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw,power.limit,fan.speed",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return {"available": False}
        line = res.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 5:
            return {"available": False}

        def _f(idx: int) -> float | None:
            if idx >= len(parts):
                return None
            v = parts[idx]
            if not v or v.lower() in ("n/a", "[n/a]", "[not supported]"):
                return None
            try:
                return float(v)
            except ValueError:
                return None

        mem_used = _f(3) or 0.0
        mem_total = _f(4) or 1.0
        return {
            "available": True,
            "name": parts[0],
            "temp_c": _f(1),
            "util_pct": _f(2),
            "mem_used_mb": round(mem_used, 1),
            "mem_total_mb": round(mem_total, 1),
            "mem_pct": round(min(100.0, (mem_used / max(mem_total, 1.0)) * 100.0), 1),
            "power_w": _f(5),
            "power_limit_w": _f(6),
            "fan_pct": _f(7),
        }
    except Exception:
        return {"available": False}


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>GPU Worker 实时监控与调参台</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; background: #090d16; color: #e2e8f0; }
  .wrap { max-width: 960px; margin: 0 auto; padding: 20px 16px 40px; }
  .header { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 18px; }
  .title { font-size: 18px; font-weight: 700; color: #fff; display: flex; align-items: center; gap: 8px; }
  .badge { font-size: 11px; padding: 2px 8px; border-radius: 999px; font-weight: 600; }
  .ok { background: #064e3b; color: #6ee7b7; border: 1px solid #059669; }
  .warn { background: #451a03; color: #fcd34d; border: 1px solid #d97706; }
  .err { background: #4c0519; color: #fda4af; border: 1px solid #e11d48; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; margin-bottom: 16px; }
  .card { background: #111827; border: 1px solid #1f2937; border-radius: 14px; padding: 14px 16px; }
  .label { font-size: 12px; color: #94a3b8; }
  .val { font-size: 24px; font-weight: 700; color: #fff; margin-top: 4px; font-variant-numeric: tabular-nums; }
  .sub { font-size: 11px; color: #64748b; margin-top: 4px; }
  .bar-bg { height: 7px; background: #1e293b; border-radius: 999px; overflow: hidden; margin-top: 8px; }
  .bar { height: 100%; border-radius: 999px; transition: width .35s ease, background .35s ease; }
  .controls { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 14px; margin-top: 12px; }
  .ctrl label { display: block; font-size: 12px; color: #cbd5e1; margin-bottom: 6px; }
  .ctrl input[type="number"], .ctrl input[type="range"] { width: 100%; }
  input[type="number"] { background: #090d16; border: 1px solid #334155; color: #fff; border-radius: 8px; padding: 7px 10px; font-size: 13px; font-family: ui-monospace, monospace; }
  .row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .btn { cursor: pointer; border: none; border-radius: 9px; padding: 8px 16px; font-size: 13px; font-weight: 600; transition: .15s; }
  .btn-primary { background: #4f46e5; color: #fff; }
  .btn-primary:hover { background: #6366f1; }
  .btn-amber { background: #d97706; color: #fff; }
  .btn-emerald { background: #059669; color: #fff; }
  .toast { font-size: 12px; color: #6ee7b7; }
  .meta { font-size: 12px; color: #94a3b8; font-family: ui-monospace, monospace; }
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <div>
      <div class="title">
        <span>⚡ AnimeMediaTagger GPU Worker</span>
        <span id="stateBadge" class="badge ok">连接中...</span>
      </div>
      <div id="metaLine" class="meta" style="margin-top:4px;">正在读取节点状态...</div>
    </div>
    <div class="row">
      <button id="pauseBtn" class="btn btn-amber" onclick="togglePause()">暂停推理</button>
    </div>
  </div>

  <!-- GPU Telemetry Cards -->
  <div class="grid">
    <div class="card">
      <div class="label">显卡温度</div>
      <div id="gpuTemp" class="val">-- °C</div>
      <div class="bar-bg"><div id="tempBar" class="bar" style="width:0%;background:#10b981;"></div></div>
      <div id="gpuPower" class="sub">功耗: -- W · 风扇: --%</div>
    </div>
    <div class="card">
      <div class="label">GPU 核心占用</div>
      <div id="gpuUtil" class="val">-- %</div>
      <div class="bar-bg"><div id="utilBar" class="bar" style="width:0%;background:#6366f1;"></div></div>
      <div id="gpuName" class="sub">--</div>
    </div>
    <div class="card">
      <div class="label">显存占用 (VRAM)</div>
      <div id="gpuMem" class="val">-- / -- MB</div>
      <div class="bar-bg"><div id="memBar" class="bar" style="width:0%;background:#0ea5e9;"></div></div>
      <div id="gpuMemSub" class="sub">建议保持 &lt; 90% 防止溢出共享内存</div>
    </div>
    <div class="card">
      <div class="label">实时打标速度</div>
      <div id="speedVal" class="val">0.00 张/秒</div>
      <div id="totalVal" class="sub">累计完成: 0 张 · 模型: --</div>
    </div>
  </div>

  <!-- Live Rolling Line Chart (GPU Util %, VRAM %, Temp °C) -->
  <div class="card" style="margin-bottom:16px;">
    <div class="row" style="justify-content:space-between;margin-bottom:8px;">
      <div style="font-weight:600;font-size:13px;color:#fff;">实时负载曲线（最近 2 分钟）</div>
      <div class="row" style="font-size:11px;gap:14px;">
        <span style="color:#818cf8;">● GPU 占用 %</span>
        <span style="color:#38bdf8;">● 显存 %</span>
        <span style="color:#fbbf24;">● 温度 °C</span>
      </div>
    </div>
    <canvas id="gpuChart" width="900" height="150" style="width:100%;height:150px;display:block;border-radius:8px;background:#090d16;"></canvas>
  </div>

  <!-- Live Tuning Controls -->
  <div class="card">
    <div class="row" style="justify-content:space-between;">
      <div style="font-weight:600;font-size:14px;color:#fff;">实时负载与批量参数（下一批任务立即生效，无需重启）</div>
      <span id="toast" class="toast"></span>
    </div>

    <div class="controls">
      <div class="ctrl" style="grid-column: 1 / -1;">
        <label>主节点 IP / 地址 (master_url，支持只填 IP 自动补全 :8788，保存后持久化到本地)</label>
        <input id="inServer" type="text" placeholder="如 192.168.0.60 或 http://192.168.1.5:8788" />
        <div class="sub">修改后会自动保存到 worker_config.json 并立即重连新主节点，下次一键启动直接复用</div>
      </div>
      <div class="ctrl">
        <label>网络拉取批量 (batch_size: 1~64)</label>
        <input id="inBatch" type="number" min="1" max="64" value="16" />
        <div class="sub">每次从 NAS 拉取的张数，越大越省网络往返</div>
      </div>
      <div class="ctrl">
        <label>显卡子批上限 (gpu_sub_batch: 1~32)</label>
        <input id="inSubBatch" type="number" min="1" max="32" value="4" />
        <div class="sub">单次送进 CUDA 的张数（6G 显存建议 4，12G+ 可 8~16）</div>
      </div>
      <div class="ctrl">
        <label>限流休眠 (throttle_ms: 0=满速)</label>
        <input id="inThrottle" type="number" min="0" max="5000" step="50" value="0" />
        <div class="sub">每张图间隔休眠毫秒，边办公/玩游戏可设 150~400</div>
      </div>
      <div class="ctrl">
        <label>高温自动降速阈值 (°C, 0=关闭)</label>
        <input id="inTempLimit" type="number" min="0" max="95" step="1" value="0" />
        <div class="sub">超过此温度自动每批暂停降温 3 秒保护笔记本</div>
      </div>
    </div>

    <div class="row" style="margin-top:16px;">
      <button class="btn btn-primary" onclick="saveParams()">保存并立即生效</button>
      <button class="btn" style="background:#1e293b;color:#cbd5e1;" onclick="applyPreset(16, 4, 0, 0)">满血挂机 (16 / 子批4 / 0ms)</button>
      <button class="btn" style="background:#1e293b;color:#cbd5e1;" onclick="applyPreset(8, 2, 200, 80)">静音办公 (8 / 子批2 / 200ms / 80°C限温)</button>
    </div>
  </div>
</div>

<script>
let initialized = false;
let currentPaused = false;
const MAX_POINTS = 60;
const histUtil = [];
const histMem = [];
const histTemp = [];

function drawChart() {
  const canvas = document.getElementById('gpuChart');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  if (rect.width > 0 && (canvas.width !== Math.round(rect.width * dpr) || canvas.height !== Math.round(rect.height * dpr))) {
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
  }
  const W = canvas.width, H = canvas.height;
  ctx.clearRect(0, 0, W, H);

  // Horizontal grid lines (0, 25, 50, 75, 100)
  ctx.strokeStyle = 'rgba(51,65,85,0.45)';
  ctx.lineWidth = 1 * dpr;
  ctx.font = `${10 * dpr}px ui-monospace, monospace`;
  ctx.fillStyle = '#64748b';
  for (const pct of [0, 25, 50, 75, 100]) {
    const y = H - (pct / 100) * (H - 18 * dpr) - 8 * dpr;
    ctx.beginPath();
    ctx.moveTo(28 * dpr, y);
    ctx.lineTo(W - 6 * dpr, y);
    ctx.stroke();
    ctx.fillText(String(pct), 4 * dpr, y + 3 * dpr);
  }

  function plotSeries(arr, color, fill) {
    if (arr.length < 2) return;
    const x0 = 28 * dpr, x1 = W - 6 * dpr;
    const step = (x1 - x0) / (MAX_POINTS - 1);
    const startIdx = MAX_POINTS - arr.length;
    ctx.beginPath();
    arr.forEach((v, i) => {
      const x = x0 + (startIdx + i) * step;
      const clamped = Math.max(0, Math.min(100, v || 0));
      const y = H - (clamped / 100) * (H - 18 * dpr) - 8 * dpr;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = color;
    ctx.lineWidth = 2 * dpr;
    ctx.stroke();
    if (fill) {
      ctx.lineTo(x0 + (startIdx + arr.length - 1) * step, H - 8 * dpr);
      ctx.lineTo(x0 + startIdx * step, H - 8 * dpr);
      ctx.closePath();
      ctx.fillStyle = fill;
      ctx.fill();
    }
  }

  plotSeries(histUtil, '#818cf8', 'rgba(129,140,248,0.14)');
  plotSeries(histMem, '#38bdf8', null);
  plotSeries(histTemp, '#fbbf24', null);
}

function colorByPct(v, warnAt, errAt) {
  if (v >= errAt) return '#f43f5e';
  if (v >= warnAt) return '#f59e0b';
  return '#10b981';
}

async function poll() {
  try {
    const res = await fetch('/api/status').then(r => r.json());
    const w = res.worker || {};
    const g = res.gpu || {};
    currentPaused = !!w.paused;

    const badge = document.getElementById('stateBadge');
    if (w.paused) {
      badge.textContent = '已暂停';
      badge.className = 'badge warn';
    } else if (w.thermal_throttling) {
      badge.textContent = '高温降温中';
      badge.className = 'badge warn';
    } else if (w.state === 'running') {
      badge.textContent = '推理中';
      badge.className = 'badge ok';
    } else {
      badge.textContent = w.state || '空闲';
      badge.className = 'badge ok';
    }

    const pBtn = document.getElementById('pauseBtn');
    pBtn.textContent = w.paused ? '恢复推理' : '暂停推理';
    pBtn.className = w.paused ? 'btn btn-emerald' : 'btn btn-amber';

    document.getElementById('metaLine').textContent =
      `主节点: ${w.server} · 节点: ${w.name} (${w.device}) · 最近一批耗时: ${w.last_batch_sec || 0}s`;
    document.getElementById('speedVal').textContent = `${(w.speed_ips || 0).toFixed(2)} 张/秒`;
    document.getElementById('totalVal').textContent =
      `累计完成: ${w.processed_total || 0} 张 · 当前模型: ${w.last_model || '待命'}`;

    if (g.available) {
      const temp = g.temp_c ?? 0;
      document.getElementById('gpuTemp').textContent = g.temp_c != null ? `${g.temp_c} °C` : '-- °C';
      const tb = document.getElementById('tempBar');
      tb.style.width = `${Math.min(100, temp)}%`;
      tb.style.background = colorByPct(temp, 75, 84);

      const pwr = g.power_w != null ? `${g.power_w.toFixed(0)}/${(g.power_limit_w || 0).toFixed(0)} W` : '-- W';
      const fan = g.fan_pct != null ? `${g.fan_pct}%` : '自动';
      document.getElementById('gpuPower').textContent = `功耗: ${pwr} · 风扇: ${fan}`;

      const util = g.util_pct ?? 0;
      document.getElementById('gpuUtil').textContent = `${util} %`;
      const ub = document.getElementById('utilBar');
      ub.style.width = `${Math.min(100, util)}%`;
      ub.style.background = '#6366f1';
      document.getElementById('gpuName').textContent = g.name || '--';

      document.getElementById('gpuMem').textContent = `${Math.round(g.mem_used_mb)} / ${Math.round(g.mem_total_mb)} MB`;
      const mb = document.getElementById('memBar');
      mb.style.width = `${g.mem_pct || 0}%`;
      mb.style.background = colorByPct(g.mem_pct || 0, 82, 92);
      document.getElementById('gpuMemSub').textContent = `显存占比 ${g.mem_pct}% · 保持 < 90% 防溢出共享内存`;

      histUtil.push(util);
      histMem.push(g.mem_pct || 0);
      histTemp.push(temp);
      if (histUtil.length > MAX_POINTS) histUtil.shift();
      if (histMem.length > MAX_POINTS) histMem.shift();
      if (histTemp.length > MAX_POINTS) histTemp.shift();
      drawChart();
    } else {
      document.getElementById('gpuName').textContent = '非 NVIDIA 显卡或未检测到 nvidia-smi';
    }

    if (!initialized) {
      document.getElementById('inServer').value = w.server || '';
      document.getElementById('inBatch').value = w.batch_size ?? 16;
      document.getElementById('inSubBatch').value = w.gpu_sub_batch ?? 4;
      document.getElementById('inThrottle').value = w.throttle_ms ?? 0;
      document.getElementById('inTempLimit').value = w.temp_limit_c ?? 0;
      initialized = true;
    }
  } catch (e) {
    document.getElementById('stateBadge').textContent = '离线';
    document.getElementById('stateBadge').className = 'badge err';
  }
}

async function saveParams() {
  const payload = {
    server: (document.getElementById('inServer').value || '').trim(),
    batch_size: Number(document.getElementById('inBatch').value || 16),
    gpu_sub_batch: Number(document.getElementById('inSubBatch').value || 4),
    throttle_ms: Number(document.getElementById('inThrottle').value || 0),
    temp_limit_c: Number(document.getElementById('inTempLimit').value || 0),
  };
  await fetch('/api/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const t = document.getElementById('toast');
  t.textContent = '✓ 已保存到本地配置并立即生效';
  setTimeout(() => { t.textContent = ''; }, 2500);
  poll();
}

function applyPreset(b, sb, th, tl) {
  document.getElementById('inBatch').value = b;
  document.getElementById('inSubBatch').value = sb;
  document.getElementById('inThrottle').value = th;
  document.getElementById('inTempLimit').value = tl;
  saveParams();
}

async function togglePause() {
  await fetch('/api/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ paused: !currentPaused }),
  });
  poll();
}

poll();
setInterval(poll, 2000);
</script>
</body>
</html>
"""


def start_worker_web_server(
    state: dict[str, Any],
    lock: threading.Lock,
    host: str = "0.0.0.0",
    port: int = 8790,
    on_config_change: Any = None,
) -> ThreadingHTTPServer:
    """Start a lightweight background HTTP dashboard for live GPU monitoring & parameter tuning."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return  # Keep worker console clean

        def _send_json(self, obj: dict[str, Any], code: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/" or self.path.startswith("/?"):
                raw = HTML_PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            if self.path.startswith("/api/status"):
                gpu = query_nvidia_gpu_stats()
                with lock:
                    snap = dict(state)
                self._send_json({"worker": snap, "gpu": gpu, "ts": time.time()})
                return
            self._send_json({"error": "not found"}, 404)

        def do_POST(self) -> None:
            if self.path.startswith("/api/config"):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    patch = json.loads(body.decode("utf-8"))
                except Exception:
                    self._send_json({"error": "invalid json"}, 400)
                    return
                with lock:
                    if "server" in patch and str(patch["server"]).strip():
                        state["server"] = str(patch["server"]).strip()
                    if "batch_size" in patch:
                        state["batch_size"] = max(1, min(64, int(patch["batch_size"])))
                    if "gpu_sub_batch" in patch:
                        state["gpu_sub_batch"] = max(1, min(32, int(patch["gpu_sub_batch"])))
                    if "throttle_ms" in patch:
                        state["throttle_ms"] = max(0, min(5000, int(patch["throttle_ms"])))
                    if "temp_limit_c" in patch:
                        state["temp_limit_c"] = max(0, min(95, int(patch["temp_limit_c"])))
                    if "paused" in patch:
                        state["paused"] = bool(patch["paused"])
                    snap = dict(state)
                if callable(on_config_change):
                    try:
                        on_config_change(patch)
                    except Exception:
                        pass
                self._send_json({"ok": True, "worker": snap})
                return
            self._send_json({"error": "not found"}, 404)

    httpd = ThreadingHTTPServer((host, port), Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True, name="worker-web-ui")
    t.start()
    return httpd
