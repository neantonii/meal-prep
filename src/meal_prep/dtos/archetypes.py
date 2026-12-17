"""Archetypes DTO: the shape of ``data/archetypes.yaml``.

What a meal looks like, per mealtime (``docs/planner.md``, "Archetypes"):
each archetype is a set of roles, each role a pool of dishes (recipe
categories and named recipes) with a count. A meal no archetype fits is
planned against its mealtime's macro target instead (the catch-all).
Groupings categories can't express (which breakfast dishes go together)
live here, never on recipes. Parsing of the file lives in
``meal_prep.adapters.archetypes``; cross-checks against the recipes in
``meal_prep.services.archetypes``.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from meal_prep.dtos._normalize import normalize_slug
from meal_prep.enums import RecipeCategory


class RoleDTO(BaseModel):
    """One part of a meal: a pool of dishes and how many it takes."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, description="Shown in plan explanations")
    categories: list[RecipeCategory] = Field(
        default_factory=list, description="Every recipe of these categories"
    )
    recipes: list[str] = Field(
        default_factory=list, description="Named recipe ids, on top of categories"
    )
    count: tuple[int, int] = Field(
        default=(1, 1), description="[fewest, most] dishes the role takes"
    )

    @field_validator("recipes")
    @classmethod
    def validate_ids(cls, v: list[str]) -> list[str]:
        return [normalize_slug(i, field="Archetype recipe id") for i in v]

    @model_validator(mode="after")
    def check_pool_and_count(self) -> RoleDTO:
        if not (self.categories or self.recipes):
            raise ValueError(f"role '{self.name}' has an empty pool")
        low, high = self.count
        if not 0 <= low <= high:
            raise ValueError(f"role '{self.name}': count must be 0 <= fewest <= most")
        return self


class ArchetypeDTO(BaseModel):
    """One meal shape: every dish fits a role, every role's count is met."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, description="Shown in plan explanations")
    roles: list[RoleDTO] = Field(
        ..., min_length=1, description="The parts of the meal; a dish fits one"
    )


class MealTargetDTO(BaseModel):
    """What one meal of a mealtime should bring, for the catch-all."""

    model_config = ConfigDict(extra="forbid")

    kcal: float = Field(..., gt=0, description="Calories per meal")
    protein_g: float = Field(..., gt=0, description="Protein per meal, grams")
    carbs_g: float = Field(..., gt=0, description="Carbohydrates per meal, grams")


class MealtimeDTO(BaseModel):
    """One mealtime: its archetypes and the catch-all's macro target."""

    model_config = ConfigDict(extra="forbid")

    target: MealTargetDTO = Field(
        ..., description="Macro target of a meal no archetype fits"
    )
    archetypes: list[ArchetypeDTO] = Field(
        ..., min_length=1, description="The meal shapes this mealtime chooses from"
    )


class ArchetypesDTO(BaseModel):
    """Every mealtime's archetypes and target, ``data/archetypes.yaml``."""

    model_config = ConfigDict(extra="forbid")

    breakfast: MealtimeDTO = Field(..., description="Breakfast")
    lunch: MealtimeDTO = Field(..., description="Lunch")
    dinner: MealtimeDTO = Field(..., description="Dinner")
    snacks: MealtimeDTO = Field(..., description="Snacks")
