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
    # the instruction (before the recipe JSON) must steer target_claims to computed
    # RESULTS and away from input/control parameters
    instructions = blob.split("PAPERDOC JSON:")[0]
    assert "RESULTS" in instructions
    assert "Do NOT put input or control values" in instructions


def test_prompt_requests_importance():
    recipe_json = json.dumps({
        "governing_model": "m", "numerical_method": "n", "parameters": [], "inputs": [],
        "target_claims": [{"key": "t", "value": 1.0, "tolerance": {"type": "abs", "value": 0.1},
                           "importance": "primary"}],
        "assumptions": [], "confidence": {},
    })
    fake = FakeClient([recipe_json])
    recipe = extract_recipe(PaperDoc(paper_id="p"), fake)
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "importance" in blob
    assert recipe.target_claims[0].importance == "primary"


def test_prompt_requests_stated_and_concrete_values():
    from repro.recipe_extractor import extract_recipe
    from repro.schemas import PaperDoc
    from repro.llm import FakeClient
    import json

    recipe_json = json.dumps({
        "governing_model": "m", "numerical_method": "n",
        "parameters": [
            {"name": "k", "value": "3.5", "units": "", "stated": True},
            {"name": "tau", "value": "exposure time, not given", "units": "", "stated": False},
        ],
        "inputs": [], "target_claims": [], "assumptions": [], "confidence": {},
    })
    fake = FakeClient([recipe_json])
    recipe = extract_recipe(PaperDoc(paper_id="p"), fake)
    _, parts = fake.calls[0]
    blob = " ".join(p.get("text", "") for p in parts if p["type"] == "text")
    assert "stated" in blob
    assert recipe.parameters[0].stated is True
    assert recipe.parameters[1].stated is False


def test_prompt_requests_source_quote():
    from repro.recipe_extractor import extract_recipe, EXTRACT_INSTRUCTIONS
    assert "source_quote" in EXTRACT_INSTRUCTIONS
    assert "verbatim" in EXTRACT_INSTRUCTIONS.lower()


def test_extract_recipe_round_trips_definition():
    rj = json.dumps({
        "governing_model": "g",
        "numerical_method": "m",
        "parameters": [],
        "inputs": [],
        "target_claims": [
            {"key": "gamma", "value": 2.5, "units": "",
             "tolerance": {"type": "abs", "value": 0.1}, "source": "Eq 3",
             "definition": "degree exponent in P(k) ~ k^-gamma, positive"}
        ],
        "assumptions": [],
        "confidence": {"target_claims": "high"},
    })
    fake = FakeClient([rj])
    recipe = extract_recipe(_paper(), fake)
    assert recipe.target_claims[0].definition == "degree exponent in P(k) ~ k^-gamma, positive"


def test_prompt_requests_definition():
    from repro.recipe_extractor import EXTRACT_INSTRUCTIONS
    assert "definition" in EXTRACT_INSTRUCTIONS
    assert "MUST NOT contain the numeric value" in EXTRACT_INSTRUCTIONS  # blinding constraint stated


def test_prompt_requires_enriched_form_definition():
    from repro.recipe_extractor import EXTRACT_INSTRUCTIONS as I
    low = I.lower()
    # definition is mandatory for every claim
    assert "every claim" in low
    # value-free EXPECTED FORM dimensions are demanded
    assert "expected form" in low
    assert "admissible range" in low
    assert "sign convention" in low
    assert "normalization" in low
    assert "dimension class" in low
    # reinforced no-value ban: keep the legacy phrase AND add stronger tokens
    assert "MUST NOT contain the numeric value" in I
    assert "order of magnitude" in low
    assert "approximate" in low


def test_prompt_requests_free_classification():
    from repro.recipe_extractor import EXTRACT_INSTRUCTIONS, extract_recipe
    from repro.schemas import PaperDoc
    from repro.llm import FakeClient
    import json
    assert "free" in EXTRACT_INSTRUCTIONS
    recipe_json = json.dumps({
        "governing_model": "m", "numerical_method": "n",
        "parameters": [
            {"name": "k", "value": "3.0", "units": "", "stated": True, "free": False},
            {"name": "N", "value": "system size", "units": "", "stated": False, "free": True},
        ],
        "inputs": [], "target_claims": [], "assumptions": [], "confidence": {},
    })
    recipe = extract_recipe(PaperDoc(paper_id="p"), FakeClient([recipe_json]))
    assert recipe.parameters[1].free is True and recipe.parameters[1].stated is False


def test_extract_recipe_round_trips_rich_form_definition():
    rich = ("critical percolation threshold; a probability in [0,1]; dimensionless; "
            "the occupation fraction at which a giant component first appears; "
            "tends to a finite limit as the system grows")
    rj = json.dumps({
        "governing_model": "g", "numerical_method": "m", "parameters": [], "inputs": [],
        "target_claims": [
            {"key": "pc", "value": 0.59, "units": "",
             "tolerance": {"type": "abs", "value": 0.01}, "source": "Fig 1",
             "definition": rich}
        ],
        "assumptions": [], "confidence": {"target_claims": "high"},
    })
    recipe = extract_recipe(_paper(), FakeClient([rj]))
    assert recipe.target_claims[0].definition == rich
