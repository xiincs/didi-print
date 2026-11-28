# 滴滴打印 · 开发交接文档

- 日期：2026-11-24
- 初始骨架提交：`a3e3ff5`（`chore: scaffold didi-print desktop app`）
- 分支：`main`；本地仓库，尚无远端
- 写作时阶段：**可运行的骨架**，不是 M1 完整 MVP（后续已完成并交付）
- 必读：`README.md`、`docs/requirements.md`、本文件

> 历史材料：本文记录 2026-11-24 至 2026-11-28 的开发交接与检查清单。项目已于 v0.1.8 交付使用；当前状态以 README 为准。文中“未完成”“下一步”等表述反映写作当时的情况，不一定仍然成立。

> 给下一个会话的 Claude：
> 1. 先读 `README.md`、`docs/requirements.md` 和本文件，不要从零重新设计。
> 2. 先跑第 3 节基线命令，再按第 4 节检查 UI/功能/本机能力。
> 3. 未经用户明确同意，不要发起 DeepSeek 真实 API 调用或真实打印；不要读取/上传真实作业。
> 4. 发现 UI/功能问题先记录证据（截图、API JSON、日志），再决定修复顺序。
> 5. 写作时打印主链路仍是最大缺口，详见第 2.2 节与第 7 节。

本文档是当时的交接记录，重点是：**先检查 UI 样式与功能，再补打印主链路**。请先按第 1 节把环境跑起来，再按第 4 节逐项验收；当前状态以 README 为准。

---

## 1. 快速启动

### 1.1 已准备好的本机环境

- Python 3.13.5，虚拟环境：`backend/.venv`（已 `pip install -e ".[dev]"`）
- Node.js 24.21，依赖：根目录 `node_modules` + `frontend/node_modules`（npm workspaces）
- Electron 45.4.1 二进制已下载（如重装网络失败，见 1.5）
- 后端测试、前端类型检查已通过（见第 3 节）
- 本机无真实打印机；`Microsoft Print to PDF` 和 HP LaserJet M1005 驱动存在

### 1.2 启动后端（浏览器/手机调试）

```powershell
cd E:\Projects202611\didi-print\backend
.\.venv\Scripts\Activate.ps1
python -m app
```

- 服务：`http://127.0.0.1:8080`
- 健康检查：`http://127.0.0.1:8080/healthz`
- API 文档：`http://127.0.0.1:8080/docs`
- 手机/大屏页面：构建前端后访问 `http://<电脑局域网IP>:8080/`

首次运行会回退使用 `config.example.yaml` 并打印警告。需要改配置时：

```powershell
cd backend
copy config.example.yaml config.yaml
# 修改 config.yaml 后重启
```

### 1.3 启动前端开发模式

```powershell
cd E:\Projects202611\didi-print
npm run dev:web
# 打开 http://127.0.0.1:5173 ，/api、/ws 自动代理到 8080
```

### 1.4 启动 Electron（开发）

Electron 会自己拉起后端，**不要同时手动启动后端**（8080 会冲突）：

```powershell
cd E:\Projects202611\didi-print
npm run dev
```

- Electron 窗口加载 Vite（5173）
- 需要 DevTools：`$env:DIDI_PRINT_DEVTOOLS="1"; npm run dev`
- 已手动启动后端时可设置 `$env:DIDI_PRINT_SKIP_BACKEND="1"`，Electron 只开窗口
- 全屏 kiosk：`$env:DIDI_PRINT_KIOSK="1"`

### 1.5 重新安装/修复 Electron 二进制

国内网络建议先设置镜像：

```powershell
$env:ELECTRON_MIRROR="https://npmmirror.com/mirrors/electron/"
npm install
# 若 node_modules/electron 下仍无 dist：
npx install-electron
```

### 1.6 生成演示文件（UI/功能检查必备）

后端运行中或未运行时都可以执行（写入同一个数据目录）：

```powershell
cd E:\Projects202611\didi-print
backend\.venv\Scripts\python.exe scripts\seed-demo.py
```

生成并入库：`数学作业.pdf`（2 页）、`语文作业.png`、`英语单词.docx`。
重复执行会按显示名跳过，不会重复刷卡片。

如果服务已在运行，刷新页面即可看到文件；脚本直接写 SQLite，不会主动触发 WebSocket 推送。

### 1.7 提交一次模拟打印

用于检查打印任务落库、“打印记录”页、Mock 输出和异常文案：

```powershell
# 正常提交，2 份
backend\.venv\Scripts\python.exe scripts\mock-print-demo.py --state online --copies 2

# 注入脱机，预期状态 failed 并带中文提示
backend\.venv\Scripts\python.exe scripts\mock-print-demo.py --state offline
```

可选状态：`online / offline / paper_out / jammed / toner_low / error`。
输出目录：`backend\data\mock_printer\output\<job_id>\`，其中包含 `document.pdf` 和 `job.json`。
检查结束后把 `backend\data\mock_printer\printer_state.json` 改回 `online`。

### 1.8 重置本地数据

**仅开发数据**，不要删除微信原文件：

```powershell
# 先停止后端/Electron
Remove-Item -Recurse -Force backend\data
```

删除后重新启动会自动建库；演示文件需要重新跑 `seed-demo.py`。

---

## 2. 当前已完成/未完成

### 2.1 已完成并验证

| 区域 | 状态 | 关键位置 |
|---|---|---|
| 配置加载/校验、数据目录 | 可用 | `backend/app/config.py` |
| SQLite schema、文件/打印任务/消息仓储 | 可用 | `backend/app/storage/` |
| FastAPI 应用、`/healthz`、`/docs`、SPA 静态托管 | 可用 | `backend/app/web/app.py` |
| 文件列表、缩略图（PDF/图片） | 可用 | `backend/app/web/routes/files.py` |
| 图片 AI 判断与非学习内容过滤 | 可用；所有图片先 classify；`other` 默认收起，「查看全部图片」可见；不再手动设置接收群/会话 | `imagepipe/editor_agent.py`、`imagepipe/review_service.py`、`storage/repository.py`、`web/routes/files.py` |
| 首页选择本机文件 + 专用打印弹窗 | 可用；系统对话框上传、预览、份数/方向/页码后直接打印 | `web/routes/files.py` 的 `/upload`、`LocalFilePrintModal.vue` |
| 聊天 API + 历史 + WebSocket `/ws/events` | 可用 | `web/routes/chat.py`、`web/ws.py` |
| PydanticAI Agent（DeepSeek `deepseek-flash`）与 7 个工具 | 可构造；未做真实模型调用 | `backend/app/agent/` |
| 规则兜底 + 确认令牌状态机 | 可用，23 个测试覆盖 | `agent/rules.py`、`agent/state.py`、`agent/service.py` |
| 文件类型白名单、SHA-256 去重、工作区入库 | 可用 | `backend/app/ingest/` |
| 微信目录探测/稳定检测/收件箱监听 | 服务已实现，默认不启动 | `backend/app/watcher/` |
| 图片 AI 判断与整理 | 可用；Agent 看原图后分类 clean/printable/other/unreadable/uncertain；printable 调工具旋转/裁剪（原图四角验收）/拆 1~4 页/调对比度锐度/白底去阴影；最终计划落库；失败回退原图 | `imagepipe/editor_agent.py`、`imagepipe/edit_plan.py`、`imagepipe/edit.py`、`imagepipe/review_service.py` |
| 图片检查单与打印确认 | 可用；AI 结果/用原图/重新优化/手动旋转/拆分/四角；模糊/过暗打印前确认；打印时 AI 未完成弹窗选择等待/直接打印 | `ImageReviewModal.vue`、`FilePreview.vue`、`PrintPendingModal.vue`、`HomeView.vue` |
| 古诗拼音校正、注音 HTML、Edge → PDF | 已实测渲染成功 | `backend/app/content/`、`renderer/` |
| Mock 打印后端、任务落库、取消 | 可用（通过脚本验证） | `backend/app/printing/` |
| **打印主链路**：多文件 → 单一 PDF → Mock 提交 | 可用；PDF 合并/图片合成/Word 转换/页码/横竖向 | `printing/prepare.py`、`web/routes/print_jobs.py` |
| **定制打印 Agent**：自然语言 → 通用文档 → 预览/打印 | 可用；文本/拼音/列表/表格/田字格/分页，多轮修改 | `content/custom.py`、`content/templates/document.html`、`web/routes/content.py` |
| DeepSeek Search API 联网检索 | 已实测（`/v1/tools/search`）；古诗检索可用 | `content/search.py` |
| 首页按原型重排、定制打印第二页 | 已完成；切图素材在 `frontend/src/assets/proto/` | `HomeView.vue`、`ContentView.vue`、`AppSidebar.vue` |
| 文档转换后端（Word COM/LibreOffice/Remote/Mock） | 代码骨架；未系统验收 | `backend/app/docpipe/` |
| Vue 大屏/手机响应式页面 | 可构建，桌面/窄屏已截图检查 | `frontend/src/` |
| Electron 主进程/preload、单实例、托管后端 | 编译通过；GUI 运行未正式验收 | `electron/main.ts` |
| 演示数据/模拟打印脚本 | 可用 | `scripts/seed-demo.py`、`scripts/mock-print-demo.py` |
| PyInstaller + electron-builder 打包 | 已实测；`npm run dist` 产出 NSIS 安装包与免安装版，双击自动拉起后端 | `scripts/build-backend.ps1`、`electron-builder.yml` |
| Windows/SumatraPDF + HP M1005 真机打印 | 2026-11-26 已验收：USB001、A4/黑白/无自动双面；首页直打、队列清空→`completed`、WS `print.updated` 均通过 | `printing/windows.py`、`printing/service.py` |
| **文件传输助手纯文本获取（v0.7/J9）** | 内置 `computer-use-mcp` skill + **DeepSeek computer-use Agent 主路径**：模型自己看窗口/OCR/截图，自己决定恢复窗口、进入会话、滚动、右键、点“复制”、读剪贴板并纠错；复制完成后最小化微信并切回打印助手。原文直接作为提示词交给现有定制打印 Agent 排版（不再用“微信文字”模板）。模型不可用时回退本地确定性步骤。skill 启动/工具调用/窗口读取已实测；完整复制待真机回归。不启动第二个微信 | `desktop/wechat_agent.py`、`desktop/wechat_text.py`、`content/wechat_text.py`、`web/routes/content.py`、`ContentView.vue`、`electron/desktop-skill/` |

### 2.2 明确未完成（不要误判为 bug）

1. **Windows 打印取消仍未实现**：真机打印已验收（2026-11-26，HP LaserJet M1005 + SumatraPDF 3.6.1）；SumatraPDF 不返回 spooler job id，`cancel()` 仍返回 false。多份/纸张回归、Word/LibreOffice 版式对比也未做。
2. **微信监听默认关闭**：开发骨架为安全起见不自动扫描真实微信目录。要测需 `$env:DIDI_PRINT_WATCH="1"`。
3. **微信 `.dat` 解码**：4.x V1/V2 已实现并缓存密钥（提交 486ff6b）；`wxgf` 实况照片通过 ffmpeg 取第一帧（2026-11-26 实测）；仍缺 3.x 真机样本。
4. **DeepSeek 联网搜索已走独立 Search API**（`POST /v1/tools/search`，2026-11-24 实测成功）；注意 PydanticAI 的 `WebSearch` 能力与 DeepSeek 的 OpenAI Chat 接口不兼容（需要 Responses API），不要再回到那条路径。
5. **PIN 配对未接入路由**：`web/auth.py` 只是服务骨架；当前仅靠 `lan_only` 限制访问。
6. **Electron 安装包已构建**：2026-11-25 实测 `npm run dist` 与免安装版启动；仍缺代码签名。
7. **Word → PDF 未系统对比**：Word COM/LibreOffice 代码存在，但没有真实作业样张和版式对比。
8. **图片 Agent 需真机样张回归**：当前提示词/工具循环已用合成图片 + 真实 DeepSeek 调用跑通（clean/printable 分类、裁剪四角验收、增强）；真实作业照片的裁剪误判、拆页、非学习内容误判、低配耗时仍需回归。原图会发给 DeepSeek（`image.ai_review=false` 可关闭）；扫描型 PDF 页级优化、Word/PDF 内嵌图片不修改。
9. **清理任务未调度**：`ops/cleanup.py` 可用但没有定时器。
10. **文件传输助手纯文本：内置 skill 已接入，完整复制待真机回归**。桌面动作由随安装包内置的 `computer-use-mcp` skill 完成；微信 4.x 自绘 UI 的 UIA 树为空，因此按窗口坐标右键 + 截图，Windows OCR 只校验菜单文字（依赖系统中文 OCR 语言包）。图片/文件/语音/聊天记录作为最后一条、125%/150% 缩放、多显示器、深色模式、微信 3.x 尚未逐项回归；窗口最小化/未启动会自动恢复或启动，登录页需要家人扫码。

---

## 3. 快速验证命令

```powershell
cd E:\Projects202611\didi-print
npm run prepare:desktop-skill   # 首次/更新后安装内置桌面 skill（vendor/desktop-skill）

cd backend
.\.venv\Scripts\Activate.ps1
pytest -q
# 写作时为 143 passed；2026-11-28 已增至 236 项，均通过
ruff check app tests run_backend.py ..\scripts\seed-demo.py ..\scripts\mock-print-demo.py
# 期望：All checks passed!

cd ..
npm --prefix frontend run typecheck   # 期望：无输出，退出码 0
npm run build                         # 前端 + Electron 主进程
```

后端启动冒烟：

```powershell
Invoke-RestMethod http://127.0.0.1:8080/healthz
Invoke-RestMethod http://127.0.0.1:8080/api/files
Invoke-RestMethod http://127.0.0.1:8080/api/printers
```

---

## 4. 下一轮检查清单

### 4.1 UI 样式检查（优先）

启动后端 + 跑 `seed-demo.py`，浏览器打开 `http://127.0.0.1:8080/`，对照 `docs/原型图-v1.png`。

**桌面 1440×900 / 1920×1080**

- [ ] 左侧栏：Logo、菜单、当前页高亮、底部插画在 900 高度下不被截断
- [ ] Hero：问候语、三步卡片、打印机插画、背景渐变比例
- [ ] 文件区：最近/文档/图片/其他 tab、搜索框、卡片缩略图、选中蓝框+勾、文件名省略号
- [ ] PDF/图片缩略图可见；Word 卡片显示“W”占位；缩略图延迟加载是否可接受
- [ ] 图片预览默认显示最终 A4 页面；右上角“AI 整理后/原图”可切换；下方显示 Agent 的整理摘要和“调整 ›”
- [ ] 图片集卡片有琥珀色“!”表示有建议看看的图片；图片检查单可逐张用原图/转一下/拆分/不裁边
- [ ] 低质量图片点“开始打印”弹一次“打印前看一眼”，可“先看看”或“仍然打印”
- [ ] 预览区：选中 PDF/图片后显示；Word 显示“转换后可见”；空状态文案
- [ ] 打印参数：份数步进、纸张/颜色/单双面/缩放；Mock 下“不支持彩色/双面”提示
- [ ] 动作卡：无文件时按钮禁用；有文件时“开始打印”；确认态变绿并显示文件/设置
- [ ] 页面桌面端整体不上下滚动；文件网格、预览区、右侧栏在模块内部滚动
- [ ] 首页已移除聊天输入栏；个性化内容走左侧“定制打印”第二页
- [ ] 定制打印页：纯 Agent 对话生成文档，支持多轮修改、预览、打印；无模板选择
- [ ] 底部提示/状态栏：提示文案、模拟打印机在线、微信、待打印数量、时间、WebSocket 已连接
- [ ] 打印记录页：跑一次 `mock-print-demo.py` 后出现 submitted；offline 后出现 failed + 中文原因
- [ ] 帮助中心/设置页：信息卡、能力显示、窄屏换行
- [ ] 字体：中文无方框，数字/拼音正常；黑白打印可读
- [ ] 长文件名、很多文件（可多次改文件名/清库再 seed）不撑破卡片和预览

**手机/窄屏 390×844、768×1024**

- [ ] 顶部导航：Logo + 4 个菜单不横向溢出（最近已修）
- [ ] 首页单列布局；Hero、文件卡、预览、参数、动作卡顺序合理
- [ ] 按钮尺寸适合触屏；指令栏可输入；无横向滚动条
- [ ] 状态栏不遮挡内容；滚动到底部可看到指令栏
- [ ] 注意：Edge headless 在 Windows 有最小窗口宽度，`--window-size=390,900` 可能被钳制；真正 390 宽度建议用浏览器 DevTools 设备模拟或 Playwright/CDP

**截图命令（快速回归）**

```powershell
& "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" `
  --headless=new --disable-gpu --hide-scrollbars --virtual-time-budget=5000 `
  --user-data-dir="$env:TEMP\didi-edge-shot" `
  --window-size=1440,1200 `
  --screenshot="$env:TEMP\didi-home.png" `
  http://127.0.0.1:8080/
```

### 4.2 功能检查（本机）

**对话/规则（无需 DeepSeek）**

先清除密钥，验证规则兜底：

```powershell
Remove-Item Env:DEEPSEEK_API_KEY -ErrorAction SilentlyContinue
```

逐条发送（可用页面指令栏或 `POST /api/chat`）：

| 输入 | 期望 |
|---|---|
| `帮助` | `action=show_help`，中文使用说明 |
| `有什么文件` | `action=show_files`，列出演示文件 |
| `打印` | `action=show_confirm`、`requires_confirmation=true`、有确认令牌 |
| `确认` | `action=submit_print`，令牌与上次一致 |
| `取消` | `action=cancel_print`，文件仍保留 |
| `打印两份` | 确认卡份数 2 |
| `打印彩色` | Mock 能力下自动改黑白，并提示“不支持彩色” |
| `只打第 2 张` | 选择最近列表第 2 个文件 |
| `打印数学作业` | 唯一匹配则确认；多个匹配则列出候选并要求编号 |
| `状态` | `action=show_status`，Mock 打印机在线/队列信息 |
| `预览` | `action=show_preview` |
| `打印《静夜思》注音版` | `action=content_search`，提示去“定制打印”页；首页不再直接生成内容 |

检查要点：

- [ ] 确认后 `POST /api/print/jobs` 返回 **200 + submitted**，并在 `backend/data/mock_printer/output/<job_id>/` 生成 `document.pdf` 与 `job.json`
- [ ] 选择“横向”后提交，输出的 PDF 页面 rotation=90（横向 A4）
- [ ] `POST /api/content/custom/chat` 能用自然语言生成文档（古诗/口算/田字格/课程表等）并返回可预览 PDF
- [ ] 定制打印页发送“字大一点/拼音放下面/再加 10 道题”等指令，能更新同一份文档
- [ ] 文件/设置改变后旧确认令牌失效，再“确认”应提示过期
- [ ] 对话历史在 `/api/chat/history` 和页面刷新后仍存在
- [ ] `/api/files/{id}/thumbnail`：PDF/图片 200；Word 409 且提示转换后可见
- [ ] `GET /api/files/{id}/image-report` 返回 AI 状态/verdict/summary/actions/page_count/revision
- [ ] `PATCH /api/files/{id}/image-adjustment` 改 mode/rotation/crop/split 后，页数和预览同步更新
- [ ] `POST /api/files/{id}/image-optimize` 能重新触发 AI 判断（未启用/正在整理时返回 409）
- [ ] AI 把多页图片拆成 2~4 页并打印为对应页数；关掉拆分后打印为一页
- [ ] 模糊/过暗图片在打印前触发一次确认；确认后仍可打印
- [ ] 预览“原图”与“AI 整理后”不同；用原图后卡片摘要变“按原图打印”
- [ ] AI 判断为 `other` 的图片默认不出现在首页；点「查看全部图片」可见；聊天“打印最新”不会选中它
- [ ] 打印时图片仍在整理：弹窗出现；等待后自动续打；直接打印按当前效果提交；两类路径都有后端 409 兜底
- [ ] 首页“浏览更多文件…”能打开系统文件对话框；选本机 PDF/图片后弹窗预览正常并可直接打印；不支持的类型给出中文提示
- [ ] 打印记录页能看到 `mock-print-demo.py` 生成的 submitted/failed 任务
- [ ] `/api/printers` 的 Mock 状态随 `printer_state.json` 变化
- [ ] WebSocket `/ws/events` 能收到 hello/ping；文件由 watcher 入库时收到 `file.ingested`

**文件传输助手纯文本（v0.6）**

- [ ] 手机微信把老师文字转发到“文件传输助手”，电脑微信打开该聊天，最后一条是这段文字
- [ ] 定制打印页点「获取文件传输助手内容」→ 确认提示 → 开始读取；读取期间不要动鼠标键盘
- [ ] 成功后显示“已读取…（N 字）”、原文摘要/查看原文、右侧 PDF 预览；点“打印这份”正常提交
- [ ] 在聊天框输入“获取文件传输助手内容”也触发同一流程，并返回原文
- [ ] 最后一条换成图片/文件/语音/聊天记录：给出“最后一条不是纯文字”中文提示，不点“打开/另存为”，不打印
- [ ] 手机或局域网地址访问 `/content` 不显示该按钮；直接请求接口返回 403
- [ ] 微信最小化到托盘时点「开始读取」：LLM Agent 自己观察窗口列表，决定恢复/启动微信、进入「文件传输助手」、右键最后一条并点“复制”；登录页会提示扫码；结束后鼠标位置与前台窗口恢复
- [ ] DeepSeek 余额/网络正常时，Agent 全程无需家人操作；余额不足/断网时自动回退本地步骤，并给出真实原因
- [ ] 微信只在系统托盘、桌面上没有窗口时：Agent 必须枚举到微信主窗口 HWND 才判定“在托盘”，优先发微信自己的 `Ctrl+Alt+W` 恢复；失败再用 pywin32 `ShowWindowAsync` 唤出已有窗口，绝不执行 exe。若只有 Weixin.exe 进程、没有任何窗口（退出后的残留进程），按“未运行”处理并自动启动微信（单实例，不会出现第二个可登录窗口）；界面实时显示每一步进度和已等待秒数
- [ ] 读取期间界面不再像卡死：WebSocket 推送 `wechat.capture.progress`，显示“正在查看微信窗口/唤醒微信/识别文字/右键/复制/生成预览”
- [ ] 内置 skill 已安装：`vendor/desktop-skill/node_modules/@zavora-ai/computer-use-mcp` 存在；开发机执行过 `npm run prepare:desktop-skill`
- [ ] 对照日志确认桌面动作来自 MCP skill（`app.desktop.wechat_text` 只做编排），不是 pywin32 自带点击
- [ ] 125%/150% 缩放、多显示器、深色模式下重试；微信升级后按同一清单回归
- [ ] 若使用“独立聊天窗口”打开文件传输助手，确认自动化仍能定位（当前实现按主窗口标题/面积选择窗口）

**目录监听/收件箱**

```powershell
$env:DIDI_PRINT_WATCH="1"
python -m app
# 另一个窗口：把 PDF/图片复制到 backend\data\inbox
```

- [ ] 文件写入完成后约 3 秒内入库，文件列表出现
- [ ] 同一文件第二次放入不重复（SHA-256）
- [ ] `.dat` 被拒绝并记录中文警告；不修改、不删除源文件
- [ ] `sim/fake_wechat` 也可作为测试目录：在 `config.yaml` 里把 `wechat.inbox_dir` 指向它

> 注意：示例配置的 `watch_dirs` 指向真实微信目录；在本机没有数据时会显示“未检测到”。开发检查优先用收件箱，避免误扫真实文件。

**异常/安全**

- [ ] 直接访问 `/api/files/<不存在>` 返回 404
- [ ] 聊天接口为空消息返回 422
- [ ] 上传/入库伪装扩展名（`.pdf` 内容不是 `%PDF-`）被拒绝（当前没有上传 API，用 watcher 或 `pytest tests/unit/test_sniff.py`）
- [ ] `lan_only` 中间件：非私网 IP 返回 403（本机需伪造客户端地址，后续可加测试）
- [ ] 日志不出现 API Key；`DIDI_PRINT_LOG_JSON=1` 输出 JSON 行

### 4.3 本机真机检查（HP LaserJet M1005 已连接）

本机可用于验证的能力：

```powershell
Get-Printer | Format-Table Name, DriverName, PortName, PrinterStatus
Get-PrintConfiguration -PrinterName "Microsoft Print to PDF" | Format-List
Get-ChildItem C:\Windows\Fonts -Filter "Noto*" | Select-Object -First 10 Name
```

- [ ] Office 2016 可用：Word COM 转换一个真实 DOCX，打开生成的 PDF 检查版式（当前 `DocPipeline` 的 `auto` 会优先 LibreOffice，若无则 Word COM；可配置 `converter.backend: word-com`）
- [ ] LibreOffice portable：本机尚未安装；下一轮可装到 `vendor/LibreOffice`，对比 Word COM 的中文版式
- [ ] Edge headless 注音 PDF：已用《静夜思》验证，重新回归 `content/studio.py` + `renderer/edge_pdf.py`
- [ ] 字体嵌入：检查 PDF 预览中中文、拼音声调不缺失
- [x] `Windows` 后端：`config.yaml` 已切到 `print.backend: windows`，`printer_name` 显式填 `HP LaserJet M1005`；`/api/printers` 返回在线、A4、黑白、无自动双面（2026-11-26）。
- [x] SumatraPDF：3.6.1 便携版已放入 `vendor/SumatraPDF/SumatraPDF.exe`（2026-11-26），Windows 后端可 `submit`。
- [x] HP LaserJet M1005：USB001 在线；多次实测 SumatraPDF → Windows 队列 → 出纸（含 API 直打）。注意系统默认打印机是 `Microsoft Print to PDF`，配置不能留空。
- [x] 查询开销：单次 PowerShell 状态查询约 1.5 秒；后端已做能力 60 秒/状态 10 秒缓存并串行化查询，避免界面每 15 秒刷新时重复启动 PowerShell。打印监控仍强制实时查询。
- [x] 完成判定：提交后轮询 Windows 队列，队列清空 → `completed`，并推送 WebSocket `print.updated`（2026-11-26 实测）。
- [x] 脱机/缺纸/卡纸：Windows 后端在提交前预检并返回中文错误；已有单测覆盖，真机脱机/缺纸尚未人为制造。
- [ ] DPAPI：`app/utils/windows.py` 的加解密已做过本机 roundtrip；**尚未把密钥存储流程接入 Agent 配置**，下一轮再做
- [ ] 微信：本机尚无真实消息目录；后续登录测试账号，验证自动下载、路径、图片清晰度、`.dat` 样本
- [ ] DeepSeek：**发起真实搜索/对话前先确认费用与授权**；当前未做 live 调用
- [ ] Electron 实机：`npm run dev` 检查窗口、后端自动拉起、单实例、退出后 Python 进程是否结束；`DIDI_PRINT_KIOSK=1` 检查全屏
- [ ] 打包：`npm run build:backend` + `npm run dist` 均未实测；执行前先确认 `backend/.venv` 已安装 `.[packaging]` 和 vendor 二进制

**Word COM 快速验证片段**

```powershell
cd backend
.\.venv\Scripts\python.exe -c "from app.docpipe.word_com import WordComConverter; print(WordComConverter().available())"
```

真实转换建议加一个测试 DOCX 到 `sim/fixtures/`，输出到临时目录后打开检查。

---

## 5. 代码地图

### 后端

- `backend/app/config.py`：YAML + pydantic 校验；`data_path`、`inbox_path`、`mock_printer_path`；环境变量覆盖。
- `backend/app/main.py` / `__main__.py`：uvicorn 入口。
- `backend/app/runtime.py`：服务装配（DB、仓储、打印、内容、Agent、watcher、事件总线）。
- `backend/app/web/app.py`：FastAPI 创建、lifespan、LAN guard、SPA 静态兜底。
- `backend/app/web/routes/`：health/files/chat/print_jobs/system。
- `backend/app/agent/service.py`：规则优先 → LLM → 失败回退；确认/取消/状态/预览/打印编排。
- `backend/app/agent/rules.py`：确定性指令解析（份数、颜色、双面、纸张、文件指代）。
- `backend/app/agent/state.py`：会话状态机与确认令牌（10 分钟 TTL，文件/参数变化失效）。
- `backend/app/agent/tools.py`：7 个白名单工具：`list_recent_files`、`get_file_info`、`get_printer_status`、`prepare_print`、`cancel_pending`、`get_help`、`search_poems`。
- `backend/app/agent/brain.py`、`model.py`：PydanticAI Agent 装配、DeepSeek Provider。
- `backend/app/storage/`：SQLite schema、文件/任务/消息仓储。
- `backend/app/ingest/`：白名单/魔数校验、SHA-256 去重、工作区复制。
- `backend/app/watcher/`：微信目录探测、稳定检测、收件箱、事件 → 入库；`.dat` 明确拒绝。
- `backend/app/imagepipe/`：`editor_agent.py` 视觉 Agent（分类/旋转/裁剪/拆页/增强/裁剪四角验收）；`edit_plan.py` 可复现编辑计划与状态；`edit.py` 确定性渲染、局部图、指标；`review_service.py` 入库即队列、草稿落库与 `file.updated` 事件；`analysis.py`/`adjust.py` 保留为本地检测工具与旧渲染/A4 排版；`pipeline.py` 按 Agent 计划打印合成。
- `backend/app/docpipe/`：Word COM / LibreOffice / Remote / Mock 转换，PDF 分析。
- `backend/app/content/`：古诗搜索（PydanticAI WebSearch）、拼音校正、注音模板、缓存。
- `backend/app/renderer/`：Jinja2 模板、Edge `--print-to-pdf`、PyMuPDF 缩略图。
- `backend/app/printing/`：后端协议、Mock、Windows/SumatraPDF、能力查询、串行提交/幂等。
- `backend/app/printing/prepare.py`：多文件（PDF/图片/Word）按顺序合成单一 PDF、页码、横竖向旋转。
- `backend/app/content/custom.py`：通用定制打印 Agent（自然语言 → 结构化文档块；工具 `search_web`）。
- `backend/app/content/wechat_text.py`：文件传输助手原文 → 「微信文字」CustomDocument（只按空行切段、不改写原文）。
- `backend/app/desktop/wechat_text.py`：确定性桌面 Agent。启动内置 `computer-use-mcp` MCP skill（loopback HTTP），通过 MCP 工具完成找窗口/截图/右键/点击/读剪贴板/恢复鼠标与前台；Windows OCR 只校验右键菜单文字。只读、不注入、不发送消息，绝不启动第二个微信实例。
- `electron/desktop-skill/package.json`、`scripts/prepare-desktop-skill.mjs`：把 MIT 许可的 `@zavora-ai/computer-use-mcp` + win32 原生模块安装到 `vendor/desktop-skill`，随 electron-builder `vendor` 资源分发；不依赖 Claude Code/Codex/Node 外部安装。
- `backend/app/content/templates/document.html`：通用文档块渲染（标题/段落/列表/表格/注音/田字格/分页）。
- `backend/app/web/routes/content.py`：古诗检索、旧注音接口、通用定制 Agent 接口、预览与打印。
- `backend/app/ops/cleanup.py`：保留策略清理（尚未调度）。

### 前端/Electron

- `frontend/src/views/HomeView.vue`：首页布局与交互（原型的主要对照对象；固定视口、模块内滚动）。
- `frontend/src/views/ContentView.vue`：定制打印第二页（Agent 对话、文档预览、打印参数）。
- `frontend/src/stores/app.ts`：文件、状态、消息、任务、WebSocket、打印确认动作。
- `frontend/src/api/client.ts`：REST 客户端与错误中文转换。
- `frontend/src/components/`：Sidebar、FileCard、FilePreview、PrintOptionsPanel、`ImageReviewModal`（图片检查单：AI 结果/用原图/重新优化/手动旋转/拆分/四角）、`PrintPendingModal`（打印时 AI 未完成：等待/直接打印）。
- `frontend/src/components/FilePreview.vue`：图片“AI 整理后/原图”切换、AI 状态摘要、质量提示与调整入口。
- `frontend/src/components/ImageCollectionModal.vue`：图片集摘要、检查图片入口、逐张“建议看看”标记。
- `frontend/src/views/HomeView.vue`：图片打印前确认门（“打印前看一眼”）与图片检查单编排。
- `frontend/src/stores/app.ts`：图片状态、隐藏非学习内容、打印等待/直接打印流程。
- `frontend/src/assets/proto/`：从 `docs/原型图-v1.png` 切出的品牌、吉祥物、底部插画与文件图标。
- `frontend/vite.config.ts`：构建输出到 `backend/app/web/static`；开发代理 `/api`、`/ws`。
- `electron/main.ts`：单实例、启动/守护 Python 后端、准备健康检查、加载 Vite/生产页面、退出时结束后端。
- `electron/preload.ts`：最小 contextBridge API（运行时信息、退出）。

### 脚本/素材

- `scripts/seed-demo.py`：生成 PDF/图片/DOCX 并入库。
- `scripts/mock-print-demo.py`：注入 Mock 状态并提交打印任务，验证落库/记录页。
- `scripts/collect-home-env.ps1`：家庭电脑环境采集。
- `scripts/build-backend.ps1`：PyInstaller onedir 构建（已实测；含 pydantic_ai/genai-prices 元数据，PowerShell 5.1 需 UTF-8 BOM）。
- `sim/fake_wechat/`、`sim/fixtures/`、`sim/printer_state.example.json`：测试素材位置。

---

## 6. 调试与常见问题

| 现象 | 检查 |
|---|---|
| 页面打不开/只有 JSON | 未执行 `npm run build:web`；开发请用 5173，生产构建后 8080 才有页面 |
| 前端 API 404 | Vite 代理端口与后端端口不一致；检查 `DIDI_PRINT_PORT`/`DIDI_PRINT_BACKEND_URL` |
| Electron 提示“后台服务未能启动” | 检查 `backend/.venv`、依赖、8080 被占用；用 `DIDI_PRINT_DEVTOOLS` 看渲染日志；后端日志在 `backend/data/logs/didi-print.log` |
| Electron 二进制缺失 | 设置 `ELECTRON_MIRROR` 后 `npx install-electron` |
| health 显示 `llm=false` | `DEEPSEEK_API_KEY` 未设置，或 `agent.enabled=false`；规则功能仍应可用 |
| `POST /api/print/jobs` 422 | 打印准备失败（Word 转换/加密 PDF/页码等），响应 `detail` 是中文原因 |
| 定制打印提示“联网搜索不可用” | 检查 `DEEPSEEK_API_KEY`、余额、`api.deepseek.com` 可达性；也可以直接让 Agent 生成不依赖检索的内容 |
| 文件卡片出现但缩略图空白 | 首屏懒加载/截图时序；在浏览器确认；Word 不提供缩略图（409） |
| 收件箱文件不出现 | 后端是否用 `DIDI_PRINT_WATCH=1`；文件大小是否稳定；扩展名是否在白名单 |
| `.dat` 不出现 | 4.x V1/V2 已支持；`wxgf` 实况照片需 ffmpeg（`wechat.ffmpeg_path` 或 PATH）；3.x 仍需真机样本 |
| 数据在哪 | 默认 `backend/data`（可用 `DIDI_PRINT_DATA_DIR` 覆盖）；DB `didi-print.db`、日志 `logs/`、工作区 `workspace/`、预览 `previews/`、Mock `mock_printer/` |
| API 文档 | `/docs`（Swagger），生产也启用；后续可加开关 |

---

## 7. 下一步建议

1. **UI 逐项对照原型验收（用户负责视觉）**：重点看侧栏品牌/底部插画、Hero 吉祥物边缘、文件卡图标、参数卡与绿色动作卡在 1440×900 和手机尺寸下的比例。
2. **定制打印 Agent 打磨**：根据真实使用补充块类型（如需图片/表格更复杂版式）、失败重试与超时提示、来源展示、历史记录；注意每次生成都会产生 LLM/Search API 费用。
3. **图片检测真机校准**：用真实作业照片（倾斜/阴影/桌面背景/双页/HEIC）记录误裁、漏裁、双页误判和低配耗时，调整 `analysis.py` 阈值；回归打印样张。重点保证“误裁率为 0”。
4. **Windows 打印收尾**：真机出纸与完成判定已验收（2026-11-26）；剩余取消任务（SumatraPDF 无 job id）、多份/纸张回归、脱机与缺纸的人为演练。
5. 打开 watcher 默认策略（部署时）并做收件箱/微信真实样本验证；处理 `.dat` 样本。
6. Word COM 与 LibreOffice portable 各转真实作业，做版式对比；确认 Word 转换耗时和失败提示。
7. 接入 PIN 配对与设备令牌；给 `/docs`、静态接口加访问策略。
8. Electron 分发：代码签名、开机自启/看门狗、更新签名与回滚（安装包本体已能构建并启动）。
9. 移动端细节：底部状态栏、定制打印聊天区滚动、输入法遮挡。

---

## 8. Git 与交接约定

- 初始提交：`a3e3ff5`；本文件提交后工作树应为 clean。
- 不要提交：`backend/config.yaml`、`.env`、API Key、`data/`、测试作业原文、`node_modules`、`.venv`、构建产物。
- 提交信息建议沿用 conventional commits；Claude Code 提交需带 `Co-Authored-By: Claude Code <noreply@anthropic.com>`。
- 下一轮开始时先跑第 3 节命令确认基线，再开始改代码。
- 如果新增/修改配置字段，同步 `backend/config.example.yaml`、`backend/app/config.py` 和本文件第 2 节状态表。

## 9. 待确认/外部依赖

- 家中打印机是否 HP LaserJet M1005；彩色/双面/纸张能力。
- 真实作业照片样本（倾斜/阴影/双页/HEIC），用于校准图片检测阈值。
- 家里微信版本、实际数据目录、自动下载开关、家长群文件噪音。
- 家长手机系统（iOS/Android）、是否接受局域网书签/扫码。
- DeepSeek 账号额度与 Search API 权限：已验证 `POST /v1/tools/search` 可用；官方计费为每 1000 次成功请求 5 元，另有模型 token 费用，QPS 100。
- 定制打印 Agent 每次生成都会调用 LLM；需要确认可接受的使用频率与费用。
- 是否安装 Tailscale/ZeroTier 做可选远程运维；不做端口映射。
- LibreOffice portable 版本与低配电脑转换耗时。
