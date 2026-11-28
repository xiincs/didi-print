# 第三方组件与许可证

本项目自身以 AGPL-3.0-only 发布。下面的组件由项目使用或随安装包分发，各自保留原许可证。这里只是汇总，不替代各组件的许可证原文；分发安装包前请按对应许可证履行义务。

## 随安装包分发的组件

| 组件 | 版本/位置 | 许可证 | 说明 |
|---|---|---|---|
| PyMuPDF | `backend` 依赖 | AGPL-3.0 或 Artifex 商业授权 | PDF 解析、渲染、合并。AGPL 要求分发衍生作品时提供对应源码；商业闭源分发需购买 Artifex 商业授权。 |
| SumatraPDF | `vendor/SumatraPDF` | GPLv3 | Windows 打印后端通过命令行调用。分发二进制时需提供许可证和对应源码获取方式。 |
| LibreOffice | `vendor/LibreOffice` | MPL-2.0 / LGPL-3.0 | Word/PPT/Excel 转 PDF。分发时保留许可证与源码获取方式。 |
| @zavora-ai/computer-use-mcp | `vendor/desktop-skill` | MIT | 微信桌面自动化 skill。 |
| Electron | 安装包运行时 | MIT | 同时包含 Chromium/Node.js 及其第三方许可证，见 Electron 发行包内的 `LICENSE` 与 `LICENSES.chromium.html`。 |

`vendor/` 下的二进制默认不提交到 Git；公开仓库只包含源码和打包脚本。你自己构建并分发安装包时，需要同时满足上述许可证。

## 主要 Python 依赖

| 依赖 | 许可证 |
|---|---|
| FastAPI | MIT |
| Starlette | BSD-3-Clause |
| Uvicorn | BSD-3-Clause |
| Pydantic / pydantic-settings | MIT |
| PydanticAI | MIT |
| PyYAML | MIT |
| watchdog | Apache-2.0 |
| Pillow | HPND |
| pillow-heif | BSD-3-Clause |
| OpenCV (opencv-python-headless) | Apache-2.0 |
| NumPy | BSD-3-Clause |
| PyMuPDF | AGPL-3.0 / 商业双授权 |
| pikepdf | MPL-2.0 |
| img2pdf | LGPL-3.0 |
| pypinyin | MIT |
| Jinja2 | BSD-3-Clause |
| httpx | BSD-3-Clause |
| python-multipart | Apache-2.0 |
| pycryptodome | BSD-2-Clause |
| psutil | BSD-3-Clause |
| MCP Python SDK | MIT |
| pywin32 | PSF-2.0 |

## 主要前端/Electron 依赖

| 依赖 | 许可证 |
|---|---|
| Vue | MIT |
| Pinia | MIT |
| vue-router | MIT |
| Vite | MIT |
| TypeScript | Apache-2.0 |
| Electron | MIT |
| electron-builder | MIT |
| @fontsource-variable/inter（Inter 字体） | SIL Open Font License 1.1 |

## 说明

- 依赖版本以 `backend/pyproject.toml`、`package.json`、`frontend/package.json` 和 lockfile 为准。
- 如果你替换了 PyMuPDF 或 SumatraPDF，请同步更新本文件和 README 的许可证说明。
- 本项目不包含微信客户端、腾讯字体、教材扫描件或其他未授权内容。示例图片和原型图仅用于演示。
