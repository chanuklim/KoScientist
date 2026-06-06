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
