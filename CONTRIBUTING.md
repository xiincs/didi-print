# 贡献指南

感谢愿意一起改这个项目。这个仓库主要面向 Windows 家庭打印场景，改动前请先确认不会破坏“家人点一下就能打印”的主链路。

## 开发环境

- Windows 10/11（主要开发和验收平台）
- Python 3.13
- Node.js 24
- 可选：Microsoft Edge（HTML → PDF）、LibreOffice（Word/PPT/Excel → PDF）、SumatraPDF（真实打印）
- 没有真实打印机时，用 Mock 后端即可跑通业务逻辑

## 本地启动

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
copy config.example.yaml config.yaml
python -m app
```

```powershell
npm install
npm run dev
```

## 提交前检查

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
pytest -q
ruff check app tests run_backend.py ..\scripts\seed-demo.py ..\scripts\mock-print-demo.py
```

```powershell
npm --prefix frontend run typecheck
npm --prefix frontend run build
```

如果改动涉及图片 Agent 或微信桌面自动化，请补充真实场景的回归说明（样本类型、步数、耗时、失败情况），不要只贴单元测试结果。

## 代码约定

- 只在 `main` 上开发，不新建长期分支。PR 可以用短分支，合并后删除。
- 提交信息用 conventional commits，例如 `fix(image): 修复裁剪越界`。
- 配置字段必须同步 `backend/app/config.py`、`backend/config.example.yaml`，必要时同步 `backend/config.packaged.yaml` 和文档。
- 新增模型调用或工具时，先写清楚工具返回什么、失败怎么兜底、用户看到什么。
- 不要把“针对某个样本”的坐标或规则写进提示词；优先补工具和验收信息。

## 隐私与安全

提交前确认：

- 不提交 `backend/config.yaml`、`.env`、API Key、`vendor/app-secrets.json`。
- 不提交真实作业、微信聊天截图、真实 `.dat` 样本、带个人信息的日志或数据库。
- 测试素材请用合成数据或已脱敏文件；截图里不要出现姓名、学校、群名、手机号。
- 不提交 `vendor/` 下的第三方二进制，除非你确认许可证允许并同步更新 `THIRD_PARTY_NOTICES.md`。
- 微信桌面自动化只做用户主动触发的只读复制；不要加入发送、删除、转发、读取数据库或注入进程的逻辑。

安全问题请不要公开提 issue，按 [SECURITY.md](SECURITY.md) 报告。

## 许可证

提交代码即表示同意以 AGPL-3.0-only 授权你的贡献。若引入新依赖，请确认许可证与本项目兼容，并更新 `THIRD_PARTY_NOTICES.md`。
