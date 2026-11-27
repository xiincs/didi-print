from __future__ import annotations

import hashlib
import io
import struct
import subprocess
from pathlib import Path

import pytest
from Crypto.Cipher import AES
from PIL import Image

from app.ingest.wechat_image import (
    V1_MAGIC,
    V2_MAGIC,
    ImageKeys,
    WechatImageDecoder,
    WechatImageError,
    _account_dir,
    _find_uin_key,
    _hevc_offset,
    _normalize_wxid,
    _resolve_ffmpeg,
    _xor_key_candidates,
    decode_dat_bytes,
    decode_legacy_dat,
)

_KEY = b"0123456789abcdef"
_XOR = 0x5A


def _png(width: int = 64, height: int = 48, color=(255, 255, 255)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, "PNG")
    return buffer.getvalue()


def _v2_container(image: bytes, key: bytes = _KEY, xor: int = _XOR) -> bytes:
    """构造最小可解码 V2：AES 段只放 PKCS7 填充块，图片放中间明文。"""
    padding = AES.new(key, AES.MODE_ECB).encrypt(b"\x10" * 16)
    return V2_MAGIC + struct.pack("<LL", 0, 4) + b"\x00" + padding + image[:-4] + bytes(
        byte ^ xor for byte in image[-4:]
    )


def test_decode_v2_roundtrip():
    image = _png()
    blob, fmt = decode_dat_bytes(_v2_container(image), ImageKeys(_KEY, _XOR))

    assert fmt == "png"
    assert blob == image


def test_decode_v1_uses_fixed_key():
    image = _png()
    padding = AES.new(b"cfcd208495d565ef", AES.MODE_ECB).encrypt(b"\x10" * 16)
    data = V1_MAGIC + struct.pack("<LL", 0, 0) + b"\x00" + padding + image

    blob, fmt = decode_dat_bytes(data, ImageKeys(b"irrelevant-key", 0x88))

    assert fmt == "png"
    assert blob == image


def _v1_container(image: bytes) -> bytes:
    padding = AES.new(b"cfcd208495d565ef", AES.MODE_ECB).encrypt(b"\x10" * 16)
    return V1_MAGIC + struct.pack("<LL", 0, 0) + b"\x00" + padding + image


def test_account_dir_supports_wechat_3x_layout(tmp_path):
    account = tmp_path / "WeChat Files" / "wxid_test"
    dat = account / "FileStorage" / "MsgAttach" / "hash" / "Image" / "2026-11" / "abc.dat"

    assert _account_dir(dat) == account


def test_decode_base_wechat_3x_v1(tmp_path):
    account = tmp_path / "WeChat Files" / "wxid_test"
    img_dir = account / "FileStorage" / "Image" / "2026-11"
    img_dir.mkdir(parents=True)
    image = _png(64, 48)
    base = img_dir / "abc.dat"
    base.write_bytes(_v1_container(image))

    decoder = WechatImageDecoder(tmp_path / "keys.json")
    decoded = decoder.decode_base(base)

    assert decoded is not None
    assert decoded.format == "png"
    assert decoded.data == image


def _legacy_xor(image: bytes, key: int) -> bytes:
    return bytes(byte ^ key for byte in image)


def test_decode_legacy_xor_3x_png(tmp_path):
    account = tmp_path / "WeChat Files" / "wxid_test"
    img_dir = account / "FileStorage" / "MsgAttach" / "hash" / "Image" / "2026-11"
    img_dir.mkdir(parents=True)
    image = _png(64, 48)
    base = img_dir / "abc.dat"
    base.write_bytes(_legacy_xor(image, 0x5A))

    # 3.x 旧版 XOR 不需要账号密钥，独立于 msg/file 布局也能解。
    decoder = WechatImageDecoder(tmp_path / "keys.json")
    decoded = decoder.decode_base(base)

    assert decoded is not None
    assert decoded.format == "png"
    assert decoded.data == image


def test_decode_legacy_xor_3x_jpeg():
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), (255, 0, 0)).save(buffer, "JPEG")
    image = buffer.getvalue()
    blob, fmt = decode_legacy_dat(_legacy_xor(image, 0x37))

    assert fmt == "jpg"
    assert blob == image


def test_decode_legacy_rejects_non_image():
    with pytest.raises(WechatImageError):
        decode_legacy_dat(b"\x00" * 64)


def test_returns_wxgf_container_untouched():
    image = b"wxgf" + b"\x00" * 64
    data = _v2_container(image)

    blob, fmt = decode_dat_bytes(data, ImageKeys(_KEY, _XOR))

    assert fmt == "wxgf"
    assert blob == image


def test_hevc_offset_prefers_vps_over_false_start_code():
    blob = b"wxgf" + b"\x00\x00\x01\x08" + b"\x00\x00\x00\x01\x40\x01"

    assert _hevc_offset(blob) == 8


def test_hevc_offset_falls_back_to_parameter_set():
    blob = b"wxgf" + b"\x00\x00\x00\x01\x42\x01"

    assert _hevc_offset(blob) == 4


def test_hevc_offset_falls_back_to_any_start_code():
    blob = b"wxgf" + b"\x00\x00\x00\x01\x08\x01"

    assert _hevc_offset(blob) == 4


def test_decode_wxgf_with_ffmpeg(tmp_path, monkeypatch):
    ffmpeg = _resolve_ffmpeg()
    if ffmpeg is None:
        pytest.skip("ffmpeg 不可用")
    generated = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=64x48:rate=1",
            "-frames:v",
            "1",
            "-c:v",
            "libx265",
            "-f",
            "hevc",
            "pipe:1",
        ],
        capture_output=True,
    )
    if generated.returncode != 0 or not generated.stdout:
        pytest.skip("当前 ffmpeg 不能生成 HEVC")

    account = tmp_path / "wxid_test_0e42"
    img_dir = account / "msg" / "attach" / "session" / "2026-11" / "Img"
    img_dir.mkdir(parents=True)
    base = img_dir / "abc.dat"
    base.write_bytes(_v2_container(b"wxgf" + b"\x00" * 30 + generated.stdout))

    decoder = WechatImageDecoder(tmp_path / "keys.json", ffmpeg_path=ffmpeg)
    monkeypatch.setattr(decoder, "_keys_for", lambda _account: ImageKeys(_KEY, _XOR))

    decoded = decoder.decode_base(base)

    assert decoded is not None
    assert decoded.format == "png"
    assert decoded.source == base
    with Image.open(io.BytesIO(decoded.data)) as image:
        assert image.size == (64, 48)


def test_find_uin_key_from_account_suffix():
    uin = 9999
    xor = uin & 0xFF
    suffix = hashlib.md5(str(uin).encode()).hexdigest()[:4]
    wxid = "wxid_test"
    key = hashlib.md5(f"{uin}{wxid}".encode()).hexdigest()[:16].encode("ascii")
    template = AES.new(key, AES.MODE_ECB).encrypt(b"\xff\xd8\xff" + b"\x00" * 13)

    found = _find_uin_key(suffix, xor, wxid, [template], max_value=20000)

    assert found == (uin, key)


def test_normalize_wxid():
    assert _normalize_wxid(Path("wxid_fa95wvstql3e22_0e42")) == "wxid_fa95wvstql3e22"
    assert _normalize_wxid(Path("custom_account_abcd")) == "custom_account"


def test_xor_key_candidates_from_thumbnails():
    jpeg_key = 0xA6
    png_key = 0x55
    tails = [
        (0xFF ^ jpeg_key, 0xD9 ^ jpeg_key),
        (0xFF ^ jpeg_key, 0xD9 ^ jpeg_key),
        (0x60 ^ png_key, 0x82 ^ png_key),
    ]

    candidates = _xor_key_candidates(tails)

    assert candidates[0] == jpeg_key
    assert png_key in candidates


def test_decode_base_prefers_original_variant(tmp_path, monkeypatch):
    account = tmp_path / "wxid_test_0e42"
    img_dir = account / "msg" / "attach" / "session" / "2026-11" / "Img"
    img_dir.mkdir(parents=True)

    base = img_dir / "abc.dat"
    base.write_bytes(_v2_container(b"wxgf" + b"\x00" * 64))
    (img_dir / "abc_h.dat").write_bytes(_v2_container(_png(100, 80)))
    buffer = io.BytesIO()
    Image.new("RGB", (10, 10)).save(buffer, "PNG")
    (img_dir / "abc_t.dat").write_bytes(_v2_container(buffer.getvalue()))

    decoder = WechatImageDecoder(tmp_path / "keys.json")
    keys = ImageKeys(_KEY, _XOR)
    monkeypatch.setattr(decoder, "_keys_for", lambda _account: keys)

    decoded = decoder.decode_base(base)

    assert decoded is not None
    assert decoded.source.name == "abc_h.dat"
    assert decoded.format == "png"


def test_decode_base_skips_tiny_thumbnail(tmp_path, monkeypatch):
    account = tmp_path / "wxid_test_0e42"
    img_dir = account / "msg" / "attach" / "session" / "2026-11" / "Img"
    img_dir.mkdir(parents=True)

    base = img_dir / "abc.dat"
    base.write_bytes(_v2_container(b"wxgf" + b"\x00" * 64))
    buffer = io.BytesIO()
    Image.new("RGB", (10, 10)).save(buffer, "PNG")
    (img_dir / "abc_t.dat").write_bytes(_v2_container(buffer.getvalue()))

    decoder = WechatImageDecoder(tmp_path / "keys.json")
    keys = ImageKeys(_KEY, _XOR)
    monkeypatch.setattr(decoder, "_keys_for", lambda _account: keys)

    assert decoder.decode_base(base) is None
