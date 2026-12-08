from __future__ import annotations

from tender_intel.config import get_settings


class OpenAiClient:
    """OpenAI-compatible chat client returning raw JSON text.

    `openai` is imported lazily so the package, the tests and the crawler do not need
    it installed; only a worker that actually extracts does. Set TI_LLM_BASE_URL to
    point at any compatible endpoint.
    """

    def __init__(self, model: str | None = None, timeout: float = 120.0) -> None:
        try:
            import openai
        except ImportError as exc:
            raise RuntimeError(
                "pip install openai to run extraction (TI_LLM_API_KEY also required)"
            ) from exc
        settings = get_settings()
        if not settings.llm_api_key:
            raise RuntimeError("TI_LLM_API_KEY is not set; extraction cannot run without it")
        self._settings = settings
        self._client = openai.OpenAI(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            timeout=timeout,
        )
        self.model = model or settings.llm_model

    def complete_json(self, messages: list[dict[str, str]]) -> str:
        response = self._client.chat.completions.create(
            model=self.model,
            messages=messages,
            response_format={"type": "json_object"},
            temperature=0,
        )
        content = response.choices[0].message.content
        if not content:
            raise RuntimeError("LLM returned an empty response")
        return content
