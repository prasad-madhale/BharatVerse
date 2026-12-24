"""
LLM Provider abstraction layer.

Supports multiple LLM providers with a unified interface:
- Google Gemini (FREE - default)
- Anthropic Claude
- OpenAI
- Groq
- OpenRouter (any model it routes to, e.g. Google Gemma)

Used by scrapper/ (topic and article generation) -- see common/config.py for where its
settings come from.
"""

import asyncio
import base64
import logging
from time import monotonic

import requests

from common.config import get_llm_settings

logger = logging.getLogger(__name__)

GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta"
# Google's free tier answers a busy model with a 429, 500 or 503, sometimes for several minutes (a live run lost its
# article to three minutes of 503s): wait and retry those, and a dropped connection. A read timeout is not
# retried, since the same request would most likely stall again.
GEMINI_RETRY_DELAYS = (10, 20, 40, 80, 160)  # seconds before each retry
GEMINI_IMAGE_RETRY_DELAYS = (10, 20, 40)  # shorter: there is a call per image, and an article can do without one
GEMINI_TIMEOUT_SECONDS = 600  # the answer arrives in one piece, so this covers all of a slow model's thinking
GEMINI_TRANSIENT_STATUSES = {429, 500, 502, 503, 504}
GEMINI_DROPPED_CONNECTION = (requests.ConnectionError, requests.exceptions.ChunkedEncodingError)
FALLBACK_FIRST_SECONDS = 30 * 60  # how long a fallback that took over goes first


class LLMProvider:
    """
    Unified interface for different LLM providers.
    """

    def __init__(self, provider: str | None = None, model: str | None = None, fallback_model: str | None = None):
        """provider overrides settings.llm_provider -- used to run a specific step (e.g. the
        image-cohesion check) against a different provider than the rest of the pipeline.
        model overrides the resolved model name -- used to run a step against a different
        model on the *same* provider (e.g. the critic reviewing with a different OpenRouter
        model than generation used); settings.llm_model still wins when this is left unset.
        fallback_model answers when model keeps failing (gemini only)."""
        settings = get_llm_settings()
        self.provider = (provider or settings.llm_provider).lower()
        self.ollama_base_url = settings.ollama_base_url
        self.client = self._initialize_client()
        self.model = model or self._get_model()
        self.fallback_model = fallback_model or None  # a blank setting means none
        self._fallback_first_until = 0.0  # on the monotonic clock

    def _initialize_client(self):
        """Initialize the appropriate LLM client based on provider."""
        settings = get_llm_settings()
        if self.provider == "gemini":
            return settings.gemini_api_key  # the REST calls in _gemini_generate need only the key

        elif self.provider == "anthropic":
            from anthropic import Anthropic
            return Anthropic(api_key=settings.anthropic_api_key)

        elif self.provider == "openai":
            from openai import OpenAI
            return OpenAI(api_key=settings.openai_api_key)

        elif self.provider == "groq":
            from groq import Groq
            return Groq(api_key=settings.groq_api_key)

        elif self.provider == "openrouter":
            # OpenRouter's API is OpenAI-compatible, so the openai SDK works
            # unchanged against its base_url -- see https://openrouter.ai/docs.
            from openai import OpenAI
            return OpenAI(api_key=settings.openrouter_api_key, base_url="https://openrouter.ai/api/v1")

        elif self.provider == "ollama":
            return None  # no SDK client -- generate_text[_with_image] call its REST API directly

        else:
            raise ValueError(f"Unsupported LLM provider: {self.provider}")

    def _get_model(self) -> str:
        """Get the model name for the provider."""
        settings = get_llm_settings()
        if settings.llm_model:
            return settings.llm_model

        # Default models for each provider. The gemini-1.x line has been
        # fully retired by Google; gemini-2.5-flash is confirmed available
        # (verified against ListModels as of 2026-07). llama-3.1-70b-versatile
        # has been retired by Groq; llama-3.3-70b-versatile is its confirmed
        # available successor (verified against client.models.list() as of
        # 2026-07), though it undershoots this pipeline's word-count target
        # badly in practice -- prefer anthropic/gemini when quality matters.
        # claude-sonnet-5 chosen over Haiku for grounding/instruction-following
        # quality; article volume is low enough (~1/day) that cost is
        # negligible either way. The openai default below is unverified
        # against a live API key and may be stale -- confirm before relying
        # on it. google/gemma-4-31b-it is confirmed available on OpenRouter
        # (checked against GET /api/v1/models as of 2026-09). qwen3.5:9b is
        # whatever's pulled locally (`ollama list`) --
        # confirmed vision-capable, used for the image-cohesion check.
        defaults = {
            "gemini": "gemini-2.5-flash",
            "anthropic": "claude-sonnet-5",
            "openai": "gpt-3.5-turbo",
            "groq": "llama-3.3-70b-versatile",
            "openrouter": "google/gemma-4-31b-it",
            "ollama": "qwen3.5:9b",
        }
        return defaults.get(self.provider, "")

    async def generate_text(self, prompt: str, max_tokens: int = 4000, effort: str | None = None) -> str:
        """
        Generate text using the configured LLM provider.

        Args:
            prompt: The input prompt
            max_tokens: Maximum tokens to generate
            effort: Anthropic-only. claude-sonnet-5 runs adaptive thinking at effort="high" by
                default, and max_tokens is a hard cap on thinking *plus* the response -- on a
                long, complex prompt this can leave no room for the actual answer (see
                _anthropic_kwargs). Pass "medium" for well-specified, structured-output tasks
                (a JSON verdict or a schema-following revision) that don't need exploratory
                reasoning depth; leave unset (implicit "high") for open-ended creative work.
                Ignored by every other provider.

        Returns:
            Generated text
        """
        if self.provider == "gemini":
            return await self._gemini_generate(prompt, max_tokens)

        elif self.provider == "anthropic":
            response = self.client.messages.create(
                **self._anthropic_kwargs(max_tokens, effort),
                messages=[{"role": "user", "content": prompt}]
            )
            # Extended-thinking-capable models (e.g. claude-sonnet-5) can put a
            # ThinkingBlock before the actual TextBlock in content -- content[0]
            # isn't reliably the answer, so find the text block(s) explicitly.
            text_blocks = [block.text for block in response.content if block.type == "text"]
            return "".join(text_blocks)

        elif self.provider == "openai":
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=max_tokens
            )
            return response.choices[0].message.content

        elif self.provider == "groq":
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=max_tokens
            )
            return response.choices[0].message.content

        elif self.provider == "openrouter":
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=max_tokens
            )
            return response.choices[0].message.content

        elif self.provider == "ollama":
            return await self._ollama_chat(prompt, max_tokens=max_tokens)

        else:
            raise ValueError(f"Unsupported provider: {self.provider}")

    async def generate_text_with_image(
        self, prompt: str, image_bytes: bytes, media_type: str, max_tokens: int = 8000,
        effort: str | None = None,
    ) -> str:
        """
        Like generate_text, but with an image attached -- used by
        scrapper/image_sourcing.py's relevance check and article_critic.py's
        image-cohesion check. gemini, anthropic, openrouter and ollama are
        implemented; openai/groq raise NotImplementedError until one of them
        is needed.

        max_tokens defaults to 8000, matching article_critic.py's measured
        finding: claude-sonnet-5's extended thinking can consume a too-small
        budget entirely and return no text at all, even for a short answer --
        if this ever comes back empty, effort="medium" (see generate_text) is
        the other lever, alongside max_tokens, that Anthropic's own docs
        recommend for this exact failure mode.
        """
        if self.provider == "gemini":
            return await self._gemini_generate(prompt, max_tokens, image=(image_bytes, media_type))

        elif self.provider == "anthropic":
            response = self.client.messages.create(
                **self._anthropic_kwargs(max_tokens, effort),
                messages=[{
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": media_type,
                                "data": base64.b64encode(image_bytes).decode("ascii"),
                            },
                        },
                        {"type": "text", "text": prompt},
                    ],
                }],
            )
            text_blocks = [block.text for block in response.content if block.type == "text"]
            return "".join(text_blocks)

        elif self.provider == "openrouter":
            # OpenAI-style content-array vision format, which OpenRouter's
            # chat/completions endpoint accepts for any vision-capable model.
            response = self.client.chat.completions.create(
                model=self.model,
                max_tokens=max_tokens,
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{media_type};base64,"
                                f"{base64.b64encode(image_bytes).decode('ascii')}",
                            },
                        },
                    ],
                }],
            )
            return response.choices[0].message.content

        elif self.provider == "ollama":
            return await self._ollama_chat(prompt, image_bytes=image_bytes, max_tokens=max_tokens)

        else:
            raise NotImplementedError(
                f"generate_text_with_image isn't implemented for provider: {self.provider}"
            )

    def _anthropic_kwargs(self, max_tokens: int, effort: str | None) -> dict:
        """model/max_tokens, plus output_config.effort when given -- see generate_text's
        effort docstring for why: claude-sonnet-5 runs adaptive thinking by default and
        max_tokens caps thinking + the response together, so a long prompt at the default
        effort="high" can exhaust the budget on thinking alone and return empty text."""
        kwargs: dict = {"model": self.model, "max_tokens": max_tokens}
        if effort is not None:
            kwargs["output_config"] = {"effort": effort}
        return kwargs

    async def _gemini_generate(
        self, prompt: str, max_tokens: int, image: tuple[bytes, str] | None = None
    ) -> str:
        """Shared by generate_text and generate_text_with_image for the gemini provider (Gemini and Gemma models on
        Google AI Studio), over Google's REST API rather than its deprecated SDK: a thinking model such as Gemma 4
        returns its reasoning as parts marked `thought`, which that SDK cannot tell apart and glued onto the answer.
        Those parts are dropped here. If one model fails, the other answers."""
        parts: list[dict] = [{"text": prompt}]
        if image is not None:
            image_bytes, media_type = image
            parts.append({"inline_data": {"mime_type": media_type, "data": base64.b64encode(image_bytes).decode("ascii")}})

        body = {"contents": [{"parts": parts}], "generationConfig": {"maxOutputTokens": max_tokens}}
        retry_delays = GEMINI_RETRY_DELAYS if image is None else GEMINI_IMAGE_RETRY_DELAYS

        if self.fallback_model is None:
            return await self._gemini_answer(self.model, body, retry_delays)
        fallback_first = monotonic() < self._fallback_first_until
        models = (self.fallback_model, self.model) if fallback_first else (self.model, self.fallback_model)
        try:
            return await self._gemini_answer(models[0], body, retry_delays)
        except (requests.RequestException, ValueError) as error:
            logger.warning(f"{models[0]} failed ({error}); using {models[1]}")
            answer = await self._gemini_answer(models[1], body, retry_delays)
            # The model that answered goes first from now on
            self._fallback_first_until = 0.0 if fallback_first else monotonic() + FALLBACK_FIRST_SECONDS
            return answer

    async def _gemini_answer(self, model: str, body: dict, retry_delays: tuple[int, ...]) -> str:
        """`model`'s answer to one request, without its reasoning."""
        result = (await self._gemini_post(model, body, retry_delays)).json()
        candidate = (result.get("candidates") or [{}])[0]
        answer = [part["text"] for part in candidate.get("content", {}).get("parts", [])
                  if "text" in part and not part.get("thought")]
        if not answer:
            raise ValueError(f"{model} returned no answer (finishReason: {candidate.get('finishReason')})")
        return "".join(answer)

    async def _gemini_post(self, model: str, body: dict, retry_delays: tuple[int, ...]) -> requests.Response:
        """One successful generateContent response from `model`, retrying transient failures with growing waits."""
        def _fetch():
            return requests.post(
                f"{GEMINI_API_URL}/models/{model}:generateContent",
                headers={"x-goog-api-key": self.client or ""},
                json=body,
                timeout=GEMINI_TIMEOUT_SECONDS,
            )

        for retry_delay in (*retry_delays, None):
            try:
                response = await asyncio.to_thread(_fetch)
            except GEMINI_DROPPED_CONNECTION as error:
                if retry_delay is None:
                    raise
                problem = type(error).__name__
            else:
                if response.status_code not in GEMINI_TRANSIENT_STATUSES or retry_delay is None:
                    response.raise_for_status()
                    return response
                problem = f"HTTP {response.status_code}"
            logger.warning(f"{model}: {problem}; retrying in {retry_delay}s")
            await asyncio.sleep(retry_delay)

    async def _ollama_chat(self, prompt: str, max_tokens: int, image_bytes: bytes | None = None) -> str:
        """Shared by generate_text and generate_text_with_image for the ollama provider -- a
        local, self-hosted model with no API key, reached over its own REST API.

        think=False: these prompts all ask for a direct answer -- a compact JSON verdict, or a
        structured JSON article -- not open-ended reasoning -- measured against qwen3.5:9b, a
        warm image-understanding call took ~9s with thinking off versus over 20s with it on, for
        no benefit to a one-line answer.

        timeout=300, num_predict=max_tokens: a full ~2000-word article generation call measured
        ~76s and a revision ~53s against qwen3.5:9b on this machine's GPU (CPU/GPU-bound, not
        network-bound like the hosted providers) -- the previous timeout=60 with no num_predict
        set was tuned only for the image-cohesion check's short JSON verdicts and would have
        timed out mid-generation.
        """
        message: dict = {"role": "user", "content": prompt}
        if image_bytes is not None:
            message["images"] = [base64.b64encode(image_bytes).decode("ascii")]

        def _fetch():
            response = requests.post(
                f"{self.ollama_base_url}/api/chat",
                json={
                    "model": self.model, "messages": [message], "think": False, "stream": False,
                    "options": {"num_predict": max_tokens},
                },
                timeout=300,
            )
            response.raise_for_status()
            return response.json()

        result = await asyncio.to_thread(_fetch)
        return result["message"]["content"]


# Global LLM provider instance (lazy-loaded)
_llm_provider = None


def get_llm_provider() -> LLMProvider:
    """Get the global LLM provider instance (lazy-loaded)."""
    global _llm_provider
    if _llm_provider is None:
        _llm_provider = LLMProvider(fallback_model=get_llm_settings().llm_fallback_model)
    return _llm_provider
