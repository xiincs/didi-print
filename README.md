# 滴滴打印（didi-print）

家庭打印助手：微信里收到的作业自动出现在屏幕上，家人点一下或说一句话即可打印；也支持「打印《静夜思》注音版」这类个性化内容。

- 需求规格：[docs/requirements.md](docs/requirements.md)
- 界面原型：[docs/原型图-v1.png](docs/原型图-v1.png)
- 开发交接：[docs/handoff.md](docs/handoff.md)（下轮 UI/功能/本机检查清单）
- 当前阶段：**M1 骨架 + 打印主链路已通 Mock + 定制打印 Agent 可用 + 图片 AI 判断/整理 + 文件传输助手纯文本获取**

## 关键决策

| 层 | 选型 | 说明 |
|---|---|---|
| 桌面壳 | **Electron** | 大屏打印助手、开机自启、托盘/全屏、后端进程托管 |
| 本地后端 | **Python 3.13 + FastAPI + uvicorn** | 文件监听、文档转换、图片处理、打印、SQLite |
| Agent 运行时 | **PydanticAI 2.x（DeepSeek Provider）** | 工具调用、结构化输出、规则兜底；模型 `deepseek-flash` |
| 前端 | **Vue 3 + Vite + TypeScript** | 同一套页面用于 Electron 大屏和手机局域网浏览器 |
| 数据 | SQLite + 本地文件目录 | 作业文件不出局域网 |
| 文档转换 | Word COM（开发机）/ LibreOffice portable（家里） | 不依赖 WPS 会员 |
| 图片整理 | **DeepSeek 视觉 Agent + 本地确定性渲染** | 所有图片先由 Agent 判断；学习内容由 Agent 调工具旋转/裁剪/拆 1~4 页/调对比度锐度；白底黑字数字图不优化；非学习内容默认收起。原图会发给 DeepSeek（可配置关闭） |
| 打印 | Mock 后端 + SumatraPDF/Windows 队列 | 开发机已接 HP LaserJet M1005，真机链路已验证 |

### 运行拓扑

```text
Electron(main)
  └─ 启动并守护 ──> Python 后端 http://127.0.0.1:8080
                       ├─ /api/*        REST
                       ├─ /ws/events    WebSocket 状态推送
                       ├─ 静态页面       frontend/dist 构建产物
                       ├─ 微信目录监听 / 收件箱
                       ├─ 文档转换 / 图片 AI 判断与整理 / 古诗注音排版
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
│  │  ├─ desktop/            # 用户主动触发的只读桌面自动化（文件传输助手）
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

本机已接 HP LaserJet M1005 时，`backend/config.yaml` 的最小改动：

```yaml
print:
  backend: windows
  printer_name: "HP LaserJet M1005"       # 不要留空：系统默认可能是 Microsoft Print to PDF
  sumatra_path: "../vendor/SumatraPDF/SumatraPDF.exe"
```

SumatraPDF 3.6.1 便携版解压到 `vendor/SumatraPDF/`（该目录默认不提交 Git）。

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
npm run dist           # 前端 + Electron + PyInstaller + NSIS 安装包
```

### 3. 打包 Windows 安装包

首次打包先安装 PyInstaller：

```powershell
cd backend
.\.venv\Scripts\python -m pip install -e ".[packaging]"
cd ..
```

然后一条命令完成全部产物：

```powershell
npm run dist
```

产物：

- `release\滴滴打印-0.1.4-x64.exe`：NSIS 安装包（当前未签名，首次运行可能触发 SmartScreen 提示）
- `release\win-unpacked\滴滴打印.exe`：免安装版；双击后 Electron 自动启动内置后端并打开界面
- `release\win-unpacked\resources\backend\didi-print-backend.exe`：PyInstaller onedir 后端

打包后的启动关系：

```text
双击 滴滴打印.exe
  └─ Electron 主进程
       ├─ 启动 resources\backend\didi-print-backend.exe（端口 8080）
       ├─ 等待 /healthz 就绪
       └─ 打开 http://127.0.0.1:8080/（前端静态文件由后端托管）
```

数据目录在打包版使用 Electron 的 userData（`%APPDATA%\滴滴打印\data`），不会写入安装目录。

配置也放在 userData：首次启动会把安装包内的 `config.default.yaml`（源文件 `backend/config.packaged.yaml`）复制为 `%APPDATA%\滴滴打印\config.yaml`，之后每次启动都读这一份，升级安装不会覆盖。安装版默认 `print.backend=windows` 且 `printer_name` 留空；后端会自动选择一台真实打印机（排除 `Microsoft Print to PDF`、OneNote、Fax 等虚拟队列），找不到时给出中文提示而不是静默“打印成功”。`vendor/` 会随安装包复制到 `resources/vendor`，后端会自动找到其中的 SumatraPDF 和 LibreOffice，无需写死安装路径。

安装版还做了三件事：

- **内置 DeepSeek 密钥**：打包前运行 `npm run build:secrets`（读取 `DEEPSEEK_API_KEY`，写入被 git 忽略的 `vendor/app-secrets.json`），Electron 启动后端时通过环境变量注入。安装包内含明文密钥，仅限自己的家用电脑，不要外传。
- **内置 LibreOffice portable**：放在 `vendor/LibreOffice`，家里没有 Office 也能把 Word/PPT/Excel 转成 PDF。
- **开机自启**：安装版首次启动会写入当前用户的登录自启项；设置 `DIDI_PRINT_NO_AUTOSTART=1` 可跳过。

### 微信文件没有出现在新电脑上？

微信只把本机登录后收到/打开过的文件写到本地目录，旧聊天记录不会自动搬到新电脑。登录后仍不同步时，按顺序检查：

- 应用每 30 秒会自动重新探测微信目录，所以“应用先开机、微信后登录”也能自动接管；设置页「微信文件」会显示实际监听目录，可点「重新检测」立即触发。
- Windows 的「文档」若被 OneDrive 重定向（`OneDrive\文档`）或改到其他盘，程序会通过系统「已知文件夹」接口定位真实位置，不再只认 `%USERPROFILE%\Documents`。
- 微信「设置 → 文件管理」改过保存位置时，程序会读取微信 4.x 的保存位置配置，并浅扫描固定磁盘兜底。

### 4. 仅浏览器调试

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
- Mock 打印后端（PDF + job.json + 状态注入）、Windows/SumatraPDF 后端。
- **打印主链路**：PDF/图片/Word → 单一 PDF（PyMuPDF 合并、页码、横竖向）→ Mock 提交 + 落库 + 幂等。
- **真机打印（2026-11-26 实测）**：HP LaserJet M1005（USB001，A4/黑白/无自动双面）经 SumatraPDF 3.6.1 → Windows 打印队列；首页直打、队列清空 → `completed`、WebSocket `print.updated` 均已验证；脱机/缺纸/卡纸在提交前直接给出中文提示。
- **定制打印 Agent**：自然语言 → 通用结构化文档（文本/拼音/列表/表格/田字格/分页）→ Edge PDF 预览 → 打印；支持多轮修改。
- **文件传输助手纯文本获取（v0.6/J9）**：定制打印页点「获取文件传输助手内容」→ 应用内确定性 Agent 调用**随安装包内置的 `computer-use-mcp` 桌面 skill**（MCP 工具：找窗口/截图/右键/点击/读剪贴板/恢复鼠标与前台）→ 只点击右键菜单里的「复制」→ 剪贴板序列号变化后读取 → 本地排版「微信文字」→ Edge PDF 预览 → 打印。微信已开机自启，**不启动第二个微信实例**；微信窗口最小化/在托盘时自动唤出，完全未运行时自动启动（只有残留无窗口进程时也按“未运行”处理）。只取最后一条，非文字（图片/文件/语音/聊天记录）明确提示；不读数据库、不注入进程、不发消息；手机/局域网页面不可触发，只允许本机回环地址调用。Windows OCR 仅用于校验右键菜单文字（不识别作业内容）；不依赖 Claude Code / Codex / LLM / 联网。
- DeepSeek **Search API**（`POST /v1/tools/search`）联网检索已实测；注意 PydanticAI `WebSearch` 与 DeepSeek Chat 接口不兼容。
- 微信目录探测、稳定检测、入库去重；微信 4.x 图片 `.dat` 解码（V1/V2，密钥本地推导）；图片不再需要手动设置接收群/会话，由 AI 判断是否为学习内容。
- **图片 AI 判断与整理**：所有图片入库后第一时间交给 DeepSeek 视觉 Agent。Agent 先分类：
  - `clean`（**仅限** PDF/软件截图式纯数字文档）→ 不优化，按原图；
  - `printable`（**任何纸上的内容**：打印或手写的作业、试卷、笔记、草稿、练字、通知）→ 调本地工具旋转、裁剪（原图四角验收）、微调摆正、拆 1~4 页、调对比度/锐度/亮度/白底去阴影；每次修改后看渲染预览再决定下一步；
  - `other`（自拍/食物/无关截图）→ 直接熔断，默认收起；首页“查看全部图片”可见；
  - `unreadable/uncertain` → 停止优化，提示重拍或确认。
  最终编辑计划落库，预览和打印只重放计划，不再调用模型；任何模型失败都回退原图。打印时如果还有图片在整理，会弹窗让家人选择“等待优化”或“直接打印当前效果”。不再需要手动设置接收群/会话。
- 文档转换后端、古诗注音模板与 Edge PDF 渲染。
- Vue 3 大屏/手机响应式页面：首页按原型重排（固定视口、模块内滚动）、新增“定制打印”第二页；切图素材在 `frontend/src/assets/proto/`。
- 后端 143 个测试通过、ruff 无告警、前端 `vue-tsc`/Vite 构建通过。
- Electron 打包：`npm run dist` 产出 NSIS 安装包；双击启动时 Electron 自动拉起内置后端（2026-11-25 实测）。

尚未验证 / 未接通：

- Word/LibreOffice 真实作业版式对比；Windows 后端取消任务仍不支持。
- PIN 配对鉴权尚未接入路由。
- 微信 `.dat` 已实现：4.x V1/V2（账号密钥本地推导）、3.9 及更早的旧版整文件 XOR；`wxgf` 实况照片需本机 ffmpeg 提取静态画面。
- 打包版默认 `print.backend=mock`；真机部署需配置 `printer_name` 与 SumatraPDF（`vendor/SumatraPDF` 已放好，默认不提交），LibreOffice 尚未准备。
- 图片 Agent 的提示词和真实照片效果需继续用作业样张回归；扫描型 PDF 的页级优化、Word/PDF 内嵌图片不修改。图片会发送原图给 DeepSeek（`image.ai_review=false` 可关闭，关闭后按原图打印）。
- 首页/定制打印页的最终视觉仍需按原型逐项人工验收。
- 文件传输助手纯文本获取：内置 skill 的启动、工具调用和窗口读取已实测；完整的“右键最后一条 → 复制 → 预览”仍需在微信窗口打开的真实场景下回归。图片/文件/语音/聊天记录作为最后一条的提示、125%/150% 缩放、多显示器、深色模式也待逐项回归；微信升级可能改变布局或菜单文字。
- 内置桌面 skill 随安装包分发（`npm run prepare:desktop-skill` → `vendor/desktop-skill`，约 30MB）；安装包会变大，需重新打包验证。

下一步（建议顺序）：

1. UI 按 `docs/原型图-v1.png` 逐项验收并微调（用户负责视觉）。
2. 微信目录/收件箱真实样本联调：真实班级群、学习内容/非学习内容 AI 判断回归。
3. 用真实作业照片回归图片 Agent（旋转/裁剪/拆页/增强/非学习内容误判）并校准提示词。
4. Windows 打印取消/重试与多页回归；Word COM 与 LibreOffice 版式对比。
5. 定制打印 Agent 质量与费用观察（块类型、超时、失败重试、来源展示）。
6. PIN 配对、局域网限制、日志/清理、安装与更新。
