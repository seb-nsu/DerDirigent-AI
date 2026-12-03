from dirigent.catalog import Entry, Catalog, tier_choose, choose

RULES = {"raise_if": {"size": "large", "risk": "high"}, "lower_if": {"size": "small", "risk": "low"},
          "lower_allowed": ["tests", "review"], "escalation_after_rounds": 2}


def test_raise_at_high_risk():
    tier, reasons = tier_choose("standard", "implementation", "medium", "high", 0, RULES)
    assert tier == "strong" and "risk high" in ", ".join(reasons)


def test_lower_only_on_allowed_stages():
    assert tier_choose("standard", "review", "small", "low", 0, RULES)[0] == "cheap"
    assert tier_choose("standard", "implementation", "small", "low", 0, RULES)[0] == "standard"
    assert tier_choose("strong", "acceptance", "small", "low", 0, {**RULES, "lower_allowed": ["acceptance"]})[0] == "strong"


def test_escalation_and_upper_limit():
    assert tier_choose("standard", "implementation", None, None, 2, RULES)[0] == "strong"
    tier, reasons = tier_choose("strong", "implementation", "large", None, 2, RULES)
    assert tier == "strong" and "already the highest tier" in reasons


def test_missing_features_apply_as_base_value():
    assert tier_choose("standard", "tests", None, None, 0, RULES) == ("standard", ["base value standard"])


def _catalog():
    return Catalog(version="1", price_date=None, base_values={"*": "standard", "acceptance": "strong"}, executor={}, entries=[
        Entry(name="a", tier="standard", executor="x", model="m-a", projects=["*"]),
        Entry(name="b", tier="strong", executor="x", model="m-b", projects=["*"]),
        Entry(name="c", tier="strong", executor="y", model="m-c", projects=["secret"], private_allowed=False),
    ])


def test_raise_over_limit_stays_at_admissible_value():
    choice = choose(_catalog(), {"tier_choice": RULES}, "demo", "implementation", "implementer", risk="high", forbidden_models={"m-b"})
    assert choice.tier == "standard"
    assert any("not allowed" in h for h in choice.notices)


def test_private_project_only_approved_provider():
    choice = choose(_catalog(), {"private": True}, "demo", "acceptance", "rc")
    assert choice.candidates == []
    choice = choose(_catalog(), {"private": True}, "secret", "acceptance", "rc")
    assert [e.name for e in choice.candidates] == ["c"]


def test_default_off_project_file_and_role():
    settings = {"phases": {"review": {"executor": "x", "model": "free/model", "roles": {"security": {"model": "other_model/model"}}}}}
    assert choose(_catalog(), settings, "demo", "review", "quality").first.model == "free/model"
    assert choose(_catalog(), settings, "demo", "review", "security").first.model == "other_model/model"
    assert choose(_catalog(), settings, "demo", "review", "x", overwrite={"x": "cli/model"}).first.model == "cli/model"


def test_default_catalog_loads():
    k = Catalog.load()
    assert {e.tier for e in k.entries} == {"cheap", "standard", "strong"}
