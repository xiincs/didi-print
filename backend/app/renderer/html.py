"""Jinja2 模板渲染。

模板只接受结构化数据；不执行模型生成的 HTML/JS，也不允许外部资源。
"""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "content" / "templates"

_env = Environment(
    loader=FileSystemLoader(str(TEMPLATE_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


def render_template(name: str, context: dict) -> str:
    return _env.get_template(name).render(**context)
