# AnimeMediaTagger 局域网 GPU 加速节点

在局域网内任意一台带独显的 Windows/Linux 电脑上运行，无需挂载 SMB，直接通过内网拉取小图推理并回传给 TrueNAS 主节点。

## 安装依赖（Windows 推荐 DirectML，无需折腾 CUDA）

```powershell
cd worker
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
```

> 如果你是 NVIDIA 独显且已安装 CUDA 12，可将 `onnxruntime-directml` 替换为 `onnxruntime-gpu` 以获得最高性能。

## 启动方式

双击 `start_worker.bat`，或命令行运行：

```powershell
python worker.py --server http://<你的TrueNAS_IP>:8765 --batch-size 8 --throttle-ms 0
```

- `--throttle-ms 200`：每张图之间休眠 200ms，边打游戏/办公边挂机不卡顿。
- `--gpu-mem-limit-mb 4096`：限制显存上限（CUDA 模式生效）。
- 启动后也可直接在 TrueNAS 网页的 **任务与节点** 页面实时点击**暂停/恢复**或在线修改限流参数！
