# AnimeMediaTagger

面向 **TrueNAS SCALE / NAS Docker** 打造的二次元媒体库 AI 打标、视觉查重、以图搜图、素材分类整理与独立表情包 OCR 检索套件。  
**完全不破坏原有目录结构**，支持 **20 万+ 级图片 / GIF / MMD 视频**，原生支持 **BLAKE3 内容寻址防重跑**、**局域网独显 PC 协同 GPU 加速** 与 **TrueNAS 外接 NTFS 硬盘笼一键挂载**。

---

## 核心特性

### 1. 四槽位并行 AI 模型流水线（支持一键下载与热切换）
- **槽位 ① 主力打标模型（Tagger）**：
  - `Camie Tagger v2`（**70,527 词表**，数据集约至 2025 年中，覆盖大量新二游角色 / 作品 / 画师，原生支持分级）
  - `PixAI Tagger v0.9`（**13,461 词表**，数据集约至 2025 年中，专攻现代二游角色并自动映射作品 IP）
  - `WD14 v3` 系列（`ViT` / `SwinV2` / `EVA02-Large`，数据集约至 2024 初，通用属性与 NSFW 分级极稳）
  - 支持换新模型后对全库或指定目录**交叉验证融合**或**覆盖旧 AI 标（永久保留手动锁定标签）**
- **槽位 ② 视觉向量模型（Embedder）**：
  - `DINOv2-Small (ONNX)` / `内置零均值边缘+结构特征 v2`：支持**线稿 ↔ 半成品 ↔ 成品**跨阶段查重与以图搜图
- **槽位 ③ 双层 AI 生成图鉴图（AI Detector）**：
  - 元数据零算力解析（SD / NovelAI / ComfyUI PNG Info / EXIF / XMP）+ `AI-Anime-Detector ViT` 视觉鉴图，专抓被 Pixiv 抹除元数据的漏网 AI 图
- **槽位 ④ 自定义 OC / 新角色 1 秒训练小模型**：
  - 手动标注 5~20 张画师 OC 或新角色即可 1 秒训练轻量分类头，支持**批量禁用（3× 权重纠错负样本）**、**含 AI 标滚雪球重训**与**毫秒级扫全库补标**

### 2. 高效图库浏览与整理体验
- **中英文智能检索**：内置 42,512 条 Danbooru 中文词典，支持空格 `AND`、`-tag` 排除、`a|b` 或条件、分级/AI 率/三次元实拍/未打标过滤
- **手动打标增强**：支持 **自建标签 → 模型词表 → 内置词典** 三级优先级联想、**Shift 区间连选**、批量写入锁定标签与批量禁用
- **Duplicate Cleaner Pro 5 风格查重与目录树**：
  - 查重支持网格/列表/详情视图、大图上下键快速找茬 + **AI 差异热点图**、**快速选择助手**、两张相似图原子**互换文件名**
  - 扫描位置支持**左右分栏常驻目录树直选**，一键包含/排除子目录
- **镜像路径整理转移**：按目录/NSFW/AI 率/三次元筛选预览，一键镜像路径转移（如 `/图片/二次元/pixiv → /学习资料/二次元/pixiv`）并支持批次撤销
- **4K60 视频流畅播放**：1 MB 大块 HTTP Range 直出 + GPU/核显实时 1080p/720p 硬转码流畅预览（支持硬转跳点）
- **独立隔离表情包前端（`frontend-meme`）**：与主图库彻底隔离（搜索、以图找表情、表情查重、目录与 RapidOCR 识字全独立），共用同一个管理员账号，支持 `Ctrl+V` 贴图找表情和一键复制 PNG 发 QQ/微信/TG

### 3. 硬件与存储友好设计
- **BLAKE3 内容寻址**：外接 NTFS 硬盘拔掉自动隐藏并保护历史缓存，未来迁移到 ZFS 池秒认复用不重跑；支持 30 天孤立缓存自动回收
- **局域网 GPU 加速节点（`worker/`）**：无需挂 SMB，任意 Windows/Linux 独显 PC 运行 Worker 即可通过 HTTP 帮 NAS 并行批量 GPU 打标，支持网页端实时限流/暂停
- **安全权限**：单次浏览器会话管理员登录 + **Windows Hello** 一键解锁，未登录为只读访客模式

---

## 目录结构说明（每个部分是做什么的）

```text
AnimeMediaTagger/
├── backend/                     # FastAPI 后端 + SQLAlchemy + ONNX Runtime + RapidOCR + FFmpeg
│   ├── app/                     # 后端业务源码（热挂载到容器 /app/app，更新代码无需重建镜像）
│   ├── static/                  # 已编译的主站前端静态文件（Vue 3 构建产物）
│   ├── data/                    # 本地运行数据目录（已 gitignore，不上传仓库）
│   │   ├── models/              # 下载的 ONNX 模型权重（自动识别已存在模型免重下）
│   │   └── cache/               # WebP 缩略图与本地向量缓存
│   ├── Dockerfile               # Linux 容器构建文件（支持 cpu / openvino / cuda 三种后端）
│   ├── requirements.txt         # Python 依赖清单
│   └── start_local.bat          # Windows 本地一键测试启动脚本
├── frontend/                    # 主站前端源码（Vue 3 + TypeScript + Vite + Tailwind CSS）
├── frontend-meme/               # 独立表情包前端（NekoMeme，端口 8789）
│   ├── dist/                    # 已编译的表情包前端静态文件
│   └── start_meme_local.bat     # Windows 本地表情包前端启动脚本
├── worker/                      # 局域网 GPU 加速节点客户端（跑在任意独显 PC 上）
│   ├── worker.py                # Worker 主程序（拉取任务、GPU 批量推理、提交结果）
│   ├── inference_engine.py      # 多模型 GPU 批量推理引擎
│   └── start_worker.bat         # Windows Worker 一键启动脚本
├── deploy/                      # 部署配置文件
│   ├── truenas-apps-compose.yml # TrueNAS SCALE 「Apps -> Install via YAML」空白模板
│   └── meme-nginx.conf          # 表情包前端 Nginx 反代配置
├── docker-compose.yml           # 通用 Docker Compose 配置（配合 .env 使用）
└── .env.example                 # 环境变量模板
```

---

## 配置详解（部署前需要改什么？）

### 1. 必改项一览（以 `deploy/truenas-apps-compose.yml` 为例）

| 配置项 | 所在位置 | 说明与修改建议 |
|---|---|---|
| `/mnt/your_ssd_pool/AnimeMediaTagger` | `volumes` 与 `build.context` | 全局替换为你把本项目放到 NAS SSD 上的**实际绝对路径**（如 `/mnt/ssd/AnimeMediaTagger`） |
| `POSTGRES_PASSWORD` & `DATABASE_URL` 中的密码 | `postgres` 与 `master` | **两处必须完全一致**，建议纯字母+数字（避免 `@`、`#`、`:`、`/` 截断 URL） |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | `master.environment` | 管理员登录账密（主站与表情包前端共用）；留空密码则关闭登录验证 |
| `ORT_BACKEND` | `master.build.args` | 容器内 ONNX 后端：`cpu`（通用）、`openvino`（Intel CPU AVX2 提速 1.5~2 倍）、`cuda`（NAS 插有 NVIDIA 独显） |
| `LOCAL_CPU_THREADS` | `master.environment` | NAS 本机推理默认 CPU 线程数（建议设为**物理核心数**，如 6 核 CPU 填 `6`，网页里也可随时改） |
| `devices: - /dev/dri:/dev/dri` | `master.devices` | Intel 核显直通，用于 FFmpeg VA-API 视频硬解/硬转码；若主板无核显请删除这两行 |
| `HF_ENDPOINT` | `master.environment` | HuggingFace 模型下载源，默认 `https://hf-mirror.com`（国内直连） |
| `BROWSE_ROOT` | `master.environment` | 网页目录树默认起始浏览根路径，TrueNAS 保持 `/mnt` |

### 2. 两种网络模式选择
- **模式 A：默认端口映射（推荐新手，模板默认已配好）**
  - 主站访问：`http://<NAS_IP>:8788`
  - 表情包站访问：`http://<NAS_IP>:8789`
- **模式 B：独立局域网 IP（Macvlan）**
  - 若你的 TrueNAS 已建好 `macvlan` 网络，按 `deploy/truenas-apps-compose.yml` 里的注释：删掉 `master` 和 `meme-web` 的 `ports:`，取消 `networks` 下方的 Macvlan 注释，并给内部网 `amt-internal` 加上 `internal: true`（保证外网流量只走 Macvlan 网关，Postgres 与 Qdrant 留在私有内网不占局域网 IP）。

---

## 快速部署指南

### 方式一：TrueNAS SCALE 24.10+ / 27.0.0（Apps → Install via YAML，推荐）

1. **上传项目到 TrueNAS SSD 池**（例如 `/mnt/your_ssd_pool/AnimeMediaTagger`，上传时可跳过本地 `.venv` 和 `node_modules`）。
2. **在 TrueNAS Shell 创建持久化空目录**：
   ```bash
   mkdir -p /mnt/your_ssd_pool/AnimeMediaTagger/truenas_data/{qdrant,app,cache}
   ```
   > 说明：PostgreSQL 已默认使用 Docker 原生命名卷 `amt_postgres_data`，自动规避 TrueNAS SMB 数据集 ACL 权限冲突。
3. **修改模板**：打开 `deploy/truenas-apps-compose.yml`，替换路径与密码。
4. **粘贴安装**：打开 TrueNAS 网页 **Apps → Discover Apps → Install via YAML**，填写应用名（如 `anime-media-tagger`），粘贴 YAML 点保存。首次构建约需 3~8 分钟。
5. **后续热更新代码**：覆盖 `backend/app`、`backend/static` 或 `frontend-meme/dist` 后直接 Restart 容器即可，无需重新构建镜像。

### 方式二：通用 Linux Docker Compose
```bash
cp .env.example .env
# 编辑 .env 修改路径与密码
docker compose up -d --build
```

### 方式三：Windows 本地直接运行测试（无需 Docker）
1. 安装 Python 3.11+（建议安装 FFmpeg 并加入 PATH）。
2. 双击 `backend/start_local.bat` 启动主服务（`http://127.0.0.1:8788`）；如需启用 Windows 独显/核显加速，可运行 `backend/switch_gpu.bat`。
3. 如需同时测试独立表情包前端，双击 `frontend-meme/start_meme_local.bat`（`http://127.0.0.1:8789`）。

---

## 局域网 GPU 加速节点（借用独显 PC 帮 NAS 跑图）

在局域网内任意一台带独显（NVIDIA CUDA / AMD / Intel DirectML）的 Windows 或 Linux 电脑上：
1. 安装 `worker/requirements.txt` 中的依赖（若本机已跑过 `backend/start_local.bat`，`start_worker.bat` 会自动复用 `backend/.venv` 与 `backend/data/models`）。
2. 双击 `worker/start_worker.bat`（或运行 `python worker/worker.py --server http://<NAS主站IP>:8788 --batch-size 16`）。
3. 即可在 NAS 网页 **「任务与 GPU 节点」** 实时看到该 GPU 节点上线，并远程调整批量大小、限流休眠或一键暂停。

---

## 20 万张图库 SSD 空间参考
原图与视频保留在机械硬盘存储池，仅将程序、数据库、向量库、模型权重与 WebP 缩略图缓存放在 SSD 上：
- WebP 缩略图缓存（~23 KB/张）：约 **4.5 GB**
- PostgreSQL 数据库 + Qdrant 向量索引：约 **6 ~ 15 GB**
- AI 模型权重 + Docker 镜像：约 **10 ~ 16 GB**
- **合计约 22 ~ 35 GB**，一块 **256 GB SSD** 非常宽裕。
