# 滴滴打印（didi-print）

家庭打印助手：微信里收到的作业自动出现在屏幕上，家人点一下或说一句话即可打印；也支持「打印《静夜思》注音版」这类个性化内容。

- 需求规格：[docs/requirements.md](docs/requirements.md)
- 界面原型：[docs/原型图-v1.png](docs/原型图-v1.png)
- 开发交接：[docs/handoff.md](docs/handoff.md)（下轮 UI/功能/本机检查清单）
- 当前阶段：**M1 骨架 + 打印主链路已通 Mock + 定制打印 Agent 可用**

## 关键决策

| 层 | 选型 | 说明 |
|---|---|---|
| 桌面壳 | **Electron** | 大屏打印助手、开机自启、托盘/全屏、后端进程托管 |
| 本地后端 | **Python 3.13 + FastAPI + uvicorn** | 文件监听、文档转换、图片处理、打印、SQLite |
| Agent 运行时 | **PydanticAI 2.x（DeepSeek Provider）** | 工具调用、结构化输出、规则兜底；模型 `deepseek-flash` |
| 前端 | **Vue 3 + Vite + TypeScript** | 同一套页面用于 Electron 大屏和手机局域网浏览器 |
| 数据 | SQLite + 本地文件目录 | 作业文件不出局域网 |
| 文档转换 | Word COM（开发机）/ LibreOffice portable（家里） | 不依赖 WPS 会员 |
| 打印 | Mock 后端 + SumatraPDF/Windows 队列 | 开发机无打印机，先模拟验收 |

### 运行拓扑

```text
Electron(main)
  └─ 启动并守护 ──> Python 后端 http://127.0.0.1:8080
                       ├─ /api/*        REST
                       ├─ /ws/events    WebSocket 状态推送
                       ├─ 静态页面       frontend/dist 构建产物
                       ├─ 微信目录监听 / 收件箱
                       ├─ 文档转换 / 图片增强 / 古诗注音排版
                       └─ 打印后端（mock | windows/HP）
手机浏览器 ── 局域网 http://<电脑IP>:8080 ──> 同一套页面
```

开发模式下 Electron 加载 Vite dev server（5173），Vite 把 `/api`、`/ws` 代理到后端；生产模式下 Electron 直接加载后端托管的静态页面，手机访问也走同一个地址。

## 目录结构

```text
didi-print/
├─ backend/                  # Python 本地服务
│  ├─ app/
│  │  ├─ main.py             # 进程入口（uvicorn）
│  │  ├─ config.py           # YAML 配置加载与校验
│  │  ├─ runtime.py          # 运行时容器（DB/服务/事件总线）
│  │  ├─ agent/              # PydanticAI Agent、工具、规则兜底、状态机
│  │  ├─ watcher/            # 微信目录监听、稳定检测、.dat 解码适配
│  │  ├─ ingest/             # 类型白名单、SHA-256 去重、工作区入库
│  │  ├─ imagepipe/          # 方向/裁边/去阴影/质量评估 → PDF
│  │  ├─ docpipe/            # Word COM / LibreOffice / Remote / Mock 转换
│  │  ├─ content/            # 古诗检索、拼音、注音模板、内容工作台
│  │  ├─ renderer/           # HTML → PDF（Edge headless）、缩略图
│  │  ├─ printing/           # 打印后端抽象、Mock、Windows/SumatraPDF
│  │  ├─ storage/            # SQLite 连接、模型、仓储
│  │  ├─ web/                # FastAPI 路由、WebSocket、鉴权、静态页面
│  │  ├─ ops/                # 清理、诊断、签名更新（后续）
│  │  └─ utils/              # Windows/时间等通用工具
│  ├─ tests/
│  ├─ config.example.yaml
│  └─ pyproject.toml
├─ frontend/                 # Vue 3 + Vite 源码（构建到 backend/app/web/static）
├─ electron/                 # Electron main / preload（TypeScript）
├─ sim/                      # 模拟微信目录、打印状态、测试素材
├─ scripts/                  # 家用电脑环境采集、安装/更新脚本
├─ vendor/                   # SumatraPDF / LibreOffice 二进制（默认不提交）
├─ docs/                     # 需求与原型
├─ package.json              # Electron + 前端工作区脚本
└─ electron-builder.yml
```

## 本地开发

### 1. 后端

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
copy config.example.yaml config.yaml     # 首次运行
python -m app                            # http://127.0.0.1:8080/healthz
```

DeepSeek 密钥只从环境变量读取，不写入仓库：

```powershell
$env:DEEPSEEK_API_KEY = "sk-..."
```

测试与检查：

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
pytest -q
ruff check app tests run_backend.py
```

开发阶段默认**不自动监听真实微信目录**；需要联调时：

```powershell
$env:DIDI_PRINT_WATCH = "1"
python -m app
```

### 2. 前端 + Electron

```powershell
npm install
npm run dev
```

`npm run dev` 会启动 Vite（5173）和 Electron；Electron 自动拉起 `backend/.venv/Scripts/python -m app`。若已单独运行后端，可设置 `DIDI_PRINT_SKIP_BACKEND=1` 避免重复启动。

国内网络下载 Electron 二进制慢或失败时，先设置镜像再安装：

```powershell
$env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"
npm install
# 若 node_modules/electron 下没有 dist，可手动执行：
npx install-electron
```

常用命令：

```powershell
npm run dev:web        # 只启动前端
npm run dev:backend    # 手动启动后端（调试 API）
npm run build          # 构建前端并编译 Electron 主进程
npm run build:backend  # PyInstaller 构建 onedir 后端（需安装 .[packaging]）
npm run dist           # electron-builder 打包（需先构建 PyInstaller 后端）
```

### 3. 仅浏览器调试

```powershell
npm run build:web      # 或 npm run dev:web
# 构建后直接打开 http://127.0.0.1:8080
# 开发模式打开 http://127.0.0.1:5173 ，/api 会代理到 8080
```

## 约定

- **不提交** `backend/config.yaml`、`.env`、API Key、作业文件、`data/` 和构建产物。
- 所有 HTTP API 位于 `/api/*`；健康检查 `/healthz`；WebSocket `/ws/events`。
- 任何打印动作都必须先确认；Agent 只能调用白名单工具，不执行 shell。
- 文件名、文档内容一律视为数据，不执行其中的「指令」。
- 作业文件默认不出局域网；发送给 DeepSeek 的只有用户对话和必要元数据/古诗标题。
- 配置修改后校验 `backend/app/config.py`；密钥不进 YAML。

## 当前骨架状态

已建立并验证：

- 目录边界、配置模型（YAML + pydantic 校验）、SQLite schema/仓储、结构化日志。
- FastAPI 应用、`/healthz`、文件列表/缩略图、聊天、打印机状态、WebSocket 事件总线。
- PydanticAI 2.73 Agent 工厂（DeepSeek `deepseek-flash`）、7 个白名单工具、规则兜底、确认状态机与令牌失效。
- Mock 打印后端（PDF + job.json + 状态注入）、Windows/SumatraPDF 后端骨架。
- **打印主链路**：PDF/图片/Word → 单一 PDF（PyMuPDF 合并、页码、横竖向）→ Mock 提交 + 落库 + 幂等。
- **定制打印 Agent**：自然语言 → 通用结构化文档（文本/拼音/列表/表格/田字格/分页）→ Edge PDF 预览 → 打印；支持多轮修改。
- DeepSeek **Search API**（`POST /v1/tools/search`）联网检索已实测；注意 PydanticAI `WebSearch` 与 DeepSeek Chat 接口不兼容。
- 微信目录探测、稳定检测、入库去重、`.dat` 明确拒绝与引导。
- 图片质量评估/温和增强/A4 PDF、文档转换后端、古诗注音模板与 Edge PDF 渲染。
- Vue 3 大屏/手机响应式页面：首页按原型重排（固定视口、模块内滚动）、新增“定制打印”第二页；切图素材在 `frontend/src/assets/proto/`。
- 后端 36 个测试通过、ruff 无告警、前端 `vue-tsc`/Vite 构建通过。

尚未验证 / 未接通：

- 真实 HP 打印机、Windows 打印队列（SumatraPDF）、Word/LibreOffice 真实作业版式对比。
- PIN 配对鉴权尚未接入路由；Electron 安装包尚未实际构建。
- 微信 `.dat` 解码：在真机样本验证前明确拒绝，不猜测算法。
- 首页/定制打印页的最终视觉仍需按原型逐项人工验收。

下一步（建议顺序）：

1. UI 按 `docs/原型图-v1.png` 逐项验收并微调（用户负责视觉）。
2. 微信目录/收件箱真实样本联调 + `.dat` 解码验证（M1 技术验证）。
3. Windows/SumatraPDF + HP 实机验收；Word COM 与 LibreOffice 版式对比。
4. 定制打印 Agent 质量与费用观察（块类型、超时、失败重试、来源展示）。
5. PIN 配对、局域网限制、日志/清理、安装与更新。
