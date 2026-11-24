"""PydanticAI Agent 装配。"""

from __future__ import annotations

from pydantic_ai import Agent
from pydantic_ai.models import Model

from app.agent.deps import AgentDeps
from app.agent.prompts import SYSTEM_PROMPT
from app.agent.schemas import AgentReply
from app.agent.tools import register_tools
from app.config import AgentSection


def build_agent(model: Model, config: AgentSection) -> Agent[AgentDeps, AgentReply]:
    agent: Agent[AgentDeps, AgentReply] = Agent(
        model,
        name="didi_print_agent",
        deps_type=AgentDeps,
        output_type=AgentReply,
        instructions=SYSTEM_PROMPT,
        retries=2,
    )
    register_tools(agent)
    return agent
