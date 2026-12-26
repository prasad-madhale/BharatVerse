"""
Unit tests for TopicGenerator.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from scrapper.topic_generator import MAX_REQUESTS, TopicGenerationError, TopicGenerator


def _make_generator(response_text: str) -> TopicGenerator:
    mock_provider = MagicMock()
    mock_provider.generate_text = AsyncMock(return_value=response_text)
    return TopicGenerator(llm_provider=mock_provider)


class TestGenerateTopics:
    async def test_returns_topics_from_valid_json_response(self):
        generator = _make_generator('["Battle of Plassey", "Rani Lakshmibai"]')

        topics = await generator.generate_topics(count=2, covered_topics=[])

        assert topics == ["Battle of Plassey", "Rani Lakshmibai"]

    async def test_gives_a_thinking_model_the_writing_ceiling_to_reason_and_answer_in(self, monkeypatch):
        monkeypatch.setattr("scrapper.topic_generator.get_llm_settings", lambda: MagicMock(generation_max_tokens=9000))
        generator = _make_generator('["Battle of Plassey"]')

        await generator.generate_topics(count=1, covered_topics=[])

        assert generator.llm_provider.generate_text.call_args.kwargs["max_tokens"] == 9000

    async def test_strips_markdown_code_fences(self):
        generator = _make_generator('```json\n["Battle of Plassey"]\n```')

        topics = await generator.generate_topics(count=1, covered_topics=[])

        assert topics == ["Battle of Plassey"]

    async def test_tolerates_literal_newline_inside_json_string_value(self):
        # Regression test: LLMs sometimes emit a raw newline inside a JSON string
        # value instead of the properly-escaped \n -- strict JSON parsing rejects
        # this outright even though the content itself is perfectly usable.
        generator = _make_generator('["Battle of\nPlassey"]')

        topics = await generator.generate_topics(count=1, covered_topics=[])

        assert topics == ["Battle of\nPlassey"]

    async def test_truncates_to_requested_count(self):
        generator = _make_generator('["Topic A", "Topic B", "Topic C"]')

        topics = await generator.generate_topics(count=2, covered_topics=[])

        assert topics == ["Topic A", "Topic B"]

    async def test_includes_covered_topics_in_prompt(self):
        mock_provider = MagicMock()
        mock_provider.generate_text = AsyncMock(return_value='["New Topic"]')
        generator = TopicGenerator(llm_provider=mock_provider)

        await generator.generate_topics(count=1, covered_topics=["Old Topic One", "Old Topic Two"])

        prompt_used = mock_provider.generate_text.call_args[0][0]
        assert "Old Topic One" in prompt_used
        assert "Old Topic Two" in prompt_used

    async def test_returns_the_fresh_topics_when_the_rest_stay_covered(self):
        generator = _make_generator('["Only One Topic"]')

        assert await generator.generate_topics(count=2, covered_topics=[]) == ["Only One Topic"]

    async def test_returns_the_fresh_topics_when_asking_for_replacements_fails(self):
        generator = _make_generator("")
        generator.llm_provider.generate_text.side_effect = ['["Hampi", "Ashoka"]', RuntimeError("busy")]

        assert await generator.generate_topics(count=2, covered_topics=["Ashoka"]) == ["Hampi"]

    async def test_raises_on_invalid_json(self):
        generator = _make_generator("not json at all")

        with pytest.raises(TopicGenerationError, match="not a JSON array"):
            await generator.generate_topics(count=1, covered_topics=[])

    async def test_raises_when_response_is_not_a_string_array(self):
        generator = _make_generator('[{"title": "Battle of Plassey"}]')

        with pytest.raises(TopicGenerationError, match="not a JSON array"):
            await generator.generate_topics(count=1, covered_topics=[])

    async def test_raises_when_response_contains_empty_strings(self):
        generator = _make_generator('["Battle of Plassey", ""]')

        with pytest.raises(TopicGenerationError, match="not a JSON array"):
            await generator.generate_topics(count=2, covered_topics=[])

    async def test_replaces_a_covered_topic_the_llm_proposes_anyway(self):
        generator = _make_generator("")
        generator.llm_provider.generate_text.side_effect = ['["mohenjo daro", "Rani ki Vav"]', '["Hampi"]']

        topics = await generator.generate_topics(count=2, covered_topics=["Mohenjo-daro"])

        assert topics == ["Rani ki Vav", "Hampi"]

    async def test_asks_only_for_the_missing_topics_and_rules_out_the_ones_it_has(self):
        generator = _make_generator("")
        generator.llm_provider.generate_text.side_effect = ['["Rani ki Vav", "Rani ki Vav"]', '["Hampi"]']

        await generator.generate_topics(count=2, covered_topics=["Ashoka"])

        second_prompt = generator.llm_provider.generate_text.await_args.args[0]
        assert "Propose 1 distinct" in second_prompt and "Ashoka, Rani ki Vav" in second_prompt

    async def test_gives_up_when_the_llm_keeps_repeating_covered_topics(self):
        generator = _make_generator('["Ashoka"]')

        with pytest.raises(TopicGenerationError, match="Requested 1"):
            await generator.generate_topics(count=1, covered_topics=["Ashoka"])

        assert generator.llm_provider.generate_text.await_count == MAX_REQUESTS
