"""开发机 Word COM 对照后端。

只适用于 Windows 且已安装 Microsoft Word。禁止宏；转换在独立临时目录中完成。
家里低配电脑默认用 LibreOffice，不依赖 Word。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from app.docpipe.base import ConverterError, ConverterUnavailable

logger = logging.getLogger(__name__)

_WD_FORMAT_PDF = 17
_MsoAutomationSecurityForceDisable = 3


class WordComConverter:
    name = "word-com"

    def available(self) -> bool:
        if os.name != "nt":
            return False
        try:
            import win32com.client  # noqa: F401
        except ImportError:
            return False
        return True

    def convert(self, source: Path, output_dir: Path, timeout_seconds: int) -> Path:
        if not self.available():
            raise ConverterUnavailable("当前环境没有可用的 Word COM。")
        output_dir.mkdir(parents=True, exist_ok=True)
        destination = (output_dir / f"{source.stem}.pdf").resolve()

        try:
            import pythoncom
            import win32com.client
        except ImportError as exc:
            raise ConverterUnavailable("缺少 pywin32，无法使用 Word COM。") from exc

        pythoncom.CoInitialize()
        word = None
        document = None
        try:
            word = win32com.client.DispatchEx("Word.Application")
            word.Visible = False
            word.DisplayAlerts = 0
            word.AutomationSecurity = _MsoAutomationSecurityForceDisable
            document = word.Documents.Open(
                str(source.resolve()),
                ReadOnly=True,
                AddToRecentFiles=False,
                ConfirmConversions=False,
            )
            document.SaveAs(str(destination), FileFormat=_WD_FORMAT_PDF)
        except Exception as exc:
            raise ConverterError(f"Word 转换失败：{exc}") from exc
        finally:
            if document is not None:
                try:
                    document.Close(False)
                except Exception:
                    logger.debug("关闭 Word 文档失败", exc_info=True)
            if word is not None:
                try:
                    word.Quit()
                except Exception:
                    logger.debug("退出 Word 失败", exc_info=True)
            pythoncom.CoUninitialize()

        if not destination.is_file():
            raise ConverterError("Word 转换失败：没有生成 PDF。")
        return destination
