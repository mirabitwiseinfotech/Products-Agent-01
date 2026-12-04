
import asyncio

from app.agent.ai_providers.provider_manager import get_provider_manager


def _generate_text(prompt: str) -> str:
    return get_provider_manager().generate_text(prompt)


async def generate_gemini_text(prompt: str) -> str:
    return await asyncio.to_thread(
        _generate_text,
        prompt,
    )


# --- agent-link (added) ---
import sys

_generate_without_name = generate_gemini_text


async def generate_gemini_text(prompt: str) -> str:
    from app.key_usage.context import current_agent_name

    name = sys._getframe(1).f_globals.get("__name__", "unknown")
    for prefix in ("app.", "agent.", "agent_guides.", "services."):
        name = name.removeprefix(prefix)
    token = current_agent_name.set(name)
    try:
        return await _generate_without_name(prompt)
    finally:
        current_agent_name.reset(token)
