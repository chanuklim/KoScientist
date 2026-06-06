import repro.config as config


def test_get_model_defaults(monkeypatch):
    monkeypatch.delenv("REPRO_LLM_MODEL", raising=False)
    assert config.get_model() == "gpt-5.4-mini"


def test_get_model_env_override(monkeypatch):
    monkeypatch.setenv("REPRO_LLM_MODEL", "gpt-x")
    assert config.get_model() == "gpt-x"


def test_get_openai_api_key_present(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert config.get_openai_api_key() == "sk-test"


def test_get_openai_api_key_missing_raises(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    try:
        config.get_openai_api_key()
        assert False, "expected RuntimeError"
    except RuntimeError as exc:
        assert "OPENAI_API_KEY" in str(exc)
