"""Chat-model adapters. The generator and agents talk to the ChatClient protocol, so the model
can be Claude, a local Llama served by Ollama, or any OpenAI-compatible endpoint (vLLM, Azure OpenAI)."""

from .base import ChatClient, LLMError
from .structured import complete_structured

__all__ = ["ChatClient", "LLMError", "complete_structured", "build_chat_client"]


def build_chat_client(settings=None) -> ChatClient | None:
    from ..config import get_settings

    s = settings or get_settings()
    if s.llm_provider == "ollama":
        from .ollama import OllamaChat

        return OllamaChat(s.ollama_url, s.ollama_model)
    if s.llm_provider == "openai_compatible":
        from .openai_compat import OpenAICompatibleChat

        if not s.openai_base_url:
            raise LLMError("RAG_OPENAI_BASE_URL is required for the openai_compatible provider")
        key = s.openai_api_key.get_secret_value() if s.openai_api_key else None
        return OpenAICompatibleChat(s.openai_base_url, s.openai_model, key)
    if s.llm_provider == "gemini":
        from .gemini import GeminiChat

        if not s.gemini_api_key:
            raise LLMError("RAG_GEMINI_API_KEY is required for the gemini provider")
        return GeminiChat(s.gemini_model, s.gemini_api_key.get_secret_value())
    return None  # anthropic and none are handled by the generator itself
