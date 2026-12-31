#!/usr/bin/env python3
"""
AnimeMediaTagger LAN GPU Worker Client
Run on any Windows/Linux PC with a GPU on your LAN to accelerate tagging for your TrueNAS Master!
No SMB mount needed — pulls compact resized JPEGs over HTTP and returns tags + embeddings.
Supports both local CLI throttling and live remote pause/throttle controls from the Web UI.
"""
from __future__ import annotations

import argparse
import base64
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import io
import json
import queue
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

import httpx
from PIL import Image

from inference_engine import WorkerInferenceEngine
from web_ui import query_nvidia_gpu_stats, start_worker_web_server

CONFIG_PATH = Path(__file__).resolve().parent / "worker_config.json"


def normalize_server_url(raw: str) -> str:
    s = (raw or "").strip().rstrip("/")
    if not s:
        return "http://127.0.0.1:8788"
    if "://" not in s:
        s = f"http://{s}"
    parsed = urlparse(s)
    if parsed.port is None and parsed.scheme == "http" and parsed.hostname:
        return f"http://{parsed.hostname}:8788{parsed.path}".rstrip("/")
    return s


def load_local_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception as exc:
            print(f"[Worker] 读取本地配置失败 ({exc})，将使用默认值")
    return {}


def save_local_config(state: dict) -> None:
    try:
        payload = {
            "server": state.get("server", "http://127.0.0.1:8788"),
            "batch_size": int(state.get("batch_size", 16)),
            "gpu_sub_batch": int(state.get("gpu_sub_batch", 4)),
            "throttle_ms": int(state.get("throttle_ms", 0)),
            "temp_limit_c": int(state.get("temp_limit_c", 0)),
        }
        CONFIG_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        print(f"[Worker] 保存本地配置失败: {exc}")


def detect_gpu_name() -> str:
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip().splitlines()[0]
    except Exception:
        pass
    return "Generic GPU / DirectML / CPU"


def decode_frames(frames_b64: list[str]) -> list[Image.Image]:
    imgs: list[Image.Image] = []
    for b64 in frames_b64:
        raw = base64.b64decode(b64)
        with Image.open(io.BytesIO(raw)) as im:
            imgs.append(im.convert("RGB"))
    return imgs


def main() -> None:
    saved_cfg = load_local_config()
    parser = argparse.ArgumentParser(description="AnimeMediaTagger LAN GPU Worker")
    parser.add_argument("--server", default=None, help="TrueNAS Master IP or URL, e.g. 192.168.0.60 or http://192.168.1.5:8788")
    parser.add_argument("--name", default=socket.gethostname(), help="Display name in Web UI")
    parser.add_argument("--worker-id", default=f"gpu-{socket.gethostname().lower()}-{uuid.getnode() & 0xffff:x}")
    parser.add_argument("--device", default="auto", choices=["auto", "cuda", "directml", "cpu"])
    parser.add_argument("--batch-size", type=int, default=None, help="Max images pulled per batch")
    parser.add_argument("--gpu-sub-batch", type=int, default=None, help="Max frames fed into GPU at once (4 for 6GB VRAM, 8-16 for 12GB+)")
    parser.add_argument("--throttle-ms", type=int, default=None, help="Sleep ms between tasks to limit GPU usage (e.g. 200)")
    parser.add_argument("--temp-limit", type=int, default=None, help="Auto-cooldown GPU temperature threshold in C (0=off)")
    parser.add_argument("--gpu-mem-limit-mb", type=int, default=0, help="CUDA VRAM cap in MB (0 = unlimited)")
    parser.add_argument("--models-dir", default=str(Path(__file__).resolve().parent / "models"))
    parser.add_argument("--hf-endpoint", default="https://hf-mirror.com")
    parser.add_argument("--web-port", type=int, default=8790, help="Local Web dashboard port (0 to disable)")
    args = parser.parse_args()

    raw_server = args.server if args.server is not None else saved_cfg.get("server", "192.168.1.100:8788")
    server = normalize_server_url(raw_server)
    init_batch = max(1, int(args.batch_size if args.batch_size is not None else saved_cfg.get("batch_size", 16)))
    init_sub_batch = max(1, int(args.gpu_sub_batch if args.gpu_sub_batch is not None else saved_cfg.get("gpu_sub_batch", 4)))
    init_throttle = max(0, int(args.throttle_ms if args.throttle_ms is not None else saved_cfg.get("throttle_ms", 0)))
    init_temp_limit = max(0, int(args.temp_limit if args.temp_limit is not None else saved_cfg.get("temp_limit_c", 0)))

    engine = WorkerInferenceEngine(
        models_dir=args.models_dir,
        device=args.device,
        gpu_mem_limit_mb=args.gpu_mem_limit_mb,
        hf_endpoint=args.hf_endpoint,
    )
    _, detected_device = engine.select_providers()
    gpu_name = detect_gpu_name()

    print("============================================================")
    print(f" AnimeMediaTagger 局域网 GPU 加速节点")
    print(f" 主节点: {server}")
    print(f" 节点名: {args.name} ({args.worker_id})")
    print(f" 设备:   {detected_device} | {gpu_name}")
    print(f" 限流:   batch={init_batch}, gpu_sub_batch={init_sub_batch}, throttle={init_throttle}ms, temp_limit={init_temp_limit}C")
    print(f" 配置文件: {CONFIG_PATH}")
    if args.web_port > 0:
        print(f" 监控台: http://127.0.0.1:{args.web_port}  (可直接在网页修改主节点 IP 与参数)")
    print("============================================================")

    state_lock = threading.Lock()
    web_state = {
        "server": server,
        "name": args.name,
        "worker_id": args.worker_id,
        "device": detected_device,
        "gpu_name": gpu_name,
        "state": "connecting",
        "paused": False,
        "thermal_throttling": False,
        "batch_size": init_batch,
        "gpu_sub_batch": init_sub_batch,
        "throttle_ms": init_throttle,
        "temp_limit_c": init_temp_limit,
        "speed_ips": 0.0,
        "processed_total": 0,
        "last_model": "",
        "last_batch_sec": 0.0,
    }
    save_local_config(web_state)

    def _get_server() -> str:
        with state_lock:
            return str(web_state["server"])

    def _register_once(http_client: httpx.Client) -> dict | None:
        cur_srv = _get_server()
        with state_lock:
            cur_b = int(web_state["batch_size"])
            cur_th = int(web_state["throttle_ms"])
        r = http_client.post(
            f"{cur_srv}/api/workers/register",
            json={
                "worker_id": args.worker_id,
                "name": args.name,
                "hostname": socket.gethostname(),
                "device_type": detected_device,
                "gpu_name": gpu_name,
                "max_batch_size": cur_b,
                "throttle_ms": cur_th,
                "max_concurrency": 1,
            },
        )
        r.raise_for_status()
        return r.json().get("control") or {}

    def _push_local_config_to_master(patch: dict) -> None:
        """Persist to worker_config.json and push changes to NAS Master immediately."""
        with state_lock:
            if "server" in patch and str(patch["server"]).strip():
                web_state["server"] = normalize_server_url(str(patch["server"]))
            snap = dict(web_state)
        save_local_config(snap)

        cur_srv = snap["server"]
        if "server" in patch:
            print(f"[Worker] 主节点地址已更新为: {cur_srv}，正在重新注册...")
            try:
                with httpx.Client(timeout=10.0, trust_env=False) as c:
                    _register_once(c)
                    print(f"[Worker] 已成功连接到新主节点: {cur_srv}")
            except Exception as exc:
                print(f"[Worker] 连接新主节点失败 ({exc})，将在后台自动重试")
            return

        body: dict = {}
        if "batch_size" in patch:
            body["max_batch_size"] = max(1, min(64, int(patch["batch_size"])))
        if "throttle_ms" in patch:
            body["throttle_ms"] = max(0, min(5000, int(patch["throttle_ms"])))
        if "paused" in patch:
            body["paused"] = bool(patch["paused"])
        if not body:
            return
        try:
            with httpx.Client(timeout=10.0, trust_env=False) as c:
                c.patch(f"{cur_srv}/api/workers/{args.worker_id}/control", json=body)
        except Exception as exc:
            print(f"[Worker] 同步参数到主节点失败: {exc}")

    if args.web_port > 0:
        try:
            start_worker_web_server(
                web_state,
                state_lock,
                host="0.0.0.0",
                port=args.web_port,
                on_config_change=_push_local_config_to_master,
            )
        except OSError as exc:
            print(f"[Worker] 监控台端口 {args.web_port} 占用 ({exc})，已跳过 Web 监控台")

    # trust_env=False: never route LAN 192.168.x.x requests through Windows Clash/v2ray system proxy!
    # max_keepalive_connections=0: avoid stale half-closed Uvicorn 5s keep-alive sockets ("Server disconnected without sending a response")
    _lan_limits = httpx.Limits(max_keepalive_connections=0, max_connections=10)
    client = httpx.Client(timeout=120.0, trust_env=False, limits=_lan_limits)

    # Register loop until master is reachable (always reads live web_state["server"] so Web UI IP edits take effect!)
    control = {
        "paused": False,
        "max_batch_size": init_batch,
        "throttle_ms": init_throttle,
        "max_concurrency": 1,
    }
    while True:
        try:
            remote_ctrl = _register_once(client)
            if remote_ctrl:
                control.update(remote_ctrl)
            print(f"[Worker] 已成功注册到主节点 ({_get_server()})，开始监听任务队列...")
            break
        except Exception as exc:
            print(f"[Worker] 连接主节点 {_get_server()} 失败 ({exc})，5 秒后重试（可在监控台修改主节点 IP）...")
            time.sleep(5)

    # Dual-thread async prefetch + async submit pipeline so GPU never sits idle waiting for network I/O!
    stop_event = threading.Event()
    prefetch_q: queue.Queue = queue.Queue(maxsize=1)
    submit_q: queue.Queue = queue.Queue(maxsize=4)

    def _prefetch_loop() -> None:
        pull_client = httpx.Client(timeout=120.0, trust_env=False, limits=_lan_limits)
        try:
            while not stop_event.is_set():
                with state_lock:
                    local_paused = bool(web_state["paused"])
                    cur_batch_sz = int(web_state["batch_size"])
                if control.get("paused") or local_paused:
                    time.sleep(0.8)
                    continue
                if prefetch_q.full():
                    time.sleep(0.05)
                    continue
                try:
                    pull_resp = pull_client.post(
                        f"{_get_server()}/api/workers/pull",
                        json={"worker_id": args.worker_id, "batch_size": cur_batch_sz},
                    )
                    if pull_resp.status_code != 200:
                        time.sleep(2.0)
                        continue
                    payload = pull_resp.json()
                    tasks = payload.get("tasks") or []
                    if not tasks:
                        time.sleep(1.5)
                        continue

                    def _dec(task: dict):
                        try:
                            return task, decode_frames(task["frames_b64"]), None
                        except Exception as exc:
                            return task, None, str(exc)

                    with ThreadPoolExecutor(max_workers=min(6, max(1, len(tasks)))) as pool:
                        decoded = list(pool.map(_dec, tasks))

                    remote_throttle = int(payload.get("throttle_ms") or control.get("throttle_ms") or 0)
                    prefetch_q.put((decoded, remote_throttle))
                except Exception as exc:
                    print(f"[Worker] 预取任务异常: {exc}")
                    time.sleep(2.0)
        finally:
            pull_client.close()

    def _submit_loop() -> None:
        sub_client = httpx.Client(timeout=120.0, trust_env=False, limits=_lan_limits)
        try:
            while not stop_event.is_set() or not submit_q.empty():
                try:
                    results = submit_q.get(timeout=0.5)
                except queue.Empty:
                    continue
                for attempt in range(3):
                    try:
                        sub = sub_client.post(
                            f"{_get_server()}/api/workers/submit",
                            json={"worker_id": args.worker_id, "results": results},
                        )
                        sub.raise_for_status()
                        break
                    except Exception as exc:
                        if attempt < 2:
                            time.sleep(1.0)
                        else:
                            print(f"[Worker] 异步提交结果失败(已重试3次): {exc}")
        finally:
            sub_client.close()

    t_pre = threading.Thread(target=_prefetch_loop, daemon=True, name="worker-prefetch")
    t_sub = threading.Thread(target=_submit_loop, daemon=True, name="worker-submit")
    t_pre.start()
    t_sub.start()

    last_hb = time.monotonic()
    recent_speed = 0.0

    try:
        while True:
            now = time.monotonic()
            if now - last_hb >= 10.0:
                try:
                    hb = client.post(
                        f"{_get_server()}/api/workers/heartbeat",
                        json={
                            "worker_id": args.worker_id,
                            "current_speed_ips": recent_speed,
                            "processed_delta": 0,
                        },
                    )
                    if hb.status_code == 200:
                        remote_ctrl = hb.json().get("control") or {}
                        control.update(remote_ctrl)
                        # Sync remote NAS Web UI changes back into Worker local Web UI
                        with state_lock:
                            if "max_batch_size" in remote_ctrl and remote_ctrl["max_batch_size"]:
                                web_state["batch_size"] = int(remote_ctrl["max_batch_size"])
                            if "throttle_ms" in remote_ctrl and remote_ctrl["throttle_ms"] is not None:
                                web_state["throttle_ms"] = int(remote_ctrl["throttle_ms"])
                            if "paused" in remote_ctrl:
                                web_state["paused"] = bool(remote_ctrl["paused"])
                except Exception as exc:
                    print(f"[Worker] 心跳失败: {exc}")
                last_hb = now

            with state_lock:
                local_paused = bool(web_state["paused"])
                cur_sub_batch = int(web_state["gpu_sub_batch"])
                cur_throttle = int(web_state["throttle_ms"])
                cur_temp_limit = int(web_state["temp_limit_c"])

            if control.get("paused") or local_paused:
                with state_lock:
                    web_state["state"] = "paused"
                    web_state["speed_ips"] = 0.0
                time.sleep(1.0)
                continue

            if cur_temp_limit > 0:
                gstat = query_nvidia_gpu_stats()
                if gstat.get("available") and (gstat.get("temp_c") or 0) >= cur_temp_limit:
                    with state_lock:
                        web_state["thermal_throttling"] = True
                    time.sleep(3.0)
                    continue
                with state_lock:
                    web_state["thermal_throttling"] = False

            try:
                decoded, remote_throttle = prefetch_q.get(timeout=1.0)
            except queue.Empty:
                recent_speed = 0.0
                with state_lock:
                    web_state["state"] = "idle"
                    web_state["speed_ips"] = 0.0
                continue

            throttle_ms = max(cur_throttle, remote_throttle)
            with state_lock:
                web_state["state"] = "running"

            t0 = time.monotonic()
            results = []

            by_model: dict[tuple[str, str], list[tuple[dict, list[Image.Image]]]] = defaultdict(list)
            for task, imgs, err in decoded:
                ttype = task.get("task_type") or "full_infer"
                mid = task.get("model_id") or ("ai-anime-detector-vit" if ttype == "ai_detect" else "wd-vit-tagger-v3")
                if err or not imgs:
                    results.append(
                        {
                            "task_id": task["task_id"],
                            "content_hash": task["content_hash"],
                            "model_id": mid,
                            "error": err or "empty frames",
                        }
                    )
                else:
                    by_model[(ttype, mid)].append((task, imgs))

            for (ttype, mid), group in by_model.items():
                if ttype == "ocr":
                    try:
                        texts = engine.infer_ocr_batch([imgs for _, imgs in group])
                        for (task, _), txt in zip(group, texts):
                            results.append(
                                {
                                    "task_id": task["task_id"],
                                    "content_hash": task["content_hash"],
                                    "model_id": mid,
                                    "ocr_text": txt,
                                }
                            )
                    except Exception as exc:
                        print(f"[Worker] 批量 OCR 识字失败: {exc}")
                        for task, _ in group:
                            results.append(
                                {
                                    "task_id": task["task_id"],
                                    "content_hash": task["content_hash"],
                                    "model_id": mid,
                                    "error": str(exc),
                                }
                            )
                    continue

                if ttype == "ai_detect":
                    try:
                        scores = engine.infer_ai_score_batch(
                            [imgs for _, imgs in group],
                            model_id=mid,
                            max_gpu_sub_batch=max(1, cur_sub_batch),
                        )
                        for (task, _), sc in zip(group, scores):
                            results.append(
                                {
                                    "task_id": task["task_id"],
                                    "content_hash": task["content_hash"],
                                    "model_id": mid,
                                    "ai_score": sc,
                                }
                            )
                    except Exception as exc:
                        print(f"[Worker] 批量 AI 鉴图失败 ({mid}): {exc}")
                        for task, _ in group:
                            results.append(
                                {
                                    "task_id": task["task_id"],
                                    "content_hash": task["content_hash"],
                                    "model_id": mid,
                                    "error": str(exc),
                                }
                            )
                    continue

                try:
                    outs = engine.infer_batch(
                        [imgs for _, imgs in group],
                        model_id=mid,
                        max_gpu_sub_batch=max(1, cur_sub_batch),
                    )
                    for (task, _), out in zip(group, outs):
                        results.append(
                            {
                                "task_id": task["task_id"],
                                "content_hash": task["content_hash"],
                                "model_id": out["model_id"],
                                "tags": out["tags"],
                                "rating": out["rating"],
                                "nsfw_score": out["nsfw_score"],
                                "embedding": out["embedding"],
                                "embedding_model": out["embedding_model"],
                            }
                        )
                except Exception as exc:
                    print(f"[Worker] 批量推理回退逐张 ({mid}): {exc}")
                    for task, imgs in group:
                        try:
                            out = engine.infer_frames(imgs, model_id=mid)
                            results.append(
                                {
                                    "task_id": task["task_id"],
                                    "content_hash": task["content_hash"],
                                    "model_id": out["model_id"],
                                    "tags": out["tags"],
                                    "rating": out["rating"],
                                    "nsfw_score": out["nsfw_score"],
                                    "embedding": out["embedding"],
                                    "embedding_model": out["embedding_model"],
                                }
                            )
                        except Exception as item_exc:
                            print(f"[Worker] 推理失败 task={task['task_id']}: {item_exc}")
                            results.append(
                                {
                                    "task_id": task["task_id"],
                                    "content_hash": task["content_hash"],
                                    "model_id": mid,
                                    "error": str(item_exc),
                                }
                            )

            if throttle_ms > 0:
                time.sleep((throttle_ms * len(results)) / 1000.0)

            elapsed = max(0.01, time.monotonic() - t0)
            recent_speed = len(results) / elapsed
            with state_lock:
                web_state["speed_ips"] = round(recent_speed, 2)
                web_state["processed_total"] += len(results)
                web_state["last_batch_sec"] = round(elapsed, 2)
                if by_model:
                    first_ttype, first_mid = next(iter(by_model.keys()))
                    if first_ttype == "ocr":
                        web_state["last_model"] = f"OCR 识字 ({first_mid})"
                    elif first_ttype == "ai_detect":
                        web_state["last_model"] = f"AI 鉴图 ({first_mid})"
                    else:
                        web_state["last_model"] = first_mid

            submit_q.put(results)
            print(
                f"[Worker] 完成 {len(results)} 张 | 速度 {recent_speed:.2f} 张/秒 | 限流延迟 {throttle_ms}ms"
            )

    except KeyboardInterrupt:
        print("\n[Worker] 正在等待最后一批结果提交并安全退出...")
    finally:
        stop_event.set()
        t_sub.join(timeout=5.0)
        client.close()


if __name__ == "__main__":
    main()
