"""PydanticAI 模型工厂：固定使用 DeepSeek Provider。

模型名与 base_url 可在 config.yaml 修改；密钥只从环境变量读取。
"""

from __future__ import annotations

import os

from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.deepseek import DeepSeekProvider

from app.config import AgentSection


class LlmUnavailable(RuntimeError):
    """模型不可用（未配置密钥/依赖缺失），应降级到规则。"""


def build_deepseek_model(config: AgentSection) -> Model:
    api_key = os.getenv(config.api_key_env, "").strip()
    if not api_key:
        raise LlmUnavailable(f"未配置环境变量 {config.api_key_env}，当前仅使用规则指令。")
    try:
        provider = DeepSeekProvider(api_key=api_key, base_url=config.base_url or None)
    except Exception as exc:
        raise LlmUnavailable(f"DeepSeek 客户端初始化失败：{exc}") from exc
    # 关闭 DeepSeek 思考模式：聊天/定制内容/古诗整理都不需要长推理，
    # 关闭后省 token、降延迟，也避免 reasoning 占满 max_tokens。
    return OpenAIChatModel(
        config.model,
        provider=provider,
        settings={"thinking": False},
    )
