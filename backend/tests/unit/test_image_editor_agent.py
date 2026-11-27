from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw

from app.imagepipe.editor_agent import ImageEditAgent


class _Call:
    def __init__(self, name: str, arguments: dict | None = None, call_id: str = "c1"):
        self.id = call_id
        self.function = SimpleNamespace(
            name=name, arguments=json.dumps(arguments or {}, ensure_ascii=False)
        )

    def model_dump(self, **_kwargs):
        return {
            "id": self.id,
            "type": "function",
            "function": {
                "name": self.function.name,
                "arguments": self.function.arguments,
            },
        }


def _response(*calls: _Call, content: str = ""):
    message = SimpleNamespace(content=content, tool_calls=list(calls))
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class _FakeCompletions:
    def __init__(self, responses):
        self.responses = list(responses)

    async def create(self, **_kwargs):
        if not self.responses:
            raise AssertionError("模型调用次数超出测试预期")
        return self.responses.pop(0)


class _FakeClient:
    def __init__(self, responses):
        self.chat = SimpleNamespace(completions=_FakeCompletions(responses))


def _image(path: Path, *, size: tuple[int, int] = (900, 1200)) -> Path:
    width, height = size
    image = Image.new("RGB", (width, height), (40, 42, 48))
    draw = ImageDraw.Draw(image)
    draw.rectangle(
        (60, 80, width - 60, height - 80), fill=(250, 250, 248)
    )
    for index in range(8):
        y = 160 + index * 110
        draw.rectangle((140, y, width - 140, y + 22), fill=(25, 25, 28))
    image.save(path, quality=92)
    return path


def _settings(settings):
    settings.agent.enabled = True
    settings.image.ai_review = True
    return settings


async def test_clean_image_is_classified_and_not_modified(
    settings, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "clean.jpg")
    client = _FakeClient(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "clean", "reason": "白底黑字", "confidence": 0.95},
                )
            ),
            _response(_Call("finish", {"summary": "无需优化"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "clean.jpg"
    )
    assert result.status == "ready"
    assert result.verdict == "clean"
    assert result.plan.is_identity
    assert result.summary == "无需优化"


async def test_other_image_is_rejected_without_edits(
    settings, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "other.jpg")
    client = _FakeClient(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "other", "reason": "自拍", "confidence": 0.9},
                ),
                _Call("finish", {"summary": "非学习内容"}),
            )
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "other.jpg"
    )
    assert result.status == "rejected"
    assert result.verdict == "other"
    assert result.hidden is True
    assert result.plan.is_identity


async def test_printable_image_applies_enhance(settings, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "homework.jpg", size=(1600, 2000))
    client = _FakeClient(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "作业", "confidence": 0.9},
                )
            ),
            _response(
                _Call("set_enhance", {"contrast": 1.2, "sharpness": 1.3})
            ),
            _response(_Call("finish", {"summary": "增强对比度"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "homework.jpg"
    )
    assert result.status == "ready"
    assert result.verdict == "printable"
    assert result.plan.enhance.contrast == 1.2
    assert result.plan.enhance.sharpness == 1.3
    assert result.summary == "增强对比度"


async def test_low_res_image_clamps_enhance_and_keeps_white_background_safe(
    settings, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "low-res.jpg")  # 900x1200，长边 < 1500
    client = _FakeClient(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "作业", "confidence": 0.9},
                )
            ),
            _response(
                _Call(
                    "set_enhance",
                    {"contrast": 1.4, "sharpness": 1.5, "white_background": True},
                )
            ),
            _response(
                _Call("set_enhance", {"contrast": 1.4, "sharpness": 1.5})
            ),
            _response(_Call("finish", {"summary": "轻度增强"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "low-res.jpg"
    )
    assert result.status == "ready"
    # 这张图还没裁到纸边，白底请求被边缘安全检查拒绝（不是低分辨率限制）。
    assert result.plan.enhance.white_background is False
    assert result.plan.enhance.contrast <= 1.25
    assert result.plan.enhance.sharpness <= 1.2


async def test_low_res_image_allows_white_background_after_crop(
    settings, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "low-res-cropped.jpg")
    client = _FakeClient(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "作业", "confidence": 0.9},
                )
            ),
            _response(
                _Call(
                    "set_crop",
                    {"mode": "rect", "box": [0.08, 0.08, 0.92, 0.92]},
                )
            ),
            _response(
                _Call(
                    "set_enhance",
                    {
                        "contrast": 1.3,
                        "sharpness": 1.15,
                        "white_background": True,
                        "deshadow": True,
                    },
                )
            ),
            _response(_Call("verify_crop", {})),
            _response(_Call("show_crop", {})),
            _response(_Call("finish", {"summary": "白底增强"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "low-res-cropped.jpg"
    )
    assert result.status == "ready"
    assert result.plan.crop.mode == "rect"
    assert result.plan.enhance.white_background is True
    assert result.plan.enhance.deshadow is True
    assert result.plan.enhance.contrast <= 1.25
    assert result.plan.enhance.sharpness <= 1.2


async def test_crop_requires_verify_before_finish(
    settings, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "crop.jpg")
    client = _FakeClient(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "作业", "confidence": 0.9},
                )
            ),
            _response(
                _Call(
                    "set_crop",
                    {"mode": "rect", "box": [0.06, 0.06, 0.94, 0.94]},
                )
            ),
            _response(_Call("finish", {"summary": "裁边"})),
            _response(_Call("verify_crop", {})),
            _response(_Call("show_crop", {})),
            _response(_Call("finish", {"summary": "裁边并确认"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "crop.jpg"
    )
    assert result.status == "ready"
    assert result.plan.crop.mode == "rect"
    assert result.steps == 6


async def test_tool_before_classify_is_rejected(
    settings, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "guard.jpg")
    client = _FakeClient(
        [
            _response(_Call("set_rotation", {"degrees": 90})),
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "作业", "confidence": 0.8},
                )
            ),
            _response(_Call("finish", {"summary": "按原图"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "guard.jpg"
    )
    assert result.plan.is_identity


async def test_finish_before_classify_is_rejected(
    settings, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "finish.jpg")
    client = _FakeClient(
        [
            _response(_Call("finish", {"summary": "先结束"})),
            _response(
                _Call(
                    "classify",
                    {"verdict": "uncertain", "reason": "看不清", "confidence": 0.4},
                )
            ),
            _response(_Call("finish", {"summary": "请确认"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "finish.jpg"
    )
    assert result.verdict == "uncertain"
    assert result.status == "ready"
    assert result.needs_attention is True
