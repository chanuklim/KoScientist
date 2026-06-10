import json

from repro.implementer import implement_recipe
from repro.llm import FakeClient
from repro.schemas import ReproductionRecipe, TargetClaim, Tolerance


def _impl_json():
    return json.dumps({"files": {"main.py": "pass"}, "entrypoint": "python main.py", "deps": [], "gpu": False})


def _blob(fake):
    _, parts = fake.calls[0]
    return " ".join(p.get("text", "") for p in parts if p["type"] == "text")


def test_prompt_withholds_target_values_and_tolerances():
    recipe = ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        target_claims=[
            TargetClaim(key="qc", value=0.7317, units="", tolerance=Tolerance(type="abs", value=0.0421), source="Fig 2")
        ],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "qc" in blob and "Fig 2" in blob   # key/source는 전달된다
    assert "0.7317" not in blob               # 정답 값은 절대 전달되지 않는다
    assert "0.0421" not in blob               # tolerance도 전달되지 않는다
    assert "withheld" in blob                 # 블라인드 검증임을 모델에게 알린다


def test_prompt_scrubs_value_restated_outside_claims():
    recipe = ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        assumptions=["the reported threshold 0.7317 is taken from the text"],
        target_claims=[TargetClaim(key="qc", value=0.7317, tolerance=Tolerance(type="abs", value=0.02))],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "0.7317" not in blob               # 다른 필드에 재진술된 정답도 마스킹
    assert "[withheld]" in blob


def test_scrub_does_not_corrupt_other_numbers():
    # 10.5는 0.5를 부분 문자열로 포함하지만 토큰 경계 덕에 손상되면 안 된다
    recipe = ReproductionRecipe(
        governing_model="m",
        numerical_method="uses cutoff 10.5 in the sum",
        target_claims=[TargetClaim(key="qc", value=0.5, tolerance=Tolerance(type="abs", value=0.01))],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "10.5" in blob                     # 무관한 숫자는 그대로
