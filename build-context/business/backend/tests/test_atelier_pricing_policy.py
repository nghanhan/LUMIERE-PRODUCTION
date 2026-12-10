"""Isolated Atelier pricing tests; no database or provider access."""
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import json

import pytest

from app.services import atelier_pricing as pricing


ROOT = Path(__file__).parents[3]
ROOT = Path(__file__).resolve().parents[4]
POLICY = ROOT / "private" / "atelier" / "business" / "pricing-rates.json"

def make_design(category, material=1, gemstone=None, stone_free=True, **form):
    design_id = uuid4()
    return SimpleNamespace(
        id=design_id, user_id=7, requirements_sha256="a" * 64,
        proposal_sha256="b" * 64, selected_generation_id=design_id,
        category_id=category, material_id=material, gemstone_id=gemstone,
        stone_free=stone_free, requirements_snapshot={"intent": {"form": form}},
        estimated_price_vnd=None, pricing_snapshot=None,
    )


def image_for(design):
    return SimpleNamespace(id=design.id, design_id=design.id, user_id=design.user_id,
                           kind="image", status="succeeded", proposal_sha256=design.proposal_sha256,
                           image_sha256="c" * 64, version=1)


@pytest.fixture(autouse=True)
def configured_policy(monkeypatch):
    monkeypatch.setenv("LUMIERE_ATELIER_PRICING_CONFIG", str(POLICY))
    monkeypatch.delenv("LUMIERE_ATELIER_PRICING_POLICY", raising=False)
    monkeypatch.setenv("LUMIERE_ATELIER_PRICING_POLICY_REVOKED", "false")


def estimate(design):
    return pricing.calculate(design, image_for(design), pricing.load_policy(), datetime.now(timezone.utc))


def estimate_at(design, when):
    return pricing.calculate(design, image_for(design), pricing.load_policy(when), when)


@pytest.mark.parametrize("design, expected", [
    (make_design(1, gemstone=1, stone_free=False, **{"ring-mode":"single", "ring-size-1":"14", "ring-shape":"Halo", "ring-stone-shape":"Tròn", "ring-width":"1.5"}), "2240000"),
    (make_design(1, **{"ring-mode":"single", "ring-size-1":"14", "ring-shape":"Trơn", "ring-stone-shape":"Không đá", "ring-width":"2"}), "1290000"),
    (make_design(1, material=3, gemstone=1, stone_free=False, **{"ring-mode":"single", "ring-size-1":"18", "ring-shape":"Solitaire", "ring-stone-shape":"Tròn", "ring-width":"3"}), "5140000"),
    (make_design(2, gemstone=2, stone_free=False, **{"necklace-length":"50", "necklace-chain":"Dây mảnh", "pendant":"heart", "necklace-stones":"Một viên chủ"}), "2040000"),
    (make_design(4, **{"wrist-size":"17", "bracelet-style":"Dây mảnh", "charm":"heart", "charm-count":"3"}), "1540000"),
    (make_design(3, gemstone=2, stone_free=False, **{"earring-type":"Nụ", "earring-size":"Vừa", "earring-shape":"Trái tim", "earring-lock":"Chốt đẩy", "earring-symmetry":"symmetric"}), "1840000"),
    (make_design(1, **{"ring-mode":"pair", "ring-size-1":"14", "ring-size-2":"14", "ring-shape":"Trơn", "ring-stone-shape":"Không đá", "ring-width":"2"}), "2280000"),
])
def test_approved_examples(design, expected):
    result = estimate(design)
    assert result["status"] == "estimated"
    assert result["total_vnd"] == expected
    assert next(x for x in result["components"] if x["group"] == "fabrication")["amount_vnd"] == "300000"


@pytest.mark.parametrize("form_key, form_value", [
    ("ring-size-1", "9.9"), ("ring-size-1", "22.1"), ("ring-width", "1.4"),
    ("ring-width", "6.1"), ("necklace-length", "39.9"), ("necklace-length", "60.1"),
    ("wrist-size", "13.9"), ("wrist-size", "21.1"),
])
def test_outside_dimension_requires_manual_quote(form_key, form_value):
    form = {"ring-mode":"single", "ring-size-1":"14", "ring-shape":"Trơn", "ring-stone-shape":"Không đá", "ring-width":"2"}
    category = 1
    if form_key.startswith("necklace"):
        category = 2; form = {"necklace-length":"50", "necklace-chain":"Dây mảnh", "pendant":"heart", "necklace-stones":"Một viên chủ"}
    if form_key.startswith("wrist"):
        category = 4; form = {"wrist-size":"17", "bracelet-style":"Dây mảnh", "charm":"none"}
    form[form_key] = form_value
    assert estimate(make_design(category, **form))["status"] == "requires_manual_quote"


def test_manual_rules_and_policy_revocation(monkeypatch):
    assert estimate(make_design(4, **{"wrist-size":"17", "bracelet-style":"Dây mảnh", "charm":"heart", "charm-count":"6"}))["status"] == "requires_manual_quote"
    assert estimate(make_design(3, **{"earring-type":"Nụ", "earring-size":"Vừa", "earring-shape":"Tròn", "earring-lock":"Chốt đẩy", "earring-symmetry":"asymmetric"}))["status"] == "requires_manual_quote"
    monkeypatch.setenv("LUMIERE_ATELIER_PRICING_POLICY_REVOKED", "true")
    assert estimate(make_design(1, **{"ring-mode":"single", "ring-size-1":"14", "ring-shape":"Trơn", "ring-stone-shape":"Không đá", "ring-width":"2"}))["status"] == "pricing_unavailable"


def test_policy_file_has_approved_fabrication_fee():
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    assert policy["rates"]["fabrication_fee_vnd"] == 300000


def test_invalid_current_policy_does_not_fallback_to_environment(monkeypatch, tmp_path):
    invalid = tmp_path / "pricing.json"
    invalid.write_text('{"approved": false}', encoding="utf-8")
    monkeypatch.setenv("LUMIERE_ATELIER_PRICING_CONFIG", str(invalid))
    monkeypatch.setenv("LUMIERE_ATELIER_PRICING_POLICY", json.dumps({"approved": True, "schema_version": "atelier-pricing-v1"}))
    assert pricing.load_policy() is None


def test_preview_hash_is_stable_across_time_and_changes_with_image_or_policy():
    design = make_design(1, **{"ring-mode":"single", "ring-size-1":"14", "ring-shape":"Trơn", "ring-stone-shape":"Không đá", "ring-width":"2"})
    a = estimate_at(design, datetime(2026, 12, 10, 1, tzinfo=timezone.utc))
    b = estimate_at(design, datetime(2026, 12, 10, 2, tzinfo=timezone.utc))
    assert a["preview_sha256"] == b["preview_sha256"]
    assert a["sha256"] != b["sha256"]
    changed_image = image_for(design); changed_image.image_sha256 = "d" * 64
    changed = pricing.calculate(design, changed_image, pricing.load_policy(), datetime.now(timezone.utc))
    assert changed["preview_sha256"] != a["preview_sha256"]
    policy = pricing.load_policy(); policy = {**policy, "version": policy["version"] + "-changed"}
    changed_policy = pricing.calculate(design, image_for(design), policy, datetime.now(timezone.utc))
    assert changed_policy["preview_sha256"] != a["preview_sha256"]


def test_pair_width_is_charged_per_ring_and_fabrication_once():
    design = make_design(
        1,
        **{
            "ring-mode": "pair",
            "ring-size-1": "14",
            "ring-size-2": "18",
            "ring-shape": "Trơn",
            "ring-stone-shape": "Không đá",
            "ring-width": "3",
        }
    )

    result = estimate(design)

    assert result["status"] == "estimated"
    assert result["total_vnd"] == "2430000"

    assert next(
        line for line in result["components"]
        if line["group"] == "dimension"
    )["amount_vnd"] == "150000"

    assert next(
        line for line in result["components"]
        if line["group"] == "fabrication"
    )["amount_vnd"] == "300000"


@pytest.mark.parametrize("count", ["0", "-1", "1.5", "6", "NaN", "Infinity"])
def test_invalid_charm_count_is_manual_quote(count):
    result = estimate(make_design(4, **{"wrist-size":"17", "bracelet-style":"Dây mảnh", "charm":"heart", "charm-count":count}))
    assert result["status"] == "requires_manual_quote"


def test_conflicting_gemstone_requirements_are_manual_quote():
    design = make_design(1, gemstone=1, stone_free=True, **{"ring-mode":"single", "ring-size-1":"14", "ring-shape":"Halo", "ring-stone-shape":"Tròn", "ring-width":"2"})
    assert estimate(design)["status"] == "requires_manual_quote"
    design = make_design(1, stone_free=False, **{"ring-mode":"single", "ring-size-1":"14", "ring-shape":"Trơn", "ring-stone-shape":"Không đá", "ring-width":"2"})
    assert estimate(design)["status"] == "requires_manual_quote"


def test_tampered_snapshot_does_not_validate():
    design = make_design(1, **{"ring-mode":"single", "ring-size-1":"14", "ring-shape":"Trơn", "ring-stone-shape":"Không đá", "ring-width":"2"})
    snapshot = estimate(design)
    design.pricing_snapshot = snapshot
    design.estimated_price_vnd = pricing.official_amount(snapshot["total_vnd"])
    assert pricing.valid_snapshot(design, image_for(design), snapshot)
    snapshot["total_vnd"] = "1"
    assert not pricing.valid_snapshot(design, image_for(design), snapshot)
def test_missing_gemstone_for_halo_requires_manual_quote():
    design = make_design(
        1,
        gemstone=None,
        stone_free=False,
        **{
            "ring-mode": "single",
            "ring-size-1": "14",
            "ring-shape": "Halo",
            "ring-stone-shape": "Tròn",
            "ring-width": "2",
        }
    )

    result = estimate(design)

    assert result["status"] == "requires_manual_quote"


def test_necklace_conflicting_stone_placement():
    design = make_design(
        2,
        gemstone=1,
        stone_free=False,
        **{
            "necklace-length": "45",
            "necklace-chain": "Dây mảnh",
            "pendant": "heart",
            "necklace-stones": "Không đính đá",
        }
    )

    result = estimate(design)

    assert result["status"] == "requires_manual_quote"


def test_finalized_snapshot_validates():
    design = make_design(
        1,
        gemstone=1,
        stone_free=False,
        **{
            "ring-mode": "single",
            "ring-size-1": "14",
            "ring-shape": "Halo",
            "ring-stone-shape": "Tròn",
            "ring-width": "1.5",
        }
    )

    first = estimate_at(
        design,
        datetime(2026, 12, 10, 1, tzinfo=timezone.utc)
    )

    final = estimate_at(
        design,
        datetime(2026, 12, 10, 2, tzinfo=timezone.utc)
    )

    assert first["preview_sha256"] == final["preview_sha256"]
    assert first["sha256"] != final["sha256"]

    design.pricing_snapshot = final
    design.estimated_price_vnd = pricing.official_amount(
        final["total_vnd"]
    )

    assert final["total_vnd"] == "2240000"

    assert pricing.valid_snapshot(
        design,
        image_for(design),
        final
    )


def test_invalid_nested_policy_returns_unavailable(
    monkeypatch,
    tmp_path
):
    policy = pricing.load_policy()

    policy["rates"]["base_prices"]["ring"] = None

    invalid = tmp_path / "pricing.json"

    invalid.write_text(
        json.dumps(policy),
        encoding="utf-8"
    )

    monkeypatch.setenv(
        "LUMIERE_ATELIER_PRICING_CONFIG",
        str(invalid)
    )

    assert pricing.load_policy() is None