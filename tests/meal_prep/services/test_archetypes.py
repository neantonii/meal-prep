"""Archetypes resolved against the recipes (``data/archetypes.yaml``)."""

from __future__ import annotations

from pathlib import Path

import pytest

from meal_prep.dtos.archetypes import ArchetypesDTO
from meal_prep.enums import Mealtime
from meal_prep.library import load_library
from meal_prep.models.library import Library
from meal_prep.services.archetypes import prepare_archetypes

_REPO_ROOT = Path(__file__).resolve().parents[3]
_TARGET = {"kcal": 500, "protein_g": 40, "carbs_g": 50}


@pytest.fixture(scope="module")
def library() -> Library:
    return load_library(_REPO_ROOT / "data", _REPO_ROOT / "recipes")


def _with(*roles: dict[str, object]) -> ArchetypesDTO:
    """Every mealtime with the same one archetype made of ``roles``."""
    entry = {"target": _TARGET, "archetypes": [{"name": "test", "roles": roles}]}
    return ArchetypesDTO.model_validate({m.value: entry for m in Mealtime})


def test_the_authored_file_resolves_for_every_mealtime(library: Library):
    assert set(library.archetypes) == set(Mealtime)
    assert all(library.archetypes[m] for m in Mealtime)


def test_every_mealtime_has_its_own_target(library: Library):
    assert set(library.meal_targets) == set(Mealtime)
    snacks = library.meal_targets[Mealtime.SNACKS]
    assert snacks.kcal < library.meal_targets[Mealtime.LUNCH].kcal


def test_an_unknown_recipe_is_refused(library: Library):
    dto = _with({"name": "x", "recipes": ["no-such-recipe"]})
    with pytest.raises(ValueError, match="unknown recipe"):
        prepare_archetypes(dto, library.recipes)


def test_a_role_no_recipe_fits_is_refused():
    dto = _with({"name": "x", "categories": ["snacks"]})
    with pytest.raises(ValueError, match="no recipe fits"):
        prepare_archetypes(dto, {})


def test_a_recipe_fitting_two_roles_is_refused(library: Library):
    dto = _with(
        {"name": "a", "categories": ["snacks"]},
        {"name": "b", "recipes": ["honeycrisp-apple"]},
    )
    with pytest.raises(ValueError, match="fits roles a, b"):
        prepare_archetypes(dto, library.recipes)


def test_a_role_needs_a_pool_and_a_sane_count():
    with pytest.raises(ValueError, match="empty pool"):
        _with({"name": "x"})
    with pytest.raises(ValueError, match="fewest"):
        _with({"name": "x", "recipes": ["honeycrisp-apple"], "count": [2, 1]})


def test_a_mealtime_needs_a_target():
    entry = {"archetypes": [{"name": "t", "roles": [{"name": "x", "recipes": ["a"]}]}]}
    with pytest.raises(ValueError, match="target"):
        ArchetypesDTO.model_validate({m.value: entry for m in Mealtime})
