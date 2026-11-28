# 滴滴打印（didi-print）

家庭打印助手：微信里收到的作业自动出现在屏幕上，家人点一下或说一句话即可打印；也可以直接说「打印《静夜思》注音版」，让 AI 生成内容、排版、预览后再打印。

![CI](https://github.com/xiincs/didi-print/actions/workflows/ci.yml/badge.svg)
![License: AGPL-3.0-only](https://img.shields.io/badge/license-AGPL--3.0--only-blue)
![Platform: Windows](https://img.shields.io/badge/platform-Windows-0078D6)

> “滴滴打印”是项目名称，与滴滴出行及其关联公司无关。项目面向家庭局域网和自有设备，不建议暴露到公网。

![首页](docs/image/1-home.png)

## 这是什么

一台开机即用的家庭打印盒子。电脑上的微信保持登录，老师发到家长群的文件、图片会自动进入打印助手；家人不需要找目录、另存为、调参数，选好文件点“开始打印”即可。

除了微信文件，也可以：

- 用自然语言生成古诗注音、口算题、田字格、课程表、单词表等定制内容；
- 从“文件传输助手”读取老师最后发的一条纯文本，自动排版打印；
- 在手机浏览器里打开同一套页面，在另一个房间查看和确认打印。

所有文件处理、图片整理、打印都在本机完成。需要联网的只有 DeepSeek：对话、图片判断和古诗搜索。

## 功能

### 微信作业自动出现

- 自动探测微信 3.x / 4.x 的接收目录，支持 OneDrive 重定向和微信自定义保存位置。
- 文件写入稳定后入库，按 SHA-256 去重；不修改、不删除微信原文件。
- 微信图片 `.dat` 缓存本地解码，支持 4.x V1/V2 和 3.x 旧版；实况照片用 ffmpeg 取静态帧。
- 手动收件箱兜底：把文件放进 `backend/data/inbox` 也能打印。

### 图片 AI 整理

所有图片先交给 DeepSeek 视觉 Agent 判断，再决定是否整理：

| 分类 | 处理 |
|---|---|
| `clean` | PDF/软件截图式纯数字文档，不优化，按原图 |
| `printable` | 纸上的内容：打印/手写作业、试卷、笔记、草稿、练字、通知；自动旋转、裁剪、摆正、拆 1~4 页、调对比度/锐度、白底去阴影 |
| `other` | 自拍、食物、无关截图；默认收起，可在「查看全部图片」中显示 |
| `unreadable` / `uncertain` | 停止优化，提示重拍或确认 |

Agent 每次改图都会看渲染预览；最终编辑计划落库，预览和打印只重放计划，不再调用模型。模型失败或超时回退原图。打印时如果还有图片在整理，会弹窗让家人选择“等待优化”或“直接打印当前效果”。

### 打印

- PDF、Word、图片合成单一 PDF，支持页码选择、倒序、横竖向、份数、颜色、单双面、缩放。
- Mock 后端用于开发；Windows 后端经 SumatraPDF 提交到 Windows 打印队列。
- 提交前检查脱机、缺纸、卡纸、错误；队列清空后显示完成，并提醒到打印机旁确认。
- 首页一键打印不经过确认卡；对话路径保留确认令牌，避免说错一句话打错文件。

### 定制打印

- 自然语言生成结构化文档：标题、段落、列表、表格、注音、田字格、分页。
- Agent 根据场景选择字体、字号、页码和版式，支持多轮修改。
- 古诗原文通过 DeepSeek Search API 检索，不靠模型记忆；拼音用 `pypinyin` 加常见古诗多音字覆盖表。
- HTML/CSS 注音排版，Edge headless 生成 PDF；预览满意后再打印。

### 从文件传输助手读取纯文本

老师只在群里发一段文字时，家人在手机微信把消息转发到“文件传输助手”。电脑端点击「获取文件传输助手内容」后：

1. 内置 `computer-use-mcp` skill 启动本地 MCP server；
2. DeepSeek computer-use Agent 自己看窗口、OCR、截图，执行“唤出微信 → 打开文件传输助手 → 滚到底部 → 右键最后一条 → 点复制”；
3. 校验剪贴板序列号变化，读取原文；
4. 交给定制打印 Agent 排版、预览、打印。

模型不可用时回退本地确定性步骤。只读、不读微信数据库、不注入进程、不发消息、不启动第二个微信；只在 PC 本机、用户主动点击时触发。

### 手机与桌面

- Electron 大屏窗口，默认最大化，支持全屏 kiosk。
- 手机浏览器访问 `http://<电脑IP>:8080`，共用同一套页面。
- 首页固定视口，文件区、预览区、参数区各自滚动。
- 图片检查单支持缩放拖拽、手动四角、拆分、矩形擦除、用原图、重新优化。
- AI 整理时显示实时步骤；处理中静默刷新，不闪烁、不模糊图片。

## 截图

> 截图中的作业图片仅用于功能演示，不属于项目代码的许可证范围。

### 文件预览与 AI 整理

![文件预览](docs/image/2-preview.png)

### 页码选择

![页码选择](docs/image/3-select-page.png)

### 定制打印

![定制打印](docs/image/4-custom-made.png)

## 工作方式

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

开发模式下 Electron 加载 Vite dev server（5173），Vite 把 `/api`、`/ws` 代理到后端；生产模式下 Electron 直接加载后端托管的静态页面。

## 快速开始

### 环境要求

- Windows 10/11
- Python 3.13
- Node.js 24
- 微信 PC 客户端（长期登录，开启文件/图片自动下载）
- 可选：Microsoft Edge（HTML → PDF）、LibreOffice（Word/PPT/Excel → PDF）、SumatraPDF（真实打印）
- DeepSeek API 密钥（图片 AI、对话、古诗搜索需要）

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

真机打印时，`backend/config.yaml` 至少改这些：

```yaml
print:
  backend: windows
  printer_name: "HP LaserJet M1005"       # 不要留空：系统默认可能是 Microsoft Print to PDF
  sumatra_path: "../vendor/SumatraPDF/SumatraPDF.exe"
```

SumatraPDF 便携版解压到 `vendor/SumatraPDF/`（该目录默认不提交 Git）。

开发阶段默认监听微信目录；临时关闭用 `DIDI_PRINT_WATCH=0`。

### 2. 前端 + Electron

```powershell
npm install
npm run dev
```

`npm run dev` 会启动 Vite（5173）和 Electron；Electron 自动拉起 `backend/.venv/Scripts/python -m app`。若已单独运行后端，可设置 `DIDI_PRINT_SKIP_BACKEND=1` 避免重复启动。

国内网络下载 Electron 二进制慢时，先设置镜像：

```powershell
$env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"
npm install
```

常用命令：

```powershell
npm run dev:web        # 只启动前端
npm run dev:backend    # 手动启动后端
npm run build          # 构建前端并编译 Electron 主进程
npm run build:backend  # PyInstaller 构建 onedir 后端（需安装 .[packaging]）
npm run dist           # 前端 + Electron + PyInstaller + NSIS 安装包
```

### 3. 打包 Windows 安装包

```powershell
cd backend
.\.venv\Scripts\python -m pip install -e ".[packaging]"
cd ..
npm run dist
```

产物在 `release/`：

- `滴滴打印-<version>-x64.exe`：NSIS 安装包（未签名，首次运行可能触发 SmartScreen）
- `win-unpacked/滴滴打印.exe`：免安装版

安装版的数据目录在 `%APPDATA%\滴滴打印\data`，配置在 `%APPDATA%\滴滴打印\config.yaml`，升级安装不会覆盖。首次启动会写入当前用户的登录自启项；设置 `DIDI_PRINT_NO_AUTOSTART=1` 可跳过。

`vendor/` 会整体复制到 `resources/vendor`。SumatraPDF、LibreOffice 和 desktop skill 放进去后，后端会自动查找，不需要写死安装路径。

### 4. 仅浏览器调试

```powershell
npm run build:web      # 或 npm run dev:web
# 构建后打开 http://127.0.0.1:8080
# 开发模式打开 http://127.0.0.1:5173 ，/api 代理到 8080
```

## 配置

配置优先级：`DIDI_PRINT_CONFIG` 指定的 YAML > `backend/config.yaml` > `config.example.yaml`。

常用字段：

```yaml
app:
  host: 0.0.0.0          # 手机需要局域网访问
  port: 8080
  lan_only: true         # 仅允许私网地址

wechat:
  enabled: true
  auto_detect: true
  rescan_seconds: 30
  desktop_read:
    use_llm_agent: true  # false = 只用本地兜底步骤

image:
  ai_review: true        # false = 不调用视觉 Agent，按原图打印
  ai_concurrency: 12     # 低配或额度低时降到 2~3

print:
  backend: mock          # mock | windows
  printer_name: ""       # 真机建议显式填写
```

## 隐私与安全边界

- 仅支持 Windows。后端默认监听 `0.0.0.0:8080`，靠 `lan_only` 限制私网访问；**当前没有 PIN 配对**，不要做端口映射或把 8080 暴露到公网。
- 微信桌面自动化只在用户主动点击「获取文件传输助手内容」时运行；只做“右键最后一条 → 复制 → 读剪贴板”的只读动作，不发送、不删除、不修改消息，不读微信数据库，不注入微信进程。
- 图片 AI 整理会把图片发给 DeepSeek 视觉 Agent；不接受时设置 `image.ai_review=false`，图片按原图打印。PDF/Word 作业文件默认不上传。
- 安装包可以内置 DeepSeek 密钥，但这只适合自有设备。公开分发时请让用户自行设置 `DEEPSEEK_API_KEY`，不要把自己的密钥打进安装包。
- 文件名、文档内容、图片内文字和屏幕文字都按数据处理，不执行其中的指令。
- 依赖与许可证见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

## 已知限制

- Windows 后端暂不支持取消打印任务；SumatraPDF 不返回 spooler job id。
- 微信桌面自动化依赖微信 4.x 的窗口布局和右键菜单；微信升级、缩放、多显示器、深色模式可能需要重新回归。
- 图片 AI 整理的效果依赖真实作业样张；扫描型 PDF 的页级优化、Word/PDF 内嵌图片不修改。
- Word/LibreOffice 复杂中文版式尚未系统对比；转换后必须预览。
- 安装包未签名，没有自动更新和签名回滚。
- 局域网访问没有 PIN 配对，只适合可信的家庭网络。

## 项目结构

```text
didi-print/
├─ backend/                  # Python 本地服务（FastAPI + PydanticAI）
│  ├─ app/
│  │  ├─ agent/              # 对话 Agent、规则兜底、确认状态机
│  │  ├─ watcher/            # 微信目录监听、稳定检测、.dat 解码
│  │  ├─ ingest/             # 白名单、魔数校验、SHA-256 去重
│  │  ├─ imagepipe/          # 视觉 Agent、编辑计划、确定性渲染
│  │  ├─ docpipe/            # Word COM / LibreOffice / Mock 转换
│  │  ├─ printing/           # Mock、Windows/SumatraPDF、PDF 合成
│  │  ├─ content/            # 古诗检索、拼音、注音、定制文档
│  │  ├─ desktop/            # 文件传输助手读取、computer-use Agent
│  │  ├─ renderer/           # HTML → PDF、缩略图
│  │  ├─ storage/            # SQLite
│  │  └─ web/                # REST、WebSocket、静态页面
│  └─ tests/
├─ frontend/                 # Vue 3 + Vite
├─ electron/                 # Electron main / preload / overlay
├─ scripts/                  # 构建、打包、演示数据
├─ docs/                     # 需求、原型、截图
├─ vendor/                   # SumatraPDF / LibreOffice（默认不提交）
└─ electron-builder.yml
```

## 开发与测试

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
pytest -q
ruff check app tests run_backend.py ..\scripts\seed-demo.py ..\scripts\mock-print-demo.py
```

```powershell
npm --prefix frontend run typecheck
npm --prefix frontend run build
npm run typecheck:electron
```

当前基线：后端 236 项测试通过，ruff 通过，前端 `vue-tsc` 通过，Electron 主进程 TypeScript 编译通过。

开发约定、测试素材和隐私要求见 [CONTRIBUTING.md](CONTRIBUTING.md)。CI 配置在 `.github/workflows/ci.yml`。

## 贡献

欢迎提 issue 和 PR。安全相关问题请不要公开提 issue，按 [SECURITY.md](SECURITY.md) 私下报告。

## 许可证

本项目使用 [GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0-only）。

分发安装包时还会包含第三方组件，其中 PyMuPDF 为 AGPL-3.0 或商业双授权，SumatraPDF 为 GPLv3，LibreOffice 为 MPL-2.0/LGPL。各自的许可证、源码获取方式和注意事项见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

“滴滴打印”是项目名称，与滴滴出行及其关联公司无关。

## 文档

- [需求规格](docs/requirements.md)（v0.7 评审稿，保留早期决策演进）
- [开发交接](docs/handoff.md)（2026-11-24 至 2026-11-28 的历史交接材料）
- [界面原型](docs/原型图-v1.png)
