# Reproduction Engine — Plan 2: LLM Ingest + Recipe 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 논문 PDF를 구조화된 `PaperDoc`로 추출(Ingestor)하고, 그로부터 사람이 검토 가능한 `ReproductionRecipe`(검증 대상 수치 포함)를 생성(Recipe Extractor)하는, LLM 기반이지만 CI에서 결정론적으로 테스트되는 두 모듈을 구축한다.

**Architecture:** 모든 LLM 호출을 `LLMClient` 인터페이스 뒤로 추상화한다(의존성 주입). 실제 호출은 `OpenAIClient`, 테스트는 `FakeClient`(큐잉된 응답)와 `CassetteClient`(record/replay)로 비결정성을 제거한다. PDF는 하이브리드로 처리한다: pymupdf로 텍스트를 추출하고 각 페이지를 PNG로 렌더해 이미지로 함께 전달, LLM이 수식(LaTeX)·표·그림 수치를 복원한다. 모듈은 `complete_model()` 헬퍼로 LLM JSON 출력을 pydantic 스키마로 검증(1회 재시도)한다. Plan 1의 결정론적 코어(schemas/verifier/executor/runstore/cli) 위에 얹는다.

**Tech Stack:** Python 3.11+, pydantic v2, openai(>=1.40), pymupdf(>=1.24), python-dotenv, pytest. 모델 `gpt-5.4-mini`(env `REPRO_LLM_MODEL`로 변경 가능), 키 `OPENAI_API_KEY`(.env).

상세 설계 근거: [스펙 문서](../specs/2026-06-05-stem-paper-reproduction-agent-design.md) · 선행: [Plan 1](2026-06-05-reproduction-engine-plan1-deterministic-core.md)

---

## File Structure

```
AIScientist/
  pyproject.toml                 # MODIFY: add openai, pymupdf, python-dotenv deps
  src/repro/
    config.py                    # NEW: .env 로딩, API 키 / 모델명 접근
    schemas.py                   # MODIFY: add PaperDoc(+Equation/Table/Figure), ReproductionRecipe(+Parameter/RecipeInput)
    llm.py                       # NEW: LLMClient 프로토콜, FakeClient, CassetteClient, OpenAIClient, complete_model()
    ingestor.py                  # NEW: ingest_pdf(path, llm) -> PaperDoc  (pymupdf 하이브리드)
    recipe_extractor.py          # NEW: extract_recipe(paper, llm) -> ReproductionRecipe
    cli.py                       # MODIFY: add `ingest` and `extract-recipe` subcommands (llm 주입 가능)
  tests/
    test_schemas_plan2.py        # NEW
    test_llm.py                  # NEW (네트워크 없음, FakeClient/CassetteClient)
    test_ingestor.py             # NEW (pymupdf로 생성한 소형 PDF + FakeClient)
    test_recipe_extractor.py     # NEW (FakeClient)
    test_cli_plan2.py            # NEW (FakeClient 주입)
  scripts/
    live_eval.py                 # NEW: 시드 논문 대상 실제 LLM 평가 + cassette 녹화 (CI 아님, 수동)
```

설계 원칙: LLM 비의존 로직(스키마 검증, PDF 파싱 배선, cassette 키잉)은 모두 결정론적으로 테스트한다. 프롬프트 품질은 CI가 아니라 `scripts/live_eval.py`(라이브 평가)에서 측정한다.

---

## Task 1: 의존성 추가 + 설정 모듈 (.env 로딩)

**Files:**
- Modify: `pyproject.toml`
- Create: `src/repro/config.py`
- Test: `tests/test_config.py`

- [ ] **Step 1: `pyproject.toml`의 dependencies를 수정**

기존:
```toml
dependencies = ["pydantic>=2.6"]
```
로 바꿔:
```toml
dependencies = ["pydantic>=2.6", "openai>=1.40", "pymupdf>=1.24", "python-dotenv>=1.0"]
```

- [ ] **Step 2: 새 의존성 설치**

Run: `cd /Users/chanuklim/Project/AIScientist && .venv/bin/pip install -e ".[dev]"`
Expected: `Successfully installed ... openai ... pymupdf ... python-dotenv ...`

- [ ] **Step 3: 실패하는 테스트 작성** `tests/test_config.py`:
```python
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
```

- [ ] **Step 4: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_config.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'repro.config'`)

- [ ] **Step 5: 구현** `src/repro/config.py`:
```python
from __future__ import annotations

import os

from dotenv import load_dotenv

# Load .env once on import; real env vars (e.g. set in tests via monkeypatch) win.
load_dotenv(override=False)

DEFAULT_MODEL = "gpt-5.4-mini"


def get_model() -> str:
    return os.environ.get("REPRO_LLM_MODEL", DEFAULT_MODEL)


def get_openai_api_key() -> str:
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set (put it in .env or the environment)")
    return key
```

- [ ] **Step 6: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_config.py -v`
Expected: PASS (4 passed)

- [ ] **Step 7: 커밋**
```bash
git add pyproject.toml src/repro/config.py tests/test_config.py
git commit -m "feat: add openai/pymupdf deps and .env-backed config"
```
End the commit message with:
```
Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
```

---

## Task 2: Plan 2 스키마 (PaperDoc, ReproductionRecipe)

**Files:**
- Modify: `src/repro/schemas.py`
- Test: `tests/test_schemas_plan2.py`

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_schemas_plan2.py`:
```python
from repro.schemas import (
    Equation,
    Figure,
    PaperDoc,
    Parameter,
    RecipeInput,
    ReproductionRecipe,
    Table,
    TargetClaim,
    Tolerance,
)


def test_paperdoc_defaults_and_roundtrip():
    doc = PaperDoc(paper_id="p1", title="T", equations=[Equation(id="eq1", latex="x^2")])
    loaded = PaperDoc.model_validate_json(doc.model_dump_json())
    assert loaded == doc
    assert loaded.sections == {}
    assert loaded.tables == []
    assert loaded.figures == []


def test_figure_extracted_values_is_numeric_map():
    fig = Figure(id="f1", caption="c", extracted_values={"plateau": 0.5})
    assert fig.extracted_values["plateau"] == 0.5


def test_recipe_roundtrip_with_claims():
    recipe = ReproductionRecipe(
        governing_model="generating functions",
        numerical_method="self-consistent fixed point",
        parameters=[Parameter(name="mean_degree", value="3.0", units="")],
        inputs=[RecipeInput(name="degree_dist", source="text", how_to_obtain="given")],
        target_claims=[
            TargetClaim(key="critical_threshold", value=0.5, tolerance=Tolerance(type="rel", value=0.05))
        ],
        assumptions=["assumed undirected graph"],
        confidence={"governing_model": "high", "target_claims": "med"},
    )
    loaded = ReproductionRecipe.model_validate_json(recipe.model_dump_json())
    assert loaded == recipe
    assert loaded.target_claims[0].key == "critical_threshold"


def test_recipe_minimal_required_fields():
    recipe = ReproductionRecipe(governing_model="m", numerical_method="n")
    assert recipe.parameters == []
    assert recipe.target_claims == []
    assert recipe.confidence == {}


def test_confidence_rejects_invalid_level():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ReproductionRecipe(governing_model="m", numerical_method="n", confidence={"x": "maybe"})
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_schemas_plan2.py -v`
Expected: FAIL (`ImportError: cannot import name 'PaperDoc'`)

- [ ] **Step 3: `src/repro/schemas.py` 끝에 추가** (기존 모델은 그대로 두고 파일 끝에 append):
```python
class Equation(BaseModel):
    id: str
    latex: str
    context: str = ""


class Table(BaseModel):
    id: str
    caption: str = ""
    rows: list[list[str]] = Field(default_factory=list)


class Figure(BaseModel):
    id: str
    caption: str = ""
    extracted_values: dict[str, float] = Field(default_factory=dict)  # best-effort graph readings


class PaperDoc(BaseModel):
    paper_id: str
    title: str = ""
    sections: dict[str, str] = Field(default_factory=dict)
    equations: list[Equation] = Field(default_factory=list)
    tables: list[Table] = Field(default_factory=list)
    figures: list[Figure] = Field(default_factory=list)


class Parameter(BaseModel):
    name: str
    value: str  # string keeps "1.0", "exponential", "[1,2,3]" all expressible
    units: str = ""


class RecipeInput(BaseModel):
    name: str
    source: str = ""
    how_to_obtain: str = ""


class ReproductionRecipe(BaseModel):
    governing_model: str
    numerical_method: str
    parameters: list[Parameter] = Field(default_factory=list)
    inputs: list[RecipeInput] = Field(default_factory=list)
    target_claims: list[TargetClaim] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    # field name -> extraction confidence; surfaces what the agent guessed
    confidence: dict[str, Literal["low", "med", "high"]] = Field(default_factory=dict)
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_schemas_plan2.py -v`
Expected: PASS (5 passed)

- [ ] **Step 5: 커밋**
```bash
git add src/repro/schemas.py tests/test_schemas_plan2.py
git commit -m "feat: add PaperDoc and ReproductionRecipe schemas"
```
End with the Co-Authored-By line.

---

## Task 3: LLM 클라이언트 추상화 (FakeClient, CassetteClient, complete_model)

**Files:**
- Create: `src/repro/llm.py`
- Test: `tests/test_llm.py`

이 태스크는 네트워크를 전혀 쓰지 않는다. `OpenAIClient`(실 호출 어댑터)는 Task 4에서 추가한다.

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_llm.py`:
```python
import json

import pytest
from pydantic import BaseModel

from repro.llm import CassetteClient, FakeClient, complete_model


class _Toy(BaseModel):
    n: int


def test_fakeclient_returns_queued_responses_in_order():
    fake = FakeClient(['{"n": 1}', '{"n": 2}'])
    assert fake.complete_json("sys", [{"type": "text", "text": "a"}]) == '{"n": 1}'
    assert fake.complete_json("sys", [{"type": "text", "text": "b"}]) == '{"n": 2}'
    assert len(fake.calls) == 2


def test_complete_model_validates_first_response():
    fake = FakeClient(['{"n": 7}'])
    out = complete_model(fake, "sys", [{"type": "text", "text": "x"}], _Toy)
    assert out == _Toy(n=7)


def test_complete_model_retries_once_on_invalid_then_succeeds():
    fake = FakeClient(['{"n": "not-an-int"}', '{"n": 7}'])
    out = complete_model(fake, "sys", [{"type": "text", "text": "x"}], _Toy)
    assert out == _Toy(n=7)
    assert len(fake.calls) == 2
    # the retry prompt must include the validation error feedback
    retry_parts = fake.calls[1][1]
    assert any("failed schema validation" in p.get("text", "") for p in retry_parts)


def test_complete_model_raises_after_exhausting_retries():
    fake = FakeClient(['{"n": "bad"}', '{"n": "still-bad"}'])
    with pytest.raises(Exception):
        complete_model(fake, "sys", [{"type": "text", "text": "x"}], _Toy)


def test_cassette_records_via_inner_then_replays(tmp_path):
    inner = FakeClient(['{"n": 1}'])
    rec = CassetteClient(tmp_path, inner=inner, model_tag="toy")
    first = rec.complete_json("sys", [{"type": "text", "text": "x"}])
    assert first == '{"n": 1}'
    # replay: no inner needed, inner is exhausted, value comes from disk
    replay = CassetteClient(tmp_path, inner=None, model_tag="toy")
    assert replay.complete_json("sys", [{"type": "text", "text": "x"}]) == '{"n": 1}'


def test_cassette_miss_without_inner_raises(tmp_path):
    replay = CassetteClient(tmp_path, inner=None, model_tag="toy")
    with pytest.raises(KeyError):
        replay.complete_json("sys", [{"type": "text", "text": "never recorded"}])
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_llm.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'repro.llm'`)

- [ ] **Step 3: 구현** `src/repro/llm.py`:
```python
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Protocol, Type, TypeVar

from pydantic import BaseModel, ValidationError

M = TypeVar("M", bound=BaseModel)

# A user content part is an OpenAI-style dict: {"type": "text", "text": ...}
# or {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}.
Part = dict


class LLMClient(Protocol):
    model_tag: str

    def complete_json(self, system: str, user_parts: list[Part]) -> str:
        """Return the model's raw response as a JSON string."""
        ...


class FakeClient:
    """Test double: returns queued responses in order, records calls."""

    model_tag = "fake"

    def __init__(self, responses: list[str]):
        self._responses = list(responses)
        self.calls: list[tuple[str, list[Part]]] = []

    def complete_json(self, system: str, user_parts: list[Part]) -> str:
        self.calls.append((system, user_parts))
        if not self._responses:
            raise AssertionError("FakeClient ran out of queued responses")
        return self._responses.pop(0)


class CassetteClient:
    """Record/replay wrapper. On a cache hit, returns the recorded response;
    on a miss, calls `inner` (record mode) or raises KeyError (replay-only)."""

    def __init__(self, cassette_dir, inner: LLMClient | None = None, model_tag: str | None = None):
        self.dir = Path(cassette_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.inner = inner
        self.model_tag = model_tag or (inner.model_tag if inner else "cassette")

    def _key(self, system: str, user_parts: list[Part]) -> str:
        blob = json.dumps(
            {"model": self.model_tag, "system": system, "user_parts": user_parts},
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]

    def complete_json(self, system: str, user_parts: list[Part]) -> str:
        key = self._key(system, user_parts)
        path = self.dir / f"{key}.json"
        if path.exists():
            return json.loads(path.read_text())["response"]
        if self.inner is None:
            raise KeyError(f"cassette miss: {key} (no inner client to record)")
        response = self.inner.complete_json(system, user_parts)
        path.write_text(json.dumps({"system": system, "response": response}, ensure_ascii=False, indent=2))
        return response


def complete_model(
    llm: LLMClient,
    system: str,
    user_parts: list[Part],
    model_cls: Type[M],
    *,
    retries: int = 1,
) -> M:
    """Call the LLM and validate its JSON into model_cls, retrying once with the
    validation error fed back. Raises the last ValidationError if all attempts fail."""
    parts = list(user_parts)
    last_error: ValidationError | None = None
    for _ in range(retries + 1):
        raw = llm.complete_json(system, parts)
        try:
            return model_cls.model_validate_json(raw)
        except ValidationError as exc:
            last_error = exc
            parts = list(user_parts) + [
                {"type": "text", "text": f"Your previous output failed schema validation: {exc}. Reply with corrected JSON only."}
            ]
    assert last_error is not None
    raise last_error
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_llm.py -v`
Expected: PASS (6 passed)

- [ ] **Step 5: 커밋**
```bash
git add src/repro/llm.py tests/test_llm.py
git commit -m "feat: add LLMClient abstraction with fake + cassette test doubles"
```
End with the Co-Authored-By line.

---

## Task 4: OpenAIClient 실 호출 어댑터

**Files:**
- Modify: `src/repro/llm.py`
- Test: `tests/test_openai_client.py`

`OpenAIClient`는 실제 OpenAI 호출이라 단위 테스트는 호출을 가짜 객체로 주입해 메시지 조립만 검증한다(네트워크 없음). 실제 응답 품질은 Task 8 라이브 평가에서 본다.

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_openai_client.py`:
```python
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
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_openai_client.py -v`
Expected: FAIL (`ImportError: cannot import name 'OpenAIClient'`)

- [ ] **Step 3: `src/repro/llm.py` 끝에 추가**:
```python
class OpenAIClient:
    """Real adapter over the OpenAI Python SDK. Uses JSON mode; the caller's
    system/user parts must instruct the model to return a single JSON object."""

    def __init__(self, api_key: str, model: str, _client=None):
        if _client is None:  # pragma: no cover - exercised only against the live API
            from openai import OpenAI

            _client = OpenAI(api_key=api_key)
        self._client = _client
        self.model = model
        self.model_tag = model

    def complete_json(self, system: str, user_parts: list[Part]) -> str:
        resp = self._client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user_parts},
            ],
            response_format={"type": "json_object"},
        )
        return resp.choices[0].message.content or ""
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_openai_client.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: 커밋**
```bash
git add src/repro/llm.py tests/test_openai_client.py
git commit -m "feat: add OpenAIClient JSON-mode adapter"
```
End with the Co-Authored-By line.

---

## Task 5: Ingestor (PDF → PaperDoc, pymupdf 하이브리드)

**Files:**
- Create: `src/repro/ingestor.py`
- Test: `tests/test_ingestor.py`

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_ingestor.py`:
```python
import json

import pymupdf

from repro.ingestor import ingest_pdf
from repro.llm import FakeClient
from repro.schemas import PaperDoc


def _make_pdf(path, text="Critical threshold is 0.5 for the giant component."):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    doc.save(str(path))
    doc.close()


def _paperdoc_json():
    return json.dumps({
        "paper_id": "tmp",
        "title": "Percolation",
        "sections": {"results": "threshold 0.5"},
        "equations": [{"id": "eq1", "latex": "S = 1 - G_0(u)"}],
        "tables": [],
        "figures": [{"id": "f1", "caption": "giant component", "extracted_values": {"threshold": 0.5}}],
    })


def test_ingest_pdf_returns_validated_paperdoc(tmp_path):
    pdf = tmp_path / "paper.pdf"
    _make_pdf(pdf)
    fake = FakeClient([_paperdoc_json()])
    doc = ingest_pdf(pdf, fake, paper_id="seed1")
    assert isinstance(doc, PaperDoc)
    assert doc.paper_id == "seed1"  # paper_id argument overrides model output
    assert doc.equations[0].latex == "S = 1 - G_0(u)"


def test_ingest_pdf_passes_text_and_image_parts(tmp_path):
    pdf = tmp_path / "paper.pdf"
    _make_pdf(pdf, text="UNIQUE_MARKER_TEXT")
    fake = FakeClient([_paperdoc_json()])
    ingest_pdf(pdf, fake)
    system, parts = fake.calls[0]
    text_blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "UNIQUE_MARKER_TEXT" in text_blob  # extracted text reached the model
    assert any(p["type"] == "image_url" for p in parts)  # at least one page image


def test_ingest_pdf_defaults_paper_id_to_filename_stem(tmp_path):
    pdf = tmp_path / "myfile.pdf"
    _make_pdf(pdf)
    fake = FakeClient([_paperdoc_json()])
    doc = ingest_pdf(pdf, fake)
    assert doc.paper_id == "myfile"
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_ingestor.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'repro.ingestor'`)

- [ ] **Step 3: 구현** `src/repro/ingestor.py`:
```python
from __future__ import annotations

import base64
from pathlib import Path

import pymupdf

from .llm import LLMClient, complete_model
from .schemas import PaperDoc

INGEST_SYSTEM = (
    "You convert a scientific paper into a structured PaperDoc JSON object. "
    "You are given the extracted text and one image per page. Recover governing "
    "equations as LaTeX (use the page images, which render math the text loses). "
    "Reply with a single JSON object and nothing else."
)

INGEST_INSTRUCTIONS = (
    "Produce a JSON object with these keys: "
    "paper_id (string, may be empty), title (string), sections (object of "
    "section-name -> text), equations (array of {id, latex, context}), tables "
    "(array of {id, caption, rows}), figures (array of {id, caption, "
    "extracted_values}). extracted_values is an object of named numeric readings "
    "you can confidently read from a figure (else an empty object). Prefer numbers "
    "stated in text/tables; figure readings are best-effort. Output JSON only."
)

MAX_PAGES = 20


def ingest_pdf(pdf_path, llm: LLMClient, *, paper_id: str | None = None, max_pages: int = MAX_PAGES) -> PaperDoc:
    pdf_path = Path(pdf_path)
    doc = pymupdf.open(str(pdf_path))
    try:
        texts: list[str] = []
        images: list[str] = []
        for i, page in enumerate(doc):
            if i >= max_pages:
                break
            texts.append(page.get_text())
            png = page.get_pixmap(dpi=150).tobytes("png")
            images.append(base64.b64encode(png).decode("ascii"))
    finally:
        doc.close()

    full_text = "\n\n".join(texts)
    user_parts: list[dict] = [{"type": "text", "text": INGEST_INSTRUCTIONS + "\n\nEXTRACTED TEXT:\n" + full_text}]
    for b64 in images:
        user_parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})

    paper = complete_model(llm, INGEST_SYSTEM, user_parts, PaperDoc)
    resolved_id = paper_id or pdf_path.stem
    return paper.model_copy(update={"paper_id": resolved_id})
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_ingestor.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: 커밋**
```bash
git add src/repro/ingestor.py tests/test_ingestor.py
git commit -m "feat: add hybrid PDF ingestor producing PaperDoc"
```
End with the Co-Authored-By line.

---

## Task 6: Recipe Extractor (PaperDoc → ReproductionRecipe)

**Files:**
- Create: `src/repro/recipe_extractor.py`
- Test: `tests/test_recipe_extractor.py`

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_recipe_extractor.py`:
```python
import json

from repro.recipe_extractor import extract_recipe
from repro.llm import FakeClient
from repro.schemas import PaperDoc, ReproductionRecipe


def _paper():
    return PaperDoc(paper_id="seed1", title="Percolation", sections={"results": "threshold 0.5"})


def _recipe_json():
    return json.dumps({
        "governing_model": "generating functions for arbitrary degree distribution",
        "numerical_method": "self-consistent fixed-point iteration for u",
        "parameters": [{"name": "distribution", "value": "exponential", "units": ""}],
        "inputs": [{"name": "degree_dist", "source": "text", "how_to_obtain": "given in paper"}],
        "target_claims": [
            {"key": "critical_threshold", "value": 0.5, "units": "", "tolerance": {"type": "rel", "value": 0.05}, "source": "Fig 2"}
        ],
        "assumptions": ["undirected graph"],
        "confidence": {"governing_model": "high", "target_claims": "med"},
    })


def test_extract_recipe_returns_validated_recipe():
    fake = FakeClient([_recipe_json()])
    recipe = extract_recipe(_paper(), fake)
    assert isinstance(recipe, ReproductionRecipe)
    assert recipe.target_claims[0].key == "critical_threshold"
    assert recipe.confidence["governing_model"] == "high"


def test_extract_recipe_sends_paperdoc_to_model():
    fake = FakeClient([_recipe_json()])
    extract_recipe(_paper(), fake)
    system, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "seed1" in blob  # the PaperDoc JSON (incl. paper_id) was sent
    assert "target_claims" in system or "target_claims" in blob  # asked for claims
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_recipe_extractor.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'repro.recipe_extractor'`)

- [ ] **Step 3: 구현** `src/repro/recipe_extractor.py`:
```python
from __future__ import annotations

from .llm import LLMClient, complete_model
from .schemas import PaperDoc, ReproductionRecipe

EXTRACT_SYSTEM = (
    "You turn a structured PaperDoc into a ReproductionRecipe: the minimal, "
    "concrete plan to reproduce the paper's key results from scratch in code. "
    "Be explicit about anything the paper leaves unstated by listing it under "
    "assumptions, and rate your extraction confidence per field. Reply with a "
    "single JSON object and nothing else."
)

EXTRACT_INSTRUCTIONS = (
    "Produce a JSON object with keys: governing_model (string), numerical_method "
    "(string), parameters (array of {name, value, units}), inputs (array of "
    "{name, source, how_to_obtain}), target_claims (array of {key, value, units, "
    "tolerance:{type:'rel'|'abs', value}, source}), assumptions (array of "
    "strings), confidence (object mapping field name -> 'low'|'med'|'high'). "
    "target_claims are the specific numbers a reproduction must match; choose a "
    "sensible tolerance per claim. Output JSON only.\n\nPAPERDOC JSON:\n"
)


def extract_recipe(paper: PaperDoc, llm: LLMClient) -> ReproductionRecipe:
    user_parts = [{"type": "text", "text": EXTRACT_INSTRUCTIONS + paper.model_dump_json(indent=2)}]
    return complete_model(llm, EXTRACT_SYSTEM, user_parts, ReproductionRecipe)
```

- [ ] **Step 4: 테스트 통과 확인**

Run: `.venv/bin/pytest tests/test_recipe_extractor.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: 커밋**
```bash
git add src/repro/recipe_extractor.py tests/test_recipe_extractor.py
git commit -m "feat: add recipe extractor producing ReproductionRecipe"
```
End with the Co-Authored-By line.

---

## Task 7: CLI `ingest` + `extract-recipe` (LLM 주입 + 사람 검토 체크포인트)

**Files:**
- Modify: `src/repro/cli.py`
- Test: `tests/test_cli_plan2.py`

- [ ] **Step 1: 실패하는 테스트 작성** `tests/test_cli_plan2.py`:
```python
import json

import pymupdf

from repro.cli import main
from repro.llm import FakeClient
from repro.schemas import PaperDoc, ReproductionRecipe


def _make_pdf(path):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "threshold 0.5")
    doc.save(str(path))
    doc.close()


def _paperdoc_json():
    return json.dumps({"paper_id": "x", "title": "T", "sections": {}, "equations": [], "tables": [], "figures": []})


def _recipe_json():
    return json.dumps({
        "governing_model": "m", "numerical_method": "n", "parameters": [], "inputs": [],
        "target_claims": [{"key": "threshold", "value": 0.5, "tolerance": {"type": "rel", "value": 0.05}}],
        "assumptions": [], "confidence": {"governing_model": "high"},
    })


def test_ingest_writes_paperdoc(tmp_path, capsys):
    pdf = tmp_path / "paper.pdf"
    _make_pdf(pdf)
    out = tmp_path / "paperdoc.json"
    rc = main(["ingest", "--pdf", str(pdf), "--out", str(out), "--paper-id", "seed1"],
              llm=FakeClient([_paperdoc_json()]))
    assert rc == 0
    saved = PaperDoc.model_validate_json(out.read_text())
    assert saved.paper_id == "seed1"


def test_extract_recipe_writes_recipe_and_prints_review_notice(tmp_path, capsys):
    paper = tmp_path / "paperdoc.json"
    paper.write_text(_paperdoc_json())
    out = tmp_path / "recipe.json"
    rc = main(["extract-recipe", "--paper", str(paper), "--out", str(out)],
              llm=FakeClient([_recipe_json()]))
    assert rc == 0
    saved = ReproductionRecipe.model_validate_json(out.read_text())
    assert saved.target_claims[0].key == "threshold"
    assert "review" in capsys.readouterr().out.lower()  # human-review checkpoint notice


def test_extract_recipe_missing_input_returns_exit_2(tmp_path, capsys):
    rc = main(["extract-recipe", "--paper", str(tmp_path / "nope.json"), "--out", str(tmp_path / "r.json")],
              llm=FakeClient([_recipe_json()]))
    assert rc == 2
    assert "not found" in capsys.readouterr().err
```

- [ ] **Step 2: 테스트 실패 확인**

Run: `.venv/bin/pytest tests/test_cli_plan2.py -v`
Expected: FAIL (`TypeError: main() got an unexpected keyword argument 'llm'`)

- [ ] **Step 3: `src/repro/cli.py` 수정.**

3a. import 블록을 다음으로 교체(기존 import에 ingestor/recipe_extractor/config/PaperDoc 추가):
```python
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from .executor import LocalSubprocessExecutor
from .ingestor import ingest_pdf
from .recipe_extractor import extract_recipe
from .runstore import RunStore
from .schemas import CodeArtifact, PaperDoc, TargetClaim
from .verifier import verify
```

3b. `cmd_verify` 위에 다음 두 핸들러를 추가:
```python
def _build_llm():
    from . import config
    from .llm import OpenAIClient

    return OpenAIClient(api_key=config.get_openai_api_key(), model=config.get_model())


def cmd_ingest(args: argparse.Namespace, llm) -> int:
    llm = llm or _build_llm()
    try:
        paper = ingest_pdf(args.pdf, llm, paper_id=args.paper_id)
    except FileNotFoundError as exc:
        print(f"error: input file not found: {exc.filename}", file=sys.stderr)
        return 2
    Path(args.out).write_text(paper.model_dump_json(indent=2))
    print(f"PaperDoc written to {args.out}")
    return 0


def cmd_extract_recipe(args: argparse.Namespace, llm) -> int:
    llm = llm or _build_llm()
    try:
        paper = PaperDoc.model_validate_json(Path(args.paper).read_text())
    except FileNotFoundError as exc:
        print(f"error: input file not found: {exc.filename}", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"error: invalid PaperDoc: {exc}", file=sys.stderr)
        return 2
    recipe = extract_recipe(paper, llm)
    Path(args.out).write_text(recipe.model_dump_json(indent=2))
    print(f"ReproductionRecipe written to {args.out}")
    print("REVIEW the recipe before running reproduction: check assumptions, "
          "confidence, and that target_claims + tolerances match the paper.")
    return 0
```

3c. `cmd_verify` 시그니처를 `def cmd_verify(args: argparse.Namespace, llm=None) -> int:` 로 바꾼다(나머지 본문은 그대로; verify는 llm을 쓰지 않지만 통일된 호출 규약을 위해 인자만 받는다).

3d. `main`을 다음으로 교체:
```python
def main(argv: list[str] | None = None, llm=None) -> int:
    parser = argparse.ArgumentParser(prog="repro")
    sub = parser.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("verify", help="execute a CodeArtifact and score it against a recipe's target_claims")
    v.add_argument("--artifact", required=True, help="path to CodeArtifact JSON")
    v.add_argument("--recipe", required=True, help="path to recipe JSON containing target_claims")
    v.add_argument("--run-id", dest="run_id", default="run1", help="identifier for this run (default: run1)")
    v.add_argument("--runs-dir", dest="runs_dir", default="runs", help="base directory for run artifacts (default: runs)")
    v.add_argument("--timeout", type=float, default=60.0, help="executor wall-time limit in seconds (default: 60)")
    v.set_defaults(func=cmd_verify)

    g = sub.add_parser("ingest", help="extract a PaperDoc JSON from a paper PDF")
    g.add_argument("--pdf", required=True, help="path to the paper PDF")
    g.add_argument("--out", required=True, help="path to write the PaperDoc JSON")
    g.add_argument("--paper-id", dest="paper_id", default=None, help="paper id (default: PDF filename stem)")
    g.set_defaults(func=cmd_ingest)

    e = sub.add_parser("extract-recipe", help="produce a ReproductionRecipe JSON from a PaperDoc")
    e.add_argument("--paper", required=True, help="path to the PaperDoc JSON")
    e.add_argument("--out", required=True, help="path to write the ReproductionRecipe JSON")
    e.set_defaults(func=cmd_extract_recipe)

    args = parser.parse_args(argv)
    return args.func(args, llm)
```

3e. 파일 맨 아래 `if __name__ == "__main__": raise SystemExit(main())` 는 그대로 둔다.

- [ ] **Step 4: 테스트 통과 확인 + 전체 스위트**

Run: `.venv/bin/pytest tests/test_cli_plan2.py -v` → PASS (3 passed)
Run: `.venv/bin/pytest -q` → 전체 PASS (Plan 1의 32 + Plan 2 신규 모두)
Run: `.venv/bin/repro --help` → verify / ingest / extract-recipe 세 서브커맨드 표시

주의: `cmd_verify`의 호출이 이제 `args.func(args, llm)`로 두 번째 인자를 받으므로, Step 3c에서 `cmd_verify`가 `llm=None` 인자를 받도록 바꾸지 않으면 기존 verify 테스트가 깨진다. Step 3c를 반드시 적용했는지 확인하라.

- [ ] **Step 5: 커밋**
```bash
git add src/repro/cli.py tests/test_cli_plan2.py
git commit -m "feat: add ingest and extract-recipe CLI commands with review checkpoint"
```
End with the Co-Authored-By line.

---

## Task 8: 라이브 평가 스크립트 (시드 논문, 수동·CI 아님)

**Files:**
- Create: `scripts/live_eval.py`
- Create: `scripts/README.md`

이 태스크는 자동 테스트가 아니라, 실제 LLM으로 시드 논문(`arXiv:cond-mat/0007300`)을 ingest→extract 하고 cassette에 녹화하며 결과를 사람이 검토하는 수동 도구다. CI에서 실행하지 않는다.

- [ ] **Step 1: `scripts/live_eval.py` 작성**:
```python
"""Live evaluation: run the real LLM over a paper PDF, ingest -> extract-recipe,
record responses into a cassette, and save artifacts for human review.

NOT a CI test. Requires OPENAI_API_KEY in .env. Usage:
    .venv/bin/python scripts/live_eval.py --pdf path/to/paper.pdf --run-id seed1
"""
from __future__ import annotations

import argparse
from pathlib import Path

from repro import config
from repro.ingestor import ingest_pdf
from repro.llm import CassetteClient, OpenAIClient
from repro.recipe_extractor import extract_recipe
from repro.runstore import RunStore


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--run-id", dest="run_id", default="seed1")
    ap.add_argument("--runs-dir", dest="runs_dir", default="runs")
    ap.add_argument("--cassette-dir", dest="cassette_dir", default="tests/fixtures/cassettes")
    args = ap.parse_args()

    real = OpenAIClient(api_key=config.get_openai_api_key(), model=config.get_model())
    llm = CassetteClient(args.cassette_dir, inner=real)  # records on miss, replays on hit

    store = RunStore(Path(args.runs_dir))
    paper = ingest_pdf(args.pdf, llm, paper_id=args.run_id)
    store.save(args.run_id, "paperdoc", paper)
    print(f"[ingest] {len(paper.equations)} equations, {len(paper.figures)} figures")

    recipe = extract_recipe(paper, llm)
    store.save(args.run_id, "recipe", recipe)
    print(f"[extract] {len(recipe.target_claims)} target claims; confidence={recipe.confidence}")
    for c in recipe.target_claims:
        print(f"  - {c.key} = {c.value} {c.units} (tol {c.tolerance.type} {c.tolerance.value}) [{c.source}]")
    print(f"\nArtifacts saved under {args.runs_dir}/{args.run_id}/. REVIEW the recipe before reproduction.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: `scripts/README.md` 작성**:
```markdown
# Live evaluation

`live_eval.py` runs the real LLM over a paper PDF (ingest -> extract-recipe),
records responses into a cassette under `tests/fixtures/cassettes/`, and saves
`paperdoc.json` + `recipe.json` under `runs/<run-id>/` for human review.

Not run in CI (needs `OPENAI_API_KEY` and makes real API calls).

## Run on the seed paper (Newman et al., percolation)

1. Download the seed PDF (arXiv:cond-mat/0007300) to e.g. `runs/seed1.pdf`.
2. `.venv/bin/python scripts/live_eval.py --pdf runs/seed1.pdf --run-id seed1`
3. Inspect `runs/seed1/recipe.json`: are the target_claims, tolerances, and
   assumptions faithful to the paper? Hand-label a golden recipe from this for
   future regression use.
```

- [ ] **Step 3: 스크립트가 import 가능한지(구문) 확인** (실행은 키가 필요하므로 import만):

Run: `.venv/bin/python -c "import ast; ast.parse(open('scripts/live_eval.py').read()); print('ok')"`
Expected: `ok`

- [ ] **Step 4: 전체 스위트가 여전히 통과하는지 확인** (스크립트는 CI 비대상이지만 회귀 없음 확인):

Run: `.venv/bin/pytest -q`
Expected: 전체 PASS

- [ ] **Step 5: 커밋**
```bash
git add scripts/live_eval.py scripts/README.md
git commit -m "feat: add live evaluation script for seed-paper ingest+extract"
```
End with the Co-Authored-By line.

---

## Done Criteria (Plan 2)

- `.venv/bin/pytest`가 전부 통과한다 (Plan 1 + config/schemas/llm/openai/ingestor/recipe/cli-plan2).
- 모든 LLM 호출이 `LLMClient` 인터페이스 뒤에 있고, CI 테스트는 네트워크 없이 `FakeClient`/`CassetteClient`로 결정론적으로 동작한다.
- `repro ingest --pdf <p> --out paperdoc.json` 와 `repro extract-recipe --paper paperdoc.json --out recipe.json` 가 동작하며, extract 후 사람 검토 안내를 출력한다.
- `recipe.json`은 Plan 1의 `repro verify`가 소비하는 `target_claims` 포맷과 호환된다(같은 `TargetClaim` 스키마).
- `scripts/live_eval.py`로 시드 논문에 대해 실제 ingest→extract 를 돌리고 cassette에 녹화할 수 있다.

## 다음 단계 (이 플랜 범위 밖)
- **Plan 2b — Implementer**: `ReproductionRecipe` → `CodeArtifact`(math→code). 생성 코드가 출력 계약(`results.json`에 `output_keys`)을 지키도록 강제. `output_keys == target_claims.key` 불변식을 Implementer가 생성 시 보장.
- **Plan 3 — Orchestrator & E2E**: 수리 루프·실패 라우팅·예산·attempt log, 시드 논문 end-to-end `reproduced` 완주.
- 시드 논문 골든 recipe 픽스처 확정(라이브 평가 1회 후 손라벨) → Recipe Extractor 회귀 테스트로 승격.
```
