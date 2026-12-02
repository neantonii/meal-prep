"""Archetypes: what a meal looks like (``docs/planner.md``, "Archetypes").

Authored in ``data/archetypes.yaml`` (the one place recipe groupings
live: recipes never say which role they play), validated against the
recipes by ``meal_prep.services.archetypes`` and held by the ``Library``
per mealtime, with each mealtime's macro target. The planner reads them;
nothing here solves anything.
"""

from __future__ import annotations

from dataclasses import dataclass

from meal_prep.enums import RecipeCategory

# A takeout meal: a dish with no recipe and no session.
TAKEOUT = "takeout"


@dataclass(frozen=True, slots=True)
class Role:
    """One part of an archetype: dishes from a pool and how many of them
    (``count``: fewest, most). The pool is recipe categories plus named
    recipes."""

    name: str
    categories: frozenset[RecipeCategory] = frozenset()
    recipe_ids: frozenset[str] = frozenset()
    count: tuple[int, int] = (1, 1)

    def accepts(self, recipe_id: str, category: RecipeCategory | None) -> bool:
        """Whether a dish belongs to this role's pool."""
        return recipe_id in self.recipe_ids or (
            category is not None and category in self.categories
        )


@dataclass(frozen=True, slots=True)
class Archetype:
    """A meal shape: a meal is this archetype only when every dish in it
    fits one of its roles and every role's count is met. A dish may be in
    the pool of one role only."""

    name: str
    roles: tuple[Role, ...]


@dataclass(frozen=True, slots=True)
class MealMacros:
    """Calories, protein and carbs of a meal (a mealtime's target, or what
    a logged dish brings)."""

    kcal: float
    protein_g: float
    carbs_g: float
