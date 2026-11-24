"""微信图片缓存（.dat）解码适配层。

风险提示（见需求 5.1.4 / R1）：
- 微信 3.x 的图片缓存常见单字节 XOR，需用真实样本验证；
- 微信 4.x 的存储结构与加密方式不同，必须在开发机用测试账号实测。

本模块故意不猜测算法：在实测通过前，任何 .dat 都明确拒绝并引导家人
发送原图或使用收件箱，避免把“看起来能解码”的错误图片打印出来。
"""

from __future__ import annotations

from pathlib import Path


class DatDecodeError(ValueError):
    """无法安全解码 .dat，消息可展示给家人。"""


class DatImageDecoder:
    """后续按微信版本实现；接口保持稳定。"""

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled

    @staticmethod
    def looks_like_wechat_dat(path: Path) -> bool:
        return path.suffix.lower() == ".dat"

    def decode(self, source: Path, destination: Path) -> Path:
        if not self.enabled:
            raise DatDecodeError("微信图片解码已关闭，请发送原图或使用收件箱。")
        raise DatDecodeError(
            "微信图片缓存（.dat）解码尚未通过真机验证。"
            "请让老师/家人发送原图，或把文件复制到打印收件箱。"
        )
