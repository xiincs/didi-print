"""本机桌面自动化（仅 Windows）：用户主动触发的只读操作。"""

from app.desktop.wechat_text import (
    WechatDesktopReader,
    WechatTextError,
)

__all__ = ["WechatDesktopReader", "WechatTextError"]
