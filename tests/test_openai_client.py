from repro.llm import OpenAIClient


class _FakeChoice:
    def __init__(self, content):
        self.message = type("M", (), {"content": content})


class _FakeCompletions:
    def __init__(self, content):
        self._content = content
        self.last_kwargs = None

    def create(self, **kwargs):
        self.last_kwargs = kwargs
        return type("Resp", (), {"choices": [_FakeChoice(self._content)]})


class _FakeOpenAI:
    def __init__(self, content):
        self.chat = type("Chat", (), {"completions": _FakeCompletions(content)})


def test_openai_client_assembles_messages_and_returns_content():
    fake = _FakeOpenAI('{"ok": true}')
    client = OpenAIClient(api_key="sk-test", model="gpt-x", _client=fake)
    out = client.complete_json("SYS", [{"type": "text", "text": "hello"}])
    assert out == '{"ok": true}'
    kw = fake.chat.completions.last_kwargs
    assert kw["model"] == "gpt-x"
    assert kw["messages"][0] == {"role": "system", "content": "SYS"}
    assert kw["messages"][1] == {"role": "user", "content": [{"type": "text", "text": "hello"}]}
    assert kw["response_format"] == {"type": "json_object"}
    assert client.model_tag == "gpt-x"


def test_openai_client_handles_none_content():
    fake = _FakeOpenAI(None)
    client = OpenAIClient(api_key="sk-test", model="gpt-x", _client=fake)
    assert client.complete_json("S", [{"type": "text", "text": "x"}]) == ""


class _FakeUsage:
    def __init__(self, prompt, completion):
        self.prompt_tokens = prompt
        self.completion_tokens = completion
        self.total_tokens = prompt + completion


class _FakeCompletionsWithUsage:
    def __init__(self, content, usage):
        self._content = content
        self._usage = usage

    def create(self, **kwargs):
        return type("Resp", (), {"choices": [_FakeChoice(self._content)], "usage": self._usage})


class _FakeOpenAIWithUsage:
    def __init__(self, content, usage):
        self.chat = type("Chat", (), {"completions": _FakeCompletionsWithUsage(content, usage)})


def test_openai_client_captures_usage():
    fake = _FakeOpenAIWithUsage('{"ok": true}', _FakeUsage(120, 30))
    client = OpenAIClient(api_key="sk-test", model="gpt-x", _client=fake)
    assert client.last_usage is None
    client.complete_json("S", [{"type": "text", "text": "x"}])
    assert client.last_usage == {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}


def test_openai_client_last_usage_none_when_resp_has_no_usage():
    fake = _FakeOpenAI('{"ok": true}')  # Resp without .usage
    client = OpenAIClient(api_key="sk-test", model="gpt-x", _client=fake)
    client.complete_json("S", [{"type": "text", "text": "x"}])
    assert client.last_usage is None


def test_openai_client_forwards_temperature_when_set():
    fake = _FakeOpenAI('{"ok": true}')
    client = OpenAIClient(api_key="sk-test", model="gpt-x", _client=fake)
    client.complete_json("S", [{"type": "text", "text": "x"}], temperature=0.0)
    assert fake.chat.completions.last_kwargs["temperature"] == 0.0


def test_openai_client_omits_temperature_when_none():
    fake = _FakeOpenAI('{"ok": true}')
    client = OpenAIClient(api_key="sk-test", model="gpt-x", _client=fake)
    client.complete_json("S", [{"type": "text", "text": "x"}])
    assert "temperature" not in fake.chat.completions.last_kwargs
