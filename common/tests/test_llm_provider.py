"""
Unit tests for LLM provider.

Tests provider selection, model defaults, and initialization logic with mocked clients.
"""

import pytest
import requests
from unittest.mock import AsyncMock, patch, MagicMock
from common.llm_provider import LLMProvider, get_llm_provider


class TestLLMProviderInitialization:
    """Test LLMProvider initialization and provider selection."""

    @patch('common.llm_provider.get_llm_settings')
    def test_gemini_provider_initialization(self, mock_get_settings):
        """Test Gemini provider initializes correctly."""
        mock_settings = MagicMock()
        mock_settings.llm_provider = "gemini"
        mock_settings.gemini_api_key = "test-gemini-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        provider = LLMProvider()

        assert provider.provider == "gemini"
        assert provider.model == "gemini-2.5-flash"
        assert provider.client == "test-gemini-key"

    @patch('common.llm_provider.get_llm_settings')
    @patch('anthropic.Anthropic')
    def test_anthropic_provider_initialization(self, mock_anthropic_class, mock_get_settings):
        """Test Anthropic provider initializes correctly."""
        mock_settings = MagicMock()
        mock_settings.llm_provider = "anthropic"
        mock_settings.anthropic_api_key = "test-anthropic-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        mock_anthropic_class.return_value = mock_client

        provider = LLMProvider()

        assert provider.provider == "anthropic"
        assert provider.model == "claude-sonnet-5"
        mock_anthropic_class.assert_called_once_with(api_key="test-anthropic-key")
        assert provider.client == mock_client

    @patch('common.llm_provider.get_llm_settings')
    @patch('openai.OpenAI')
    def test_openai_provider_initialization(self, mock_openai_class, mock_get_settings):
        """Test OpenAI provider initializes correctly."""
        mock_settings = MagicMock()
        mock_settings.llm_provider = "openai"
        mock_settings.openai_api_key = "test-openai-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        mock_openai_class.return_value = mock_client

        provider = LLMProvider()

        assert provider.provider == "openai"
        assert provider.model == "gpt-3.5-turbo"
        mock_openai_class.assert_called_once_with(api_key="test-openai-key")

    @patch('common.llm_provider.get_llm_settings')
    @patch('groq.Groq')
    def test_groq_provider_initialization(self, mock_groq_class, mock_get_settings):
        """Test Groq provider initializes correctly."""
        mock_settings = MagicMock()
        mock_settings.llm_provider = "groq"
        mock_settings.groq_api_key = "test-groq-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        mock_groq_class.return_value = mock_client

        provider = LLMProvider()

        assert provider.provider == "groq"
        assert provider.model == "llama-3.3-70b-versatile"
        mock_groq_class.assert_called_once_with(api_key="test-groq-key")

    @patch('common.llm_provider.get_llm_settings')
    @patch('openai.OpenAI')
    def test_openrouter_provider_initialization(self, mock_openai_class, mock_get_settings):
        """OpenRouter's API is OpenAI-compatible, so it reuses the openai SDK with a
        different base_url -- see llm_provider.py's _initialize_client."""
        mock_settings = MagicMock()
        mock_settings.llm_provider = "openrouter"
        mock_settings.openrouter_api_key = "test-openrouter-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        mock_openai_class.return_value = mock_client

        provider = LLMProvider()

        assert provider.provider == "openrouter"
        assert provider.model == "google/gemma-4-31b-it"
        mock_openai_class.assert_called_once_with(
            api_key="test-openrouter-key", base_url="https://openrouter.ai/api/v1"
        )

    @patch('common.llm_provider.get_llm_settings')
    @patch('openai.OpenAI')
    def test_explicit_model_overrides_settings_llm_model(self, mock_openai_class, mock_get_settings):
        """LLMProvider(model=...) is used to run one step (e.g. the critic) against a
        different model on the same provider than the rest of the pipeline uses."""
        mock_settings = MagicMock()
        mock_settings.llm_provider = "openrouter"
        mock_settings.openrouter_api_key = "test-key"
        mock_settings.llm_model = "generation-model"
        mock_get_settings.return_value = mock_settings

        provider = LLMProvider(model="critic-model")

        assert provider.model == "critic-model"

    @patch('common.llm_provider.get_llm_settings')
    def test_unsupported_provider_raises_error(self, mock_get_settings):
        """Test unsupported provider raises ValueError."""
        mock_settings = MagicMock()
        mock_settings.llm_provider = "unsupported_provider"
        mock_get_settings.return_value = mock_settings

        with pytest.raises(ValueError, match="Unsupported LLM provider"):
            LLMProvider()

    @patch('common.llm_provider.get_llm_settings')
    def test_custom_model_override(self, mock_get_settings):
        """Test custom model overrides default."""
        mock_settings = MagicMock()
        mock_settings.llm_provider = "gemini"
        mock_settings.gemini_api_key = "test-key"
        mock_settings.llm_model = "custom-model-name"
        mock_get_settings.return_value = mock_settings

        provider = LLMProvider()

        assert provider.model == "custom-model-name"


class TestLLMProviderModelDefaults:
    """Test default model selection for each provider."""

    @patch('common.llm_provider.get_llm_settings')
    def test_gemini_default_model(self, mock_get_settings):
        """Test Gemini uses correct default model."""
        mock_settings = MagicMock()
        mock_settings.llm_provider = "gemini"
        mock_settings.gemini_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        provider = LLMProvider()
        assert provider.model == "gemini-2.5-flash"

    @patch('common.llm_provider.get_llm_settings')
    @patch('anthropic.Anthropic')
    def test_anthropic_default_model(self, mock_anthropic, mock_get_settings):
        """Test Anthropic uses correct default model."""
        mock_settings = MagicMock()
        mock_settings.llm_provider = "anthropic"
        mock_settings.anthropic_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        provider = LLMProvider()
        assert provider.model == "claude-sonnet-5"


class TestGetLLMProvider:
    """Test get_llm_provider() lazy-loading behavior."""

    @patch('common.llm_provider.get_llm_settings')
    def test_get_llm_provider_lazy_loads(self, mock_get_settings):
        """Test get_llm_provider() creates instance on first call."""
        # Reset global state
        import common.llm_provider
        common.llm_provider._llm_provider = None

        mock_settings = MagicMock()
        mock_settings.llm_provider = "gemini"
        mock_settings.gemini_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        provider1 = get_llm_provider()
        assert provider1 is not None

        # Second call should return same instance
        provider2 = get_llm_provider()
        assert provider1 is provider2


class TestGenerateText:
    """Test generate_text() for each provider branch."""

    @staticmethod
    def _gemini_reply(*parts, finish="STOP"):
        response = MagicMock()
        response.json.return_value = {"candidates": [{"content": {"parts": list(parts)}, "finishReason": finish}]}
        return response

    def _gemini_provider(self, mock_get_settings, model=None, fallback_model=None):
        mock_settings = MagicMock()
        mock_settings.llm_provider = "gemini"
        mock_settings.gemini_api_key = "test-key"
        mock_settings.llm_model = model
        mock_get_settings.return_value = mock_settings
        return LLMProvider(fallback_model=fallback_model)

    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_generate_text(self, mock_post, mock_get_settings):
        mock_post.return_value = self._gemini_reply({"text": "Generated gemini text"})
        provider = self._gemini_provider(mock_get_settings)

        result = await provider.generate_text("prompt", max_tokens=1234)

        assert result == "Generated gemini text"
        url = mock_post.call_args.args[0]
        assert url == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
        assert mock_post.call_args.kwargs["headers"] == {"x-goog-api-key": "test-key"}
        assert mock_post.call_args.kwargs["json"] == {
            "contents": [{"parts": [{"text": "prompt"}]}], "generationConfig": {"maxOutputTokens": 1234}}

    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_drops_a_thinking_models_reasoning(self, mock_post, mock_get_settings):
        """Gemma 4 on Google AI Studio returns its reasoning as a part marked thought, before the answer."""
        mock_post.return_value = self._gemini_reply(
            {"text": "The user wants JSON...", "thought": True}, {"text": '{"approved": true}'})
        provider = self._gemini_provider(mock_get_settings, model="gemma-4-31b-it")

        assert await provider.generate_text("prompt") == '{"approved": true}'

    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_with_no_answer_raises_with_the_reason(self, mock_post, mock_get_settings):
        mock_post.return_value = self._gemini_reply({"text": "thinking", "thought": True}, finish="MAX_TOKENS")
        provider = self._gemini_provider(mock_get_settings)

        with pytest.raises(ValueError, match="MAX_TOKENS"):
            await provider.generate_text("prompt")

    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_http_errors_propagate(self, mock_post, mock_get_settings):
        """A 429 from the free tier's per-minute limit, say: the pipeline's own retries handle it."""
        mock_post.return_value.raise_for_status.side_effect = Exception("429 Too Many Requests")
        provider = self._gemini_provider(mock_get_settings)

        with pytest.raises(Exception, match="429"):
            await provider.generate_text("prompt")

    def _ok(self, text):
        response = self._gemini_reply({"text": text})
        response.status_code = 200
        return response

    @staticmethod
    def _status(code):
        response = MagicMock(status_code=code)
        response.raise_for_status.side_effect = requests.HTTPError(f"{code} error")
        return response

    @patch('common.llm_provider.asyncio.sleep', new_callable=AsyncMock)
    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_retries_a_transient_error_then_answers(self, mock_post, mock_get_settings, mock_sleep):
        ok = self._gemini_reply({"text": "answer"})
        ok.status_code = 200
        mock_post.side_effect = [self._status(500), self._status(503), ok]
        provider = self._gemini_provider(mock_get_settings)

        assert await provider.generate_text("prompt") == "answer"
        assert [c.args[0] for c in mock_sleep.await_args_list] == [10, 20]

    @patch('common.llm_provider.asyncio.sleep', new_callable=AsyncMock)
    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_gives_up_after_the_last_retry(self, mock_post, mock_get_settings, mock_sleep):
        mock_post.side_effect = [self._status(429)] * 6
        provider = self._gemini_provider(mock_get_settings)

        with pytest.raises(Exception, match="429"):
            await provider.generate_text("prompt")
        assert mock_post.call_count == 6
        assert [c.args[0] for c in mock_sleep.await_args_list] == [10, 20, 40, 80, 160]

    @patch('common.llm_provider.asyncio.sleep', new_callable=AsyncMock)
    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_does_not_retry_a_bad_request(self, mock_post, mock_get_settings, mock_sleep):
        mock_post.return_value = self._status(400)
        provider = self._gemini_provider(mock_get_settings)

        with pytest.raises(Exception, match="400"):
            await provider.generate_text("prompt")
        assert mock_post.call_count == 1
        mock_sleep.assert_not_awaited()

    @patch('common.llm_provider.asyncio.sleep', new_callable=AsyncMock)
    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    @pytest.mark.parametrize("error", [requests.ConnectionError("reset"), requests.exceptions.ChunkedEncodingError("cut off")])
    async def test_gemini_retries_a_lost_connection(self, mock_post, mock_get_settings, mock_sleep, error):
        mock_post.side_effect = [error, self._ok("answer")]
        provider = self._gemini_provider(mock_get_settings)

        assert await provider.generate_text("prompt") == "answer"
        mock_sleep.assert_awaited_once_with(10)

    @staticmethod
    def _models_called(mock_post):
        return [call.args[0].split("/models/")[1].split(":")[0] for call in mock_post.call_args_list]

    @patch('common.llm_provider.asyncio.sleep', new_callable=AsyncMock)
    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_uses_the_fallback_once_the_model_stays_busy(self, mock_post, mock_get_settings, mock_sleep):
        mock_post.side_effect = [self._status(503)] * 6 + [self._ok("from the fallback")]
        provider = self._gemini_provider(mock_get_settings, model="main", fallback_model="backup")

        assert await provider.generate_text("prompt") == "from the fallback"
        assert self._models_called(mock_post) == ["main"] * 6 + ["backup"]

    @patch('common.llm_provider.asyncio.sleep', new_callable=AsyncMock)
    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    @pytest.mark.parametrize("minutes_later, next_model", [(29, "backup"), (31, "main")])
    async def test_gemini_returns_to_the_main_model_after_half_an_hour(
            self, mock_post, mock_get_settings, mock_sleep, minutes_later, next_model):
        mock_post.side_effect = [self._status(400), self._ok("first"), self._ok("second")]
        provider = self._gemini_provider(mock_get_settings, model="main", fallback_model="backup")

        with patch('common.llm_provider.monotonic', return_value=1000.0) as clock:
            await provider.generate_text("prompt")
            clock.return_value += minutes_later * 60
            await provider.generate_text("prompt")

        assert self._models_called(mock_post) == ["main", "backup", next_model]

    @patch('common.llm_provider.asyncio.sleep', new_callable=AsyncMock)
    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_returns_to_the_main_model_when_the_fallback_fails(
            self, mock_post, mock_get_settings, mock_sleep):
        mock_post.side_effect = [self._status(400), self._ok("1"), self._status(400), self._ok("2"), self._ok("3")]
        provider = self._gemini_provider(mock_get_settings, model="main", fallback_model="backup")

        for _ in range(3):
            await provider.generate_text("prompt")

        assert self._models_called(mock_post) == ["main", "backup", "backup", "main", "main"]

    @patch('common.llm_provider.asyncio.sleep', new_callable=AsyncMock)
    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_does_not_put_a_failing_fallback_first(self, mock_post, mock_get_settings, mock_sleep):
        mock_post.side_effect = [self._status(400), self._status(400), self._ok("answer")]
        provider = self._gemini_provider(mock_get_settings, model="main", fallback_model="backup")

        with pytest.raises(requests.HTTPError):
            await provider.generate_text("prompt")
        await provider.generate_text("prompt")

        assert self._models_called(mock_post) == ["main", "backup", "main"]

    @patch('common.llm_provider.asyncio.sleep', new_callable=AsyncMock)
    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_uses_the_fallback_at_once_after_a_timeout(self, mock_post, mock_get_settings, mock_sleep):
        mock_post.side_effect = [requests.ReadTimeout("stalled"), self._ok("from the fallback")]
        provider = self._gemini_provider(mock_get_settings, model="main", fallback_model="backup")

        assert await provider.generate_text("prompt") == "from the fallback"
        mock_sleep.assert_not_awaited()

    @patch('common.llm_provider.asyncio.sleep', new_callable=AsyncMock)
    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_uses_the_fallback_after_an_empty_answer(self, mock_post, mock_get_settings, mock_sleep):
        only_thoughts = self._gemini_reply({"text": "thinking", "thought": True}, finish="MAX_TOKENS")
        only_thoughts.status_code = 200
        mock_post.side_effect = [only_thoughts, self._ok("from the fallback")]
        provider = self._gemini_provider(mock_get_settings, model="main", fallback_model="backup")

        assert await provider.generate_text("prompt") == "from the fallback"

    @patch('common.llm_provider.asyncio.sleep', new_callable=AsyncMock)
    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_retries_an_image_call_fewer_times(self, mock_post, mock_get_settings, mock_sleep):
        mock_post.side_effect = [self._status(429)] * 4
        provider = self._gemini_provider(mock_get_settings)

        with pytest.raises(requests.HTTPError, match="429"):
            await provider.generate_text_with_image("prompt", b"image", "image/png")
        assert [c.args[0] for c in mock_sleep.await_args_list] == [10, 20, 40]

    @patch('common.llm_provider.asyncio.sleep', new_callable=AsyncMock)
    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_raises_when_the_fallback_is_busy_too(self, mock_post, mock_get_settings, mock_sleep):
        mock_post.side_effect = [self._status(503)] * 12
        provider = self._gemini_provider(mock_get_settings, model="main", fallback_model="backup")

        with pytest.raises(requests.HTTPError, match="503"):
            await provider.generate_text("prompt")
        assert self._models_called(mock_post) == ["main"] * 6 + ["backup"] * 6

    @patch('common.llm_provider.get_llm_settings')
    @patch('anthropic.Anthropic')
    async def test_anthropic_generate_text(self, mock_anthropic_class, mock_get_settings):
        mock_settings = MagicMock()
        mock_settings.llm_provider = "anthropic"
        mock_settings.anthropic_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        text_block = MagicMock(type="text", text="Generated anthropic text")
        mock_client.messages.create.return_value = MagicMock(content=[text_block])
        mock_anthropic_class.return_value = mock_client

        provider = LLMProvider()
        result = await provider.generate_text("prompt", max_tokens=500)

        assert result == "Generated anthropic text"
        mock_client.messages.create.assert_called_once_with(
            model="claude-sonnet-5",
            max_tokens=500,
            messages=[{"role": "user", "content": "prompt"}],
        )

    @patch('common.llm_provider.get_llm_settings')
    @patch('anthropic.Anthropic')
    async def test_anthropic_generate_text_passes_effort_through_output_config(
        self, mock_anthropic_class, mock_get_settings
    ):
        """effort="medium" caps adaptive-thinking depth for structured-output tasks (critic
        review, revision) -- see llm_provider.py's _anthropic_kwargs docstring."""
        mock_settings = MagicMock()
        mock_settings.llm_provider = "anthropic"
        mock_settings.anthropic_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        text_block = MagicMock(type="text", text="Generated anthropic text")
        mock_client.messages.create.return_value = MagicMock(content=[text_block])
        mock_anthropic_class.return_value = mock_client

        provider = LLMProvider()
        await provider.generate_text("prompt", max_tokens=500, effort="medium")

        mock_client.messages.create.assert_called_once_with(
            model="claude-sonnet-5",
            max_tokens=500,
            output_config={"effort": "medium"},
            messages=[{"role": "user", "content": "prompt"}],
        )

    @patch('common.llm_provider.get_llm_settings')
    @patch('anthropic.Anthropic')
    async def test_anthropic_generate_text_omits_output_config_when_effort_not_given(
        self, mock_anthropic_class, mock_get_settings
    ):
        mock_settings = MagicMock()
        mock_settings.llm_provider = "anthropic"
        mock_settings.anthropic_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        text_block = MagicMock(type="text", text="Generated anthropic text")
        mock_client.messages.create.return_value = MagicMock(content=[text_block])
        mock_anthropic_class.return_value = mock_client

        provider = LLMProvider()
        await provider.generate_text("prompt")

        assert "output_config" not in mock_client.messages.create.call_args.kwargs

    @patch('common.llm_provider.get_llm_settings')
    @patch('anthropic.Anthropic')
    async def test_anthropic_generate_text_skips_leading_thinking_block(self, mock_anthropic_class, mock_get_settings):
        """Extended-thinking-capable models can put a ThinkingBlock before the TextBlock."""
        mock_settings = MagicMock()
        mock_settings.llm_provider = "anthropic"
        mock_settings.anthropic_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        thinking_block = MagicMock(type="thinking")
        del thinking_block.text  # ThinkingBlock has no .text attribute
        text_block = MagicMock(type="text", text="Generated anthropic text")
        mock_client.messages.create.return_value = MagicMock(content=[thinking_block, text_block])
        mock_anthropic_class.return_value = mock_client

        provider = LLMProvider()
        result = await provider.generate_text("prompt")

        assert result == "Generated anthropic text"

    @patch('common.llm_provider.get_llm_settings')
    @patch('openai.OpenAI')
    async def test_openai_generate_text(self, mock_openai_class, mock_get_settings):
        mock_settings = MagicMock()
        mock_settings.llm_provider = "openai"
        mock_settings.openai_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        mock_choice = MagicMock(message=MagicMock(content="Generated openai text"))
        mock_client.chat.completions.create.return_value = MagicMock(choices=[mock_choice])
        mock_openai_class.return_value = mock_client

        provider = LLMProvider()
        result = await provider.generate_text("prompt")

        assert result == "Generated openai text"

    @patch('common.llm_provider.get_llm_settings')
    @patch('groq.Groq')
    async def test_groq_generate_text(self, mock_groq_class, mock_get_settings):
        mock_settings = MagicMock()
        mock_settings.llm_provider = "groq"
        mock_settings.groq_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        mock_choice = MagicMock(message=MagicMock(content="Generated groq text"))
        mock_client.chat.completions.create.return_value = MagicMock(choices=[mock_choice])
        mock_groq_class.return_value = mock_client

        provider = LLMProvider()
        result = await provider.generate_text("prompt")

        assert result == "Generated groq text"

    @patch('common.llm_provider.get_llm_settings')
    @patch('openai.OpenAI')
    async def test_openrouter_generate_text(self, mock_openai_class, mock_get_settings):
        mock_settings = MagicMock()
        mock_settings.llm_provider = "openrouter"
        mock_settings.openrouter_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        mock_choice = MagicMock(message=MagicMock(content="Generated openrouter text"))
        mock_client.chat.completions.create.return_value = MagicMock(choices=[mock_choice])
        mock_openai_class.return_value = mock_client

        provider = LLMProvider()
        result = await provider.generate_text("prompt")

        assert result == "Generated openrouter text"
        mock_client.chat.completions.create.assert_called_once_with(
            model="google/gemma-4-31b-it",
            messages=[{"role": "user", "content": "prompt"}],
            max_tokens=4000,
        )

    async def test_unsupported_provider_raises_error(self):
        """The provider-branch else in generate_text is defensive/unreachable via normal
        construction (init already raises for unsupported providers) -- bypass __init__
        via __new__ to exercise it directly."""
        provider = LLMProvider.__new__(LLMProvider)
        provider.provider = "unknown"
        provider.client = MagicMock()
        provider.model = "some-model"

        with pytest.raises(ValueError, match="Unsupported provider"):
            await provider.generate_text("prompt")


class TestGenerateTextWithImage:
    """Test generate_text_with_image() -- used by scrapper/image_sourcing.py's relevance check."""

    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_gemini_generate_text_with_image(self, mock_post, mock_get_settings):
        mock_post.return_value.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": '{"relevant": true}'}]}}]}
        mock_settings = MagicMock()
        mock_settings.llm_provider = "gemini"
        mock_settings.gemini_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        provider = LLMProvider()
        result = await provider.generate_text_with_image("prompt", b"fake-bytes", "image/jpeg")

        assert result == '{"relevant": true}'
        assert mock_post.call_args.kwargs["json"]["contents"] == [{"parts": [
            {"text": "prompt"}, {"inline_data": {"mime_type": "image/jpeg", "data": "ZmFrZS1ieXRlcw=="}}]}]

    @patch('common.llm_provider.get_llm_settings')
    @patch('anthropic.Anthropic')
    async def test_anthropic_generate_text_with_image(self, mock_anthropic_class, mock_get_settings):
        mock_settings = MagicMock()
        mock_settings.llm_provider = "anthropic"
        mock_settings.anthropic_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        text_block = MagicMock(type="text", text='{"relevant": false}')
        mock_client.messages.create.return_value = MagicMock(content=[text_block])
        mock_anthropic_class.return_value = mock_client

        provider = LLMProvider()
        result = await provider.generate_text_with_image("prompt", b"fake-bytes", "image/jpeg", max_tokens=500)

        assert result == '{"relevant": false}'
        mock_client.messages.create.assert_called_once_with(
            model="claude-sonnet-5",
            max_tokens=500,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image", "source": {
                        "type": "base64", "media_type": "image/jpeg", "data": "ZmFrZS1ieXRlcw==",
                    }},
                    {"type": "text", "text": "prompt"},
                ],
            }],
        )

    @patch('common.llm_provider.get_llm_settings')
    @patch('anthropic.Anthropic')
    async def test_anthropic_generate_text_with_image_passes_effort_through(
        self, mock_anthropic_class, mock_get_settings
    ):
        mock_settings = MagicMock()
        mock_settings.llm_provider = "anthropic"
        mock_settings.anthropic_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        text_block = MagicMock(type="text", text='{"relevant": true}')
        mock_client.messages.create.return_value = MagicMock(content=[text_block])
        mock_anthropic_class.return_value = mock_client

        provider = LLMProvider()
        await provider.generate_text_with_image("prompt", b"fake-bytes", "image/jpeg", effort="medium")

        assert mock_client.messages.create.call_args.kwargs["output_config"] == {"effort": "medium"}

    @patch('common.llm_provider.get_llm_settings')
    @patch('openai.OpenAI')
    async def test_openrouter_generate_text_with_image(self, mock_openai_class, mock_get_settings):
        mock_settings = MagicMock()
        mock_settings.llm_provider = "openrouter"
        mock_settings.openrouter_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        mock_client = MagicMock()
        mock_choice = MagicMock(message=MagicMock(content='{"cohesive": true}'))
        mock_client.chat.completions.create.return_value = MagicMock(choices=[mock_choice])
        mock_openai_class.return_value = mock_client

        provider = LLMProvider()
        result = await provider.generate_text_with_image("prompt", b"fake-bytes", "image/jpeg", max_tokens=500)

        assert result == '{"cohesive": true}'
        mock_client.chat.completions.create.assert_called_once_with(
            model="google/gemma-4-31b-it",
            max_tokens=500,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": "prompt"},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64,ZmFrZS1ieXRlcw=="},
                    },
                ],
            }],
        )

    @patch('common.llm_provider.get_llm_settings')
    @patch('openai.OpenAI')
    async def test_openai_not_implemented(self, mock_openai_class, mock_get_settings):
        mock_settings = MagicMock()
        mock_settings.llm_provider = "openai"
        mock_settings.openai_api_key = "test-key"
        mock_settings.llm_model = None
        mock_get_settings.return_value = mock_settings

        provider = LLMProvider()

        with pytest.raises(NotImplementedError):
            await provider.generate_text_with_image("prompt", b"fake-bytes", "image/jpeg")


class TestOllamaProvider:
    """The local, self-hosted provider -- no SDK, reached over its own REST API."""

    def _mock_settings(self):
        settings = MagicMock()
        settings.llm_provider = "ollama"
        settings.ollama_base_url = "http://localhost:11434"
        settings.llm_model = None
        return settings

    @patch('common.llm_provider.get_llm_settings')
    def test_default_model(self, mock_get_settings):
        mock_get_settings.return_value = self._mock_settings()

        provider = LLMProvider()

        assert provider.model == "qwen3.5:9b"
        assert provider.client is None  # no SDK client -- REST calls only

    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_generate_text(self, mock_post, mock_get_settings):
        mock_get_settings.return_value = self._mock_settings()
        mock_post.return_value = MagicMock(
            json=lambda: {"message": {"content": '{"ok": true}'}},
        )

        provider = LLMProvider()
        result = await provider.generate_text("prompt", max_tokens=2000)

        assert result == '{"ok": true}'
        call = mock_post.call_args
        assert call.args[0] == "http://localhost:11434/api/chat"
        assert call.kwargs["json"]["model"] == "qwen3.5:9b"
        assert call.kwargs["json"]["messages"] == [{"role": "user", "content": "prompt"}]
        assert call.kwargs["json"]["think"] is False
        assert call.kwargs["json"]["options"] == {"num_predict": 2000}
        assert call.kwargs["timeout"] == 300

    @patch('common.llm_provider.get_llm_settings')
    @patch('common.llm_provider.requests.post')
    async def test_generate_text_with_image(self, mock_post, mock_get_settings):
        mock_get_settings.return_value = self._mock_settings()
        mock_post.return_value = MagicMock(
            json=lambda: {"message": {"content": '{"cohesive": true}'}},
        )

        provider = LLMProvider()
        result = await provider.generate_text_with_image("prompt", b"fake-bytes", "image/jpeg")

        assert result == '{"cohesive": true}'
        payload = mock_post.call_args.kwargs["json"]
        assert payload["messages"][0]["images"] == ["ZmFrZS1ieXRlcw=="]
        assert payload["options"] == {"num_predict": 8000}  # generate_text_with_image's default

    @patch('common.llm_provider.get_llm_settings')
    def test_provider_override_does_not_disturb_the_default(self, mock_get_settings):
        """LLMProvider(provider=...) is used to run one step against a different provider than
        the rest of the pipeline -- confirm the no-arg default still reads settings as before."""
        settings = self._mock_settings()
        settings.llm_provider = "gemini"
        settings.gemini_api_key = "test-key"
        mock_get_settings.return_value = settings

        default_provider = LLMProvider()
        overridden_provider = LLMProvider(provider="ollama")

        assert default_provider.provider == "gemini"
        assert overridden_provider.provider == "ollama"
