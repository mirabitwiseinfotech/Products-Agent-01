
import asyncio

from app.agent.ai_providers.provider_manager import get_provider_manager


def _generate_text(prompt: str) -> str:
    return get_provider_manager().generate_text(prompt)


async def generate_gemini_text(prompt: str) -> str:
    return await asyncio.to_thread(
        _generate_text,
        prompt,
    )
