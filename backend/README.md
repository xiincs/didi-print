# 滴滴打印后端

FastAPI + PydanticAI 的本地服务；完整项目说明见仓库根目录的 `README.md`。

本项目以 AGPL-3.0-only 发布；第三方组件与分发注意事项见仓库根目录的 `THIRD_PARTY_NOTICES.md`。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
copy config.example.yaml config.yaml
python -m app
```

- 开发启动：`python -m app`（默认 http://127.0.0.1:8080）
- 健康检查：`/healthz`
- API 文档：`/docs`
- 测试：`pytest`

密钥只从环境变量读取：

```powershell
$env:DEEPSEEK_API_KEY = "sk-..."
```
