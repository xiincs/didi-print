# 第三方可执行文件（可选）

打包时会把本目录整体复制到 Electron 的 `resources/vendor`。二进制文件体积较大，
默认不提交到 Git；请按部署机需要放入：

- `SumatraPDF/SumatraPDF.exe`：Windows 真实打印后端使用；也可用配置
  `print.sumatra_path` 指向别处。
- `LibreOffice/`：LibreOffice portable，家里默认的 DOC/DOCX → PDF 转换器。
  典型路径：`vendor/LibreOffice/program/soffice.exe`。

也可以不放在这里，而是在 `backend/config.yaml` 中填写绝对路径。
不要把安装包、许可证文件或字体未授权的内容提交到仓库。

分发包含这些二进制的安装包前，请阅读仓库根目录的
`THIRD_PARTY_NOTICES.md`，并按 SumatraPDF（GPLv3）、LibreOffice（MPL/LGPL）
和 PyMuPDF（AGPL/商业双授权）的许可证履行义务。
