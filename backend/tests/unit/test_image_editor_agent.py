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


def _response(
    *calls: _Call, content: str = "", finish_reason: str | None = None
):
    if finish_reason is None:
        finish_reason = "tool_calls" if calls else "stop"
    message = SimpleNamespace(content=content, tool_calls=list(calls))
    usage = SimpleNamespace(
        prompt_tokens=100,
        completion_tokens=20,
        completion_tokens_details=SimpleNamespace(reasoning_tokens=5),
        prompt_cache_hit_tokens=0,
    )
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason=finish_reason)],
        usage=usage,
    )


class _FakeCompletions:
    def __init__(self, responses):
        self.responses = list(responses)
        self.last_kwargs: dict | None = None

    async def create(self, **kwargs):
        self.last_kwargs = kwargs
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
    # 图片整理需要空间推理，不能关闭思考（否则会陷入过度裁剪）。
    assert "reasoning_effort" not in client.chat.completions.last_kwargs


async def test_page_mode_accepts_source_padding(
    settings, tmp_path, monkeypatch
) -> None:
    """单页阶段必须接受 review_service 传入的 source_padding。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "page.jpg")
    client = _FakeClient(
        [_response(_Call("finish", {"summary": "这一页完成"}))]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path,
        "page.jpg",
        mode="page",
        page_index=1,
        page_count=2,
        source_padding=0.03,
    )
    assert result.status == "ready"
    assert result.verdict == "printable"
    assert result.steps == 1


async def test_layout_split_sets_page_overscan(
    settings, tmp_path, monkeypatch
) -> None:
    """拆页后每页 source 应有安全边距；计划里要留下准确的值。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "spread.jpg")
    client = _FakeClient(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "练习册", "confidence": 0.9},
                )
            ),
            _response(
                _Call(
                    "set_split",
                    {"mode": "columns", "pages": 2, "ratios": [0.5]},
                )
            ),
            _response(_Call("finish", {"summary": "拆成两页"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "spread.jpg", mode="layout"
    )
    assert result.status == "ready"
    assert result.plan.split.page_count == 2
    assert abs(result.plan.page_overscan - 0.03) < 1e-9


def test_source_padding_note_is_accurate() -> None:
    from app.imagepipe.editor_agent import _source_padding_note

    note = _source_padding_note(0.03)
    assert "3%" in note
    assert "可能没有边距" in note
    assert "没有额外安全边距" in _source_padding_note(0.0)


def test_show_crop_without_crop_does_not_claim_edges_fit(
    settings, tmp_path
) -> None:
    """没有裁剪时不能说“各边基本贴合”；这会误导模型跳过裁剪。"""
    from app.imagepipe.edit_plan import EditPlan

    path = _image(tmp_path / "no-crop.jpg")
    agent = ImageEditAgent(settings)
    agent._path = path
    agent._plan = EditPlan()
    agent._classified = True
    agent._verdict = "printable"

    result = agent._tool_show_crop({})
    payload = json.loads(result.text)
    assert payload["edge_summary"] is None
    assert "当前没有裁剪" in payload["note"]


def test_edge_summary_marks_unstable_edges() -> None:
    """unstable 的边不能被摘要成“向内/向外 0.xxx”的确定建议。"""
    from app.imagepipe.editor_agent import ImageEditAgent

    summary = ImageEditAgent._edge_summary(
        [
            {
                "side": "right",
                "edge_offset": 0.02,
                "stable": False,
                "support": 0.4,
            }
        ]
    )
    assert "证据不一致" in summary
    assert "不要只按偏移移动" in summary
    assert "向内" not in summary


async def test_low_res_white_background_allowed_with_warning(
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
            _response(_Call("finish", {"summary": "轻度增强"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "low-res.jpg"
    )
    assert result.status == "ready"
    # 不再强制拒绝；白底仍执行，但结果里给出风险 warning。
    assert result.plan.enhance.white_background is True
    assert result.plan.enhance.contrast <= 1.25
    assert result.plan.enhance.sharpness <= 1.2
    assert any("白底" in item for item in result.warnings)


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


async def test_finish_without_verify_is_allowed_with_warning(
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
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "crop.jpg"
    )
    assert result.status == "ready"
    assert result.plan.crop.mode == "rect"
    assert result.steps == 3
    assert any("四角" in item for item in result.warnings)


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


async def test_length_truncation_retries_and_completes(
    settings, tmp_path, monkeypatch
) -> None:
    """finish_reason=length 不应算作 idle：压缩思考后重试当前轮。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "length.jpg")
    client = _FakeClient(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "作业", "confidence": 0.9},
                )
            ),
            _response(finish_reason="length"),
            _response(
                _Call("set_enhance", {"contrast": 1.15, "sharpness": 1.1})
            ),
            _response(_Call("finish", {"summary": "增强"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "length.jpg"
    )
    assert result.status == "ready"
    assert result.verdict == "printable"
    assert result.plan.enhance.contrast == 1.15
    assert result.steps == 4
    assert result.error is None


async def test_repeated_length_truncation_marks_failed(
    settings, tmp_path, monkeypatch
) -> None:
    """连续截断超过重试上限时，明确失败，而不是伪装成“步数上限”。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "length-fail.jpg")
    client = _FakeClient(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "作业", "confidence": 0.9},
                )
            ),
            _response(finish_reason="length"),
            _response(finish_reason="length"),
            _response(finish_reason="length"),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "length-fail.jpg"
    )
    assert result.status == "failed"
    assert result.verdict == "printable"
    assert "长度上限" in (result.error or "")
    assert "未完成" in result.summary


async def test_incomplete_printable_is_failed_not_ready(
    settings, tmp_path, monkeypatch
) -> None:
    """连续两次不调工具时保留计划，但状态必须是 failed。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "idle.jpg")
    client = _FakeClient(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "作业", "confidence": 0.9},
                )
            ),
            _response(content="我再看一下"),
            _response(content=""),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "idle.jpg"
    )
    assert result.status == "failed"
    assert "没有调用工具" in (result.error or "")
    assert "未完成" in result.summary
    assert result.warnings


async def test_erase_tool_adds_white_region(
    settings, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "erase.jpg")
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
                    "erase",
                    {"page": 1, "boxes": [[0.0, 0.0, 1.0, 0.04]]},
                )
            ),
            _response(_Call("finish", {"summary": "擦掉纸边黑边"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "erase.jpg"
    )
    assert result.status == "ready"
    assert result.plan.erasures.active
    assert result.plan.erasures.regions[0].page == 1
    assert "纸边" in result.summary


async def test_undo_restores_previous_plan(
    settings, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "undo.jpg")
    client = _FakeClient(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "作业", "confidence": 0.9},
                )
            ),
            _response(
                _Call("set_enhance", {"contrast": 1.3, "sharpness": 1.2})
            ),
            _response(_Call("undo")),
            _response(_Call("finish", {"summary": "撤销后按原图"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "undo.jpg"
    )
    assert result.status == "ready"
    assert result.plan.enhance.contrast == 1.0
    assert result.plan.enhance.sharpness == 1.0


def test_erase_comparison_images(settings, tmp_path) -> None:
    """erase 返回“前/后”对比图，模型能看到是否擦掉了文字。"""
    import base64
    import io

    from app.imagepipe.edit_plan import EditPlan, EraserRegion

    path = _image(tmp_path / "compare.jpg")
    agent = ImageEditAgent(settings)
    agent._path = path
    agent._plan = EditPlan()
    images, risks = agent._erase_comparisons(
        [EraserRegion.create(1, [0.0, 0.0, 1.0, 0.1])]
    )
    assert len(images) == 1
    assert risks == []
    label, data, mime = images[0]
    assert "前后对比" in label
    assert mime == "image/jpeg"
    image = Image.open(io.BytesIO(base64.b64decode(data)))
    try:
        assert image.width > 0 and image.height > 0
    finally:
        image.close()


def test_erase_reports_text_risk(settings, tmp_path) -> None:
    """擦除框覆盖文字时报告风险，由模型看前后对比决定是否 undo。"""
    from app.imagepipe.edit_plan import EditPlan, EraserRegion

    path = tmp_path / "erase-guard.jpg"
    image = Image.new("RGB", (900, 1200), (250, 250, 248))
    draw = ImageDraw.Draw(image)
    for y in range(200, 1000, 80):
        for x in range(200, 700, 80):
            draw.rectangle((x, y, x + 45, y + 40), fill=(20, 20, 20))
    image.save(path, quality=92)
    image.close()
    agent = ImageEditAgent(settings)
    agent._path = path
    agent._plan = EditPlan()
    _images, risks = agent._erase_comparisons(
        [EraserRegion.create(1, [0.1, 0.1, 0.7, 0.7])]
    )
    assert risks


def test_verify_crop_returns_corners_and_full_edges(
    settings, tmp_path
) -> None:
    """四角 + 左右/上下整条边，边中任意高度切字都能看到。"""
    import base64
    import io

    from app.imagepipe.edit import verify_crop_images
    from app.imagepipe.edit_plan import CropPlan, EditPlan

    path = _image(tmp_path / "verify.jpg", size=(1200, 1600))
    plan = EditPlan(crop=CropPlan.rect([0.05, 0.05, 0.95, 0.95]))
    crops = verify_crop_images(path, plan)
    assert len(crops) == 3
    labels = [label for label, _data, _mime in crops]
    assert "四角" in labels[0]
    assert "左右" in labels[1]
    assert "上下" in labels[2]
    for _label, data, mime in crops:
        assert mime == "image/jpeg"
        image = Image.open(io.BytesIO(base64.b64decode(data)))
        try:
            assert image.width > 0 and image.height > 0
        finally:
            image.close()
    corner = Image.open(io.BytesIO(base64.b64decode(crops[0][1])))
    try:
        assert corner.size == (1024, 1024)
    finally:
        corner.close()


def test_show_crop_includes_edge_stats(settings, tmp_path) -> None:
    from app.imagepipe.edit_plan import CropPlan, EditPlan

    path = _image(tmp_path / "edge-stats-agent.jpg")
    agent = ImageEditAgent(settings)
    agent._path = path
    agent._plan = EditPlan(crop=CropPlan.rect([0.1, 0.1, 0.9, 0.9]))
    agent._classified = True
    agent._verdict = "printable"

    result = agent._tool_show_crop({})
    payload = json.loads(result.text)
    assert payload["edge_stats"]
    assert {item["side"] for item in payload["edge_stats"]} == {
        "top",
        "right",
        "bottom",
        "left",
    }
    assert payload["edge_summary"]
    assert payload["suggested_corners"]
    assert any("建议裁剪预览" in label for label, _data, _mime in result.images)


async def test_review_resumes_previous_plan_and_can_enhance(
    settings, tmp_path, monkeypatch
) -> None:
    """重跑时保留上一轮裁剪，只补增强也能完成。"""
    from app.imagepipe.edit_plan import CropPlan, EditPlan

    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "resume.jpg")
    seeded = EditPlan(crop=CropPlan.rect([0.1, 0.1, 0.9, 0.9]))
    client = _FakeClient(
        [
            _response(
                _Call(
                    "set_enhance",
                    {
                        "contrast": 1.15,
                        "sharpness": 1.1,
                        "white_background": True,
                        "deshadow": True,
                    },
                )
            ),
            _response(_Call("finish", {"summary": "保留裁剪并白底"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "resume.jpg", initial_plan=seeded
    )
    assert result.status == "ready"
    assert result.plan.crop == seeded.crop
    assert result.plan.enhance.white_background is True
    assert result.steps == 2


async def test_reports_activity_while_working(settings, tmp_path, monkeypatch) -> None:
    """首页要看到 Agent 正在做什么：模型/工具每一步都应上报中文进度。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "progress.jpg", size=(1600, 2000))
    client = _FakeClient(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "作业", "confidence": 0.9},
                )
            ),
            _response(
                _Call("set_crop", {"mode": "rect", "box": [0.05, 0.05, 0.95, 0.95]})
            ),
            _response(
                _Call(
                    "set_enhance",
                    {
                        "contrast": 1.15,
                        "sharpness": 1.1,
                        "white_background": True,
                        "deshadow": True,
                    },
                )
            ),
            _response(_Call("finish", {"summary": "裁边并白底"})),
        ]
    )
    events: list[tuple[str, str]] = []
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path,
        "progress.jpg",
        on_activity=lambda status, activity: events.append((status, activity)),
    )

    assert result.status == "ready"
    # 终态不再带“正在…”进度，避免首页卡片一直转圈。
    assert result.activity == ""
    statuses = {status for status, _activity in events}
    assert "reviewing" in statuses
    assert "optimizing" in statuses
    texts = [activity for _status, activity in events]
    assert any("判断" in text for text in texts)
    assert any("裁" in text for text in texts)
    assert any("白" in text for text in texts)
    assert any("保存" in text for text in texts)


async def test_finish_attention_flag_marks_result(
    settings, tmp_path, monkeypatch
) -> None:
    """黄色叹号只看 Agent 的显式标记，不再靠 warnings 关键字。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "attention.jpg")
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
                    "finish",
                    {
                        "summary": "按原图",
                        "warnings": ["第3行字迹较淡，建议对着原件核对。"],
                        "attention": False,
                    },
                )
            ),
        ]
    )
    plain = await ImageEditAgent(_settings(settings), client=client).review(
        path, "attention.jpg"
    )
    assert plain.warnings
    assert plain.attention is False
    assert plain.needs_attention is False

    marked_client = _FakeClient(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "作业", "confidence": 0.9},
                )
            ),
            _response(
                _Call(
                    "finish",
                    {
                        "summary": "按原图",
                        "warnings": ["原图底部被截断，建议重拍。"],
                        "attention": True,
                    },
                )
            ),
        ]
    )
    marked = await ImageEditAgent(_settings(settings), client=marked_client).review(
        path, "attention.jpg"
    )
    assert marked.attention is True
    assert marked.needs_attention is True


class _CapturingCompletions(_FakeCompletions):
    def __init__(self, responses):
        super().__init__(responses)
        self.tool_names: list[list[str]] = []
        self.system_prompts: list[str] = []
        self.message_snapshots: list[list[dict]] = []

    async def create(self, **kwargs):
        tools = kwargs.get("tools") or []
        self.tool_names.append(
            [tool["function"]["name"] for tool in tools]
        )
        messages = kwargs.get("messages") or []
        self.message_snapshots.append(list(messages))
        if messages and messages[0].get("role") == "system":
            self.system_prompts.append(str(messages[0].get("content", "")))
        return await super().create(**kwargs)


def _capture_client(responses) -> tuple[_CapturingCompletions, SimpleNamespace]:
    completions = _CapturingCompletions(responses)
    return completions, SimpleNamespace(
        chat=SimpleNamespace(completions=completions)
    )


async def test_page_mode_uses_isolated_page_tools(
    settings, tmp_path, monkeypatch
) -> None:
    """单页上下文只暴露本页工具，不再有 classify/set_split。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "page.jpg")
    completions, client = _capture_client(
        [
            _response(
                _Call(
                    "set_crop",
                    {"mode": "rect", "box": [0.1, 0.1, 0.9, 0.9]},
                )
            ),
            _response(_Call("finish", {"summary": "这一页裁好了"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path,
        "page.jpg · 第2/3页",
        mode="page",
        page_index=2,
        page_count=3,
    )
    assert result.status == "ready"
    assert result.verdict == "printable"
    assert result.plan.crop.active
    names = completions.tool_names[0]
    assert "classify" not in names
    assert "set_split" not in names
    assert "set_crop" in names
    assert "set_deskew" in names
    assert "verify_crop" in names
    assert "单页阶段" in completions.system_prompts[0]
    assert "第 2/3 页" in completions.system_prompts[0]


async def test_layout_mode_only_exposes_layout_tools(
    settings, tmp_path, monkeypatch
) -> None:
    """版面上下文只做方向/切页/粗裁，不暴露单页细节工具。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "spread.jpg")
    completions, client = _capture_client(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "摊开的试卷"},
                )
            ),
            _response(
                _Call(
                    "set_split",
                    {"mode": "columns", "pages": 2, "ratios": [0.5]},
                )
            ),
            _response(_Call("finish", {"summary": "拆成两页"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "spread.jpg", mode="layout"
    )
    assert result.status == "ready"
    assert result.plan.split.active
    names = completions.tool_names[0]
    assert "classify" in names
    assert "set_split" in names
    assert "set_crop" in names
    assert "set_deskew" not in names
    assert "set_enhance" not in names
    assert "erase" not in names
    assert "verify_crop" not in names
    assert "版面阶段" in completions.system_prompts[0]


async def test_layout_crop_after_split_is_allowed_with_reminder(
    settings, tmp_path, monkeypatch
) -> None:
    """拆页后裁剪仍允许，但工具结果提醒它会移动中缝/影响所有页。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    path = _image(tmp_path / "spread.jpg")
    completions, client = _capture_client(
        [
            _response(
                _Call(
                    "classify",
                    {"verdict": "printable", "reason": "摊开的试卷"},
                )
            ),
            _response(
                _Call(
                    "set_split",
                    {"mode": "columns", "pages": 2, "ratios": [0.5]},
                )
            ),
            _response(
                _Call(
                    "set_crop",
                    {"mode": "rect", "box": [0.1, 0.1, 0.9, 0.9]},
                )
            ),
            _response(_Call("finish", {"summary": "保持切页"})),
        ]
    )
    result = await ImageEditAgent(_settings(settings), client=client).review(
        path, "spread.jpg", mode="layout"
    )
    assert result.status == "ready"
    assert result.plan.split.active
    assert result.plan.crop.active is True
    tool_texts = [
        str(message.get("content", ""))
        for snapshot in completions.message_snapshots
        for message in snapshot
        if message.get("role") == "tool"
    ]
    assert any("同时移动中缝" in text for text in tool_texts)
