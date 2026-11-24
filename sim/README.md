# 模拟与测试素材

- `fake_wechat/`：模拟“微信接收目录”。测试时把 PDF/Word/图片放进来，配合
  `DIDI_PRINT_WATCH=1` 或后续的模拟投放脚本验证监听链路。
- `fixtures/`：真实作业样张、异常文件（损坏 PDF、零字节、伪装扩展名、含宏文档）、
  拍摄照片（倾斜/阴影/反光/双页）。
- `mock_printer/`：Mock 打印后端的临时输出位置占位；实际运行目录由
  `config.yaml` 的 `print.mock_dir` 决定（默认 `backend/data/mock_printer`）。
- `printer_state.example.json`：把它复制为
  `backend/data/mock_printer/printer_state.json`，可注入脱机/缺纸/卡纸/墨粉低。
  运行中的 MockPrinter 会在首次启动时自动创建 online 状态文件。

注意：测试素材中可能包含真实作业信息，提交到仓库前请确认已脱敏。
