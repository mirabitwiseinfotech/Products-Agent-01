
import asyncio
import sys

from app.agent.ai_providers.provider_manager import get_provider_manager


def _generate_text(prompt: str, *, timeout_seconds: float | None = None) -> str:
    return get_provider_manager().generate_text(prompt, timeout_seconds=timeout_seconds)


async def generate_gemini_text(prompt: str, *, timeout_seconds: float | None = None) -> str:
    from app.key_usage.context import current_agent_name

    name = sys._getframe(1).f_globals.get("__name__", "unknown")
    for prefix in ("app.", "agent.", "agent_guides.", "services."):
        name = name.removeprefix(prefix)
    token = current_agent_name.set(name)
    try:
        return await asyncio.to_thread(
            _generate_text,
            prompt,
            timeout_seconds=timeout_seconds,
        )
    finally:
        current_agent_name.reset(token)
