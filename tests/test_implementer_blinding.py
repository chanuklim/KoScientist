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


def test_definition_reaches_implementer_but_value_still_blinded():
    recipe = ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        target_claims=[
            TargetClaim(
                key="gamma", value=2.5, units="",
                tolerance=Tolerance(type="abs", value=0.1), source="Eq 3",
                definition="degree exponent in P(k) ~ k^-gamma, reported as a positive number",
            )
        ],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "degree exponent in P(k)" in blob   # definition is passed to the implementer
    assert "2.5" not in blob                    # target value still withheld
    assert "0.1" not in blob                    # tolerance still withheld


def test_conditions_reach_implementer_but_value_still_blinded():
    recipe = ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        target_claims=[
            TargetClaim(
                key="tau_c", value=6.33, units="",
                tolerance=Tolerance(type="abs", value=0.01), source="Fig 2a",
                conditions="kappa=2.1, r=0.15, tau swept",
            )
        ],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "kappa=2.1" in blob and "r=0.15" in blob   # conditions reach the implementer
    assert "6.33" not in blob                           # target value still withheld
    assert "0.01" not in blob                           # tolerance still withheld


def test_value_accidentally_inside_conditions_is_scrubbed():
    recipe = ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        target_claims=[
            TargetClaim(
                key="qc", value=0.7317,
                tolerance=Tolerance(type="abs", value=0.02),
                conditions="computed near the critical point where qc is about 0.7317",
            )
        ],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "0.7317" not in blob                     # value leaked into conditions is scrubbed
    assert "[withheld]" in blob
    assert "near the critical point" in blob        # the rest of the conditions text survives


def test_value_accidentally_inside_definition_is_scrubbed():
    recipe = ReproductionRecipe(
        governing_model="m",
        numerical_method="n",
        target_claims=[
            TargetClaim(
                key="qc", value=0.7317,
                tolerance=Tolerance(type="abs", value=0.02),
                definition="critical occupation probability; note it is about 0.7317 here",
            )
        ],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "0.7317" not in blob                  # value leaked into definition is scrubbed
    assert "[withheld]" in blob
    assert "critical occupation probability" in blob  # the definition text itself survives


def test_integer_valued_claim_does_not_scrub_unrelated_integers():
    # value=3.0의 :g 형태("3")가 무관한 독립 정수(Fig 3, 3 dimensions)를
    # 마스킹하면 recipe가 망가진다 — 소수 표기 "3.0"만 마스킹해야 한다.
    recipe = ReproductionRecipe(
        governing_model="Ising model in 3 dimensions, see Fig 3",
        numerical_method="n",
        assumptions=["the reported exponent 3.0 comes from Table 1"],
        target_claims=[TargetClaim(key="z", value=3.0, tolerance=Tolerance(type="abs", value=0.1))],
    )
    fake = FakeClient([_impl_json()])
    implement_recipe(recipe, fake)
    blob = _blob(fake)
    assert "3 dimensions" in blob and "Fig 3" in blob  # 맨 정수는 살아남는다
    assert "3.0" not in blob                            # 소수 재진술은 마스킹
    assert "[withheld]" in blob
