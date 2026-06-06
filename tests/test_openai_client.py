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
