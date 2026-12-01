"""Gemini text generation, model discovery and Google Search grounding."""

from google import genai
from google.genai import types


def list_models(*, api_key, timeout_seconds=15):
    client = genai.Client(
        api_key=api_key,
        http_options={"timeout": int(timeout_seconds * 1000)},
    )
    models = client.models.list()
    discovered = []
    for item in models:
        name = getattr(item, "name", None)
        supported = getattr(item, "supported_actions", None)
        if name and (not supported or "generateContent" in supported):
            discovered.append(name.removeprefix("models/"))
    return tuple(dict.fromkeys(discovered))


def generate(prompt, *, api_key, model, timeout_seconds=30, use_google_search=False):
    client = genai.Client(
        api_key=api_key,
        http_options={"timeout": int(timeout_seconds * 1000)},
    )
    config = None
    if use_google_search:
        config = types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())]
        )
    response = client.models.generate_content(
        model=model,
        contents=prompt,
        config=config,
    )
    if not response.text:
        raise RuntimeError("Gemini returned an empty response.")
    return response
