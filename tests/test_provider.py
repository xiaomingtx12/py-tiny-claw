from tiny_claw.cli import create_provider
from tiny_claw.provider import MockProvider
from tiny_claw.config import load_env_file
from tiny_claw.provider.config import anthropic_config, openai_compatible_config, qwen_config


def test_create_mock_provider() -> None:
    assert isinstance(create_provider("mock", None), MockProvider)


def test_provider_configs_have_default_models() -> None:
    assert anthropic_config().model == "claude-opus-4-8"
    assert openai_compatible_config().model == "glm-4.5-air"
    assert qwen_config().model == "qwen-plus"


def test_load_env_file_does_not_override_existing_env(tmp_path, monkeypatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("QWEN_API_KEY=from-file\nQWEN_MODEL=qwen-max\n", encoding="utf-8")
    monkeypatch.setenv("QWEN_API_KEY", "from-env")
    monkeypatch.delenv("QWEN_MODEL", raising=False)

    load_env_file(env_file)

    assert qwen_config().api_key == "from-env"
    assert qwen_config().model == "qwen-max"
