"""DeepSeek models can be served by another OpenAI-compatible host, such as an EU one."""

from config import settings
from services import ai_models, llm
from services.apply_pack import SelectedProject

GATEWAY = "https://api.example-gateway.eu/v1"


def _deepseek(monkeypatch, base_url):
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "deepseek_base_url", base_url)
    llm.get_llm.cache_clear()
    return llm.get_llm("deepseek", "deepseek/deepseek-v4.1-flash")


def test_requests_go_to_the_configured_host(monkeypatch):
    model = _deepseek(monkeypatch, GATEWAY)
    assert str(model.openai_api_base) == GATEWAY
    llm.get_llm.cache_clear()


def test_the_default_is_still_deepseek():
    assert type(settings).model_fields["deepseek_base_url"].default == (
        "https://api.deepseek.com"
    )


def test_the_user_note_names_the_host_that_processes_the_data(monkeypatch):
    monkeypatch.setattr(settings, "deepseek_base_url", GATEWAY)
    assert (
        ai_models.default_provider_note("deepseek")
        == "DeepSeek model, processed by api.example-gateway.eu."
    )
    monkeypatch.setattr(settings, "deepseek_base_url", "https://api.deepseek.com")
    assert "outside the EU" in ai_models.default_provider_note("deepseek")


def test_project_bullets_sent_as_objects_are_accepted():
    """Some models write project bullets the way job bullets are written."""
    project = SelectedProject.model_validate(
        {
            "name": "DocSearch",
            "bullets": [
                {"text": "Built retrieval", "has_real_metric": False},
                "Tested it",
            ],
        }
    )
    assert project.bullets == ["Built retrieval", "Tested it"]
