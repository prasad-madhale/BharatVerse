"""
The daily GitHub Actions pipeline's own settings: read from .github/workflows/daily-pipeline.yml and loaded the way the
run would load them, every model role resolves to Google AI Studio (the `gemini` provider) with the model meant for it. Guards against a role silently
falling back to a default the CI runner cannot serve (the image check's default is a local Ollama model).
"""

import re
from pathlib import Path

import pytest

import common.config
import common.llm_provider
from common.config import LLMSettings
from scrapper.article_critic import ArticleCritic
from scrapper.article_generator import ArticleGenerator
from scrapper.image_sourcing import ImageSourcer

WORKFLOW = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "daily-pipeline.yml"


def pipeline_env():
    """The env block of the step that runs scrapper_main.py, as {NAME: value}."""
    text = WORKFLOW.read_text()
    step = text[text.index("name: Run the daily content pipeline"):]
    block = step[step.index("env:"):].split("\n\n")[0]
    return dict(re.findall(r"^\s+([A-Z_]+): (.+)$", block, re.M))


@pytest.fixture
def run_settings(monkeypatch):
    """The settings the workflow's run would load: its env, a stand-in key, and no developer .env."""
    env = {name: value for name, value in pipeline_env().items() if not value.startswith("${{")}
    settings = LLMSettings(_env_file=None, gemini_api_key="test-key", **{k.lower(): v for k, v in env.items()})
    monkeypatch.setattr(common.config, "_llm_settings", settings)
    monkeypatch.setattr(common.llm_provider, "_llm_provider", None)  # one cached by another test has other settings
    return settings


def test_gemma_writes_hydrogen_reviews_and_flash_lite_checks_the_images(run_settings):
    critic = ArticleCritic()
    generator = ArticleGenerator()

    assert (generator.llm_provider.provider, generator.llm_provider.model) == ("gemini", "gemma-4-31b-it")
    assert (critic.llm_provider.provider, critic.llm_provider.model) == ("gemini", "gemini-4-hydrogen")
    assert (critic.image_llm_provider.provider, critic.image_llm_provider.model) == ("gemini", "gemini-3.5-flash-lite")


def test_every_role_has_a_fallback_and_no_model_reviews_its_own_text(run_settings):
    critic = ArticleCritic()
    writer = ArticleGenerator().llm_provider

    assert writer.fallback_model == "gemini-3.6-flash"
    assert critic.llm_provider.fallback_model == "gemini-3.8-flash"
    assert critic.image_llm_provider.fallback_model == "gemini-3.1-flash-lite"
    assert {writer.model, writer.fallback_model}.isdisjoint({critic.llm_provider.model, critic.llm_provider.fallback_model})


def test_the_image_search_does_not_share_the_writers_provider(run_settings):
    """A failed image check would otherwise move the writer to its fallback model as well."""
    assert ImageSourcer().llm_provider is not ArticleGenerator().llm_provider


def test_the_key_comes_from_secrets_and_no_other_provider_is_configured():
    env = pipeline_env()

    assert env["GEMINI_API_KEY"] == "${{ secrets.GEMINI_API_KEY }}"
    assert not [name for name in env if name.endswith("_API_KEY") and name != "GEMINI_API_KEY"]


def test_the_schedule_stays_off():
    assert not re.search(r"^\s*schedule:", WORKFLOW.read_text(), re.M)
