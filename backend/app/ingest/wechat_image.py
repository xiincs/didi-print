"""本地解码微信 4.x 图片缓存（V1/V2 .dat）。

微信 PC 端收到的图片不在普通目录里，而是保存在::

    <账号>/msg/attach/<会话>/<YYYY-MM>/Img/<md5>{,_h,_t}.dat

V2 容器结构（V1 只有固定 AES 密钥不同）::

    [6B 魔数][4B aes_size][4B xor_size][1B 填充]
    [AES-128-ECB 密文，含首块 16B + aes_size 字节]
    [中间明文]
    [尾部单字节 XOR 密文]

AES 密钥按账号本地推导，不联网、不读微信聊天数据库：

    xor_key = uin & 0xFF
    md5(str(uin))[:4] == 账号目录名后缀（如 wxid_xxx_0e42）
    aes_key = md5(f"{uin}{wxid}").hexdigest()[:16]

同一张图通常有三种变体：``_h`` 原图、无后缀压缩图、``_t`` 缩略图。
打印优先使用原图；``wxgf``（实况/表情容器）暂不支持。所有操作只读微信
原文件，解码结果写入 Agent 自己的临时目录。
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import struct
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from Crypto.Cipher import AES
from Crypto.Util import Padding
from PIL import Image

logger = logging.getLogger(__name__)

V2_MAGIC = b"\x07\x08V2\x08\x07"
V1_MAGIC = b"\x07\x08V1\x08\x07"
_V1_AES_KEY = b"cfcd208495d565ef"
_MIN_THUMB_LONG_EDGE = 600
_VARIANT_SUFFIXES = ("_h", "", "_t")
_KEY_CACHE_VERSION = 1


class WechatImageError(RuntimeError):
    """微信图片缓存无法解码；消息可直接展示。"""


@dataclass(frozen=True)
class ImageKeys:
    aes_key: bytes
    xor_key: int


@dataclass(frozen=True)
class DecodedImage:
    data: bytes
    format: str
    name: str
    mtime: float
    source: Path


def image_format(blob: bytes) -> str:
    """返回 jpg/png/gif/webp/wxgf/bin。"""
    if blob.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if blob.startswith(b"GIF8"):
        return "gif"
    if blob.startswith(b"RIFF") and blob[8:12] == b"WEBP":
        return "webp"
    if blob.startswith(b"wxgf"):
        return "wxgf"
    return "bin"


def decode_dat_bytes(data: bytes, keys: ImageKeys) -> tuple[bytes, str]:
    """解码一个 V1/V2 .dat，返回 (图片字节, 扩展名)。"""
    sig = data[:6]
    if sig not in (V2_MAGIC, V1_MAGIC):
        raise WechatImageError("不是微信 V1/V2 图片缓存")
    if len(data) < 31:
        raise WechatImageError("图片缓存不完整")
    aes_size, xor_size = struct.unpack_from("<LL", data, 6)

    aes_key = _V1_AES_KEY if sig == V1_MAGIC else keys.aes_key
    if len(aes_key) != 16:
        raise WechatImageError("图片密钥无效")

    aligned = aes_size
    aligned -= ~(~aligned % 16)
    if aligned <= 0 or 15 + aligned > len(data):
        raise WechatImageError("图片缓存长度异常")
    try:
        dec_aes = Padding.unpad(
            AES.new(aes_key, AES.MODE_ECB).decrypt(data[15 : 15 + aligned]),
            AES.block_size,
        )
    except ValueError as exc:
        raise WechatImageError("图片密钥不正确") from exc

    offset = 15 + aligned
    raw_end = len(data) - xor_size
    if raw_end < offset:
        raise WechatImageError("图片缓存长度异常")
    raw = data[offset:raw_end]
    xor = bytes(byte ^ keys.xor_key for byte in data[raw_end:])
    blob = dec_aes + raw + xor

    fmt = image_format(blob)
    if fmt == "wxgf":
        raise WechatImageError("这张是微信实况/表情图片，暂不支持")
    if fmt not in {"jpg", "png", "gif", "webp"}:
        raise WechatImageError("图片解码后不是常见图片格式")
    return blob, fmt


def _variant_paths(base: Path) -> list[Path]:
    return [base.with_name(f"{base.stem}{suffix}.dat") for suffix in _VARIANT_SUFFIXES]


def _long_edge(blob: bytes) -> int:
    try:
        with Image.open(io.BytesIO(blob)) as image:
            return max(image.size)
    except Exception:
        return 0


def _to_png(blob: bytes) -> bytes:
    """GIF/WebP 统一转成 PNG，保证后续校验和预览只处理常见格式。"""
    with Image.open(io.BytesIO(blob)) as image:
        image.seek(0)
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, "PNG")
        return buffer.getvalue()


def _decoded_name(base: Path, fmt: str, mtime: float) -> str:
    stamp = datetime.fromtimestamp(mtime).strftime("%Y%m%d_%H%M%S")
    token = hashlib.sha1(str(base).encode("utf-8")).hexdigest()[:6]
    return f"微信图片_{stamp}_{token}.{fmt}"


def _account_dir(path: Path) -> Path | None:
    for parent in path.parents:
        if parent.name.lower() == "msg" and (parent.parent / "msg" / "attach").is_dir():
            return parent.parent
    return None


def _normalize_wxid(account_dir: Path) -> str | None:
    name = account_dir.name
    match = re.match(r"^(wxid_[^_]+)", name, re.IGNORECASE)
    if match:
        return match.group(1)
    match = re.match(r"^(.+)_([a-zA-Z0-9]{4})$", name)
    return match.group(1) if match else name or None


def _account_suffix(account_dir: Path) -> str | None:
    match = re.search(r"_([0-9a-fA-F]{4})$", account_dir.name)
    return match.group(1).lower() if match else None


@dataclass
class _Samples:
    templates: list[bytes] = field(default_factory=list)
    tails: list[tuple[int, int]] = field(default_factory=list)
    has_v1: bool = False


def _collect_samples(attach_dir: Path) -> _Samples:
    samples = _Samples()
    if not attach_dir.is_dir():
        return samples

    def _by_mtime(paths):
        def mtime(path: Path) -> float:
            try:
                return path.stat().st_mtime
            except OSError:
                return 0.0

        return sorted(paths, key=mtime, reverse=True)[:64]

    candidates = _by_mtime(attach_dir.glob("*/*/Img/*_t.dat"))
    if not candidates:
        candidates = _by_mtime(attach_dir.glob("*/*/Img/*.dat"))

    for path in candidates:
        try:
            with path.open("rb") as fp:
                head = fp.read(31)
                fp.seek(0, 2)
                size = fp.tell()
                fp.seek(max(0, size - 2))
                tail = fp.read(2)
        except OSError:
            continue
        if head[:6] == V2_MAGIC and len(head) >= 31:
            cipher = head[15:31]
            if cipher not in samples.templates:
                samples.templates.append(cipher)
            if len(tail) == 2:
                samples.tails.append((tail[0], tail[1]))
        elif head[:6] == V1_MAGIC:
            samples.has_v1 = True
    return samples


def _xor_key_candidates(tails: list[tuple[int, int]]) -> list[int]:
    """从缩略图尾字节推断单字节 XOR 密钥（JPEG/PNG 结束标记）。"""
    counts: dict[int, int] = {}
    for first, second in tails:
        for key, expected in (
            (first ^ 0xFF, 0xD9),  # JPEG EOI
            (first ^ 0x60, 0x82),  # PNG IEND 末两字节 60 82
        ):
            if second ^ key == expected:
                counts[key] = counts.get(key, 0) + 1
    return [key for key, _ in sorted(counts.items(), key=lambda item: item[1], reverse=True)]


def _looks_like_image_start(block: bytes) -> bool:
    return image_format(block) != "bin"


def _aes_key_works(key: bytes, templates: list[bytes]) -> bool:
    if len(key) != 16 or not templates:
        return False
    try:
        cipher = AES.new(key, AES.MODE_ECB)
        return all(_looks_like_image_start(cipher.decrypt(item)) for item in templates)
    except Exception:
        return False


def _find_uin_key(
    suffix: str,
    xor_key: int,
    wxid: str,
    templates: list[bytes],
    *,
    max_value: int = 2**32,
) -> tuple[int, bytes] | None:
    for uin in range(xor_key, max_value, 256):
        if hashlib.md5(str(uin).encode()).hexdigest()[:4] != suffix:
            continue
        key = hashlib.md5(f"{uin}{wxid}".encode()).hexdigest()[:16].encode("ascii")
        if _aes_key_works(key, templates):
            return uin, key
    return None


def derive_keys(account_dir: Path, *, max_value: int = 2**32) -> ImageKeys | None:
    """从本机账号信息推导图片密钥；不需要微信正在运行。"""
    attach_dir = account_dir / "msg" / "attach"
    samples = _collect_samples(attach_dir)
    suffix = _account_suffix(account_dir)
    wxid = _normalize_wxid(account_dir)

    xor_candidates = _xor_key_candidates(samples.tails)
    if samples.templates and suffix and wxid:
        for xor_key in xor_candidates:
            found = _find_uin_key(
                suffix, xor_key, wxid, samples.templates, max_value=max_value
            )
            if found is not None:
                _, aes_key = found
                return ImageKeys(aes_key=aes_key, xor_key=xor_key)

    if samples.has_v1:
        return ImageKeys(
            aes_key=_V1_AES_KEY,
            xor_key=xor_candidates[0] if xor_candidates else 0x88,
        )
    return None


class WechatImageDecoder:
    """按账号缓存图片密钥，并把 .dat 解成可入库的图片。"""

    _RETRY_SECONDS = 600.0

    def __init__(self, cache_path: Path) -> None:
        self._cache_path = cache_path
        self._keys: dict[str, ImageKeys] = {}
        self._failed: dict[str, float] = {}
        self._lock = threading.Lock()

    def decode_base(self, base: Path) -> DecodedImage | None:
        account = _account_dir(base)
        if account is None:
            return None
        keys = self._keys_for(account)
        if keys is None:
            return None

        for variant in _variant_paths(base):
            if not variant.is_file():
                continue
            try:
                blob, fmt = decode_dat_bytes(variant.read_bytes(), keys)
            except (OSError, WechatImageError):
                continue
            if variant.stem.endswith("_t") and _long_edge(blob) < _MIN_THUMB_LONG_EDGE:
                continue
            if fmt in {"gif", "webp"}:
                try:
                    blob = _to_png(blob)
                except Exception:
                    continue
                fmt = "png"
            try:
                mtime = variant.stat().st_mtime
            except OSError:
                mtime = time.time()
            return DecodedImage(
                data=blob,
                format=fmt,
                name=_decoded_name(base, fmt, mtime),
                mtime=mtime,
                source=variant,
            )
        return None

    # ---------- 密钥缓存 ----------

    def _keys_for(self, account_dir: Path) -> ImageKeys | None:
        cache_key = os.path.normcase(str(account_dir))
        with self._lock:
            cached = self._keys.get(cache_key)
            if cached is not None:
                return cached
            failed_at = self._failed.get(cache_key)
            if failed_at is not None and time.time() - failed_at < self._RETRY_SECONDS:
                return None
            self._failed.pop(cache_key, None)

            from_cache = self._load_cache().get(cache_key)
            if from_cache is not None and self._cache_valid(account_dir, from_cache):
                self._keys[cache_key] = from_cache
                return from_cache

            logger.info("正在推导微信图片密钥: %s", account_dir.name)
            derived = derive_keys(account_dir)
            if derived is None:
                self._failed[cache_key] = time.time()
                logger.warning(
                    "未能推导微信图片密钥，%s 的图片暂不会入库；文档不受影响。",
                    account_dir.name,
                )
                return None
            self._keys[cache_key] = derived
            self._save_cache(cache_key, derived)
            logger.info("微信图片密钥已就绪: %s", account_dir.name)
            return derived

    def _cache_valid(self, account_dir: Path, keys: ImageKeys) -> bool:
        samples = _collect_samples(account_dir / "msg" / "attach")
        return _aes_key_works(keys.aes_key, samples.templates) or samples.has_v1

    def _load_cache(self) -> dict[str, ImageKeys]:
        try:
            payload = json.loads(self._cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if payload.get("version") != _KEY_CACHE_VERSION:
            return {}
        result: dict[str, ImageKeys] = {}
        for key, value in (payload.get("accounts") or {}).items():
            try:
                result[key] = ImageKeys(
                    aes_key=bytes.fromhex(value["aes_key"]),
                    xor_key=int(value["xor_key"]),
                )
            except (KeyError, TypeError, ValueError):
                continue
        return result

    def _save_cache(self, cache_key: str, keys: ImageKeys) -> None:
        try:
            payload = json.loads(self._cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {"version": _KEY_CACHE_VERSION, "accounts": {}}
        payload.setdefault("accounts", {})[cache_key] = {
            "aes_key": keys.aes_key.hex(),
            "xor_key": keys.xor_key,
        }
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            temp = self._cache_path.with_suffix(".tmp")
            temp.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            temp.replace(self._cache_path)
        except OSError:
            logger.debug("写入微信图片密钥缓存失败", exc_info=True)
