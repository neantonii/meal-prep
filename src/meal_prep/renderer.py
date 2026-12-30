"""Recipe card renderer.

Turns an enriched ``meal_prep.models.recipe.Recipe`` into a standalone HTML
recipe card. This is the presentation layer: it owns formatting and rounding
(the enriched model keeps raw floats), and it re-scans the Cooklang instruction
text to turn ``@ingredient`` / ``#cookware`` / ``~timer`` tokens into styled
badges — reusing the exact compiled patterns from ``meal_prep.engines.cooklang``.

A ``Recipe`` is fully self-contained (it carries ``cookware_by_token``), so
``render_recipe_card`` takes only the recipe. ``render_all_recipe_cards`` writes
one card per given recipe into ``<output_dir>/<category>/<slug>.html``.
"""

from __future__ import annotations

import contextlib
import html
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import assert_never

from meal_prep.engines.cooklang import (
    COOKWARE_PATTERN,
    INGREDIENT_PATTERN,
    TIMER_PATTERN,
)
from meal_prep.enums import Aisle, RecipeCategory, StorageType
from meal_prep.models.ingredient import MacrosInfo
from meal_prep.models.recipe import Recipe, RecipeIngredient


def storage_display_name(storage: StorageType) -> str:
    """Human-facing storage label for ingredient hover text."""
    match storage:
        case StorageType.AMBIENT:
            return "Pantry (Ambient)"
        case StorageType.REFRIGERATED:
            return "Refrigerated (Chilled)"
        case StorageType.FROZEN:
            return "Frozen"
        case _ as unreachable:
            assert_never(unreachable)


def category_display_name(category: RecipeCategory) -> str:
    """Human-facing category label: the card badge and the UI's group titles.

    Short enough for a sidebar heading; ``category_description`` carries the
    detail.
    """
    match category:
        case RecipeCategory.MODULAR_PROTEIN:
            return "Protein"
        case RecipeCategory.MODULAR_CARB:
            return "Carbs"
        case RecipeCategory.MODULAR_COOKED_VEG:
            return "Cooked Veg"
        case RecipeCategory.FRESH_SALAD_VEG:
            return "Salads"
        case RecipeCategory.ONE_DISH:
            return "One-Dish Meals"
        case RecipeCategory.BREAKFAST:
            return "Breakfast"
        case RecipeCategory.SNACKS:
            return "Snacks"
        case RecipeCategory.COMFORT_FOOD:
            return "Comfort Food"
        case _ as unreachable:
            assert_never(unreachable)


def category_description(category: RecipeCategory) -> str:
    """Hover text for the recipe card category badge."""
    match category:
        case RecipeCategory.MODULAR_PROTEIN:
            return "High-protein core batch prep (chicken, beef, fish, turkey)"
        case RecipeCategory.MODULAR_CARB:
            return "Starchy sides (rice, buckwheat, potatoes, pasta)"
        case RecipeCategory.MODULAR_COOKED_VEG:
            return "Cooked vegetable sides (green beans, cauliflower, corn & peas)"
        case RecipeCategory.FRESH_SALAD_VEG:
            return "Raw crunchy salads and fresh veg (vitaminka, cucumber-tomato)"
        case RecipeCategory.ONE_DISH:
            return (
                "Whole meal cooked as one batch, extras included "
                "(soups, stews, stuffed vegetables, casseroles)"
            )
        case RecipeCategory.BREAKFAST:
            return "Quick-cook morning meals (oatmeal, eggs & toast)"
        case RecipeCategory.SNACKS:
            return "Quick no-cook bites (cottage cheese, yogurt cups)"
        case RecipeCategory.COMFORT_FOOD:
            return "Family favourites and treats (layered salads with mayo)"
        case _ as unreachable:
            assert_never(unreachable)


_CSS = """
        :root {
            --bg: #0f172a;
            --surface: #1e293b;
            --surface-card: #273549;
            --border: #334155;
            --text: #f8fafc;
            --text-muted: #94a3b8;
            --primary: #38bdf8;
            --primary-bg: rgba(56, 189, 248, 0.12);
            --ing-color: #f59e0b;
            --ing-bg: rgba(245, 158, 11, 0.15);
            --cw-color: #06b6d4;
            --cw-bg: rgba(6, 182, 212, 0.15);
            --timer-color: #ec4899;
            --timer-bg: rgba(236, 72, 153, 0.15);
            --success: #10b981;
            --font: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
        }

        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }

        body {
            background-color: var(--bg);
            color: var(--text);
            font-family: var(--font);
            line-height: 1.6;
            padding: 24px 16px;
        }

        .container {
            max-width: 960px;
            margin: 0 auto;
        }

        /* Header Card */
        .recipe-header {
            background: linear-gradient(135deg, #1e293b 0%, #1e1b4b 100%);
            border: 1px solid var(--border);
            border-radius: 16px;
            padding: 28px;
            margin-bottom: 24px;
            box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.3);
        }

        .recipe-category {
            display: inline-block;
            font-size: 0.75rem;
            text-transform: uppercase;
            letter-spacing: 0.08em;
            font-weight: 700;
            color: var(--primary);
            background: var(--primary-bg);
            padding: 4px 10px;
            border-radius: 20px;
            margin-bottom: 12px;
            border: 1px solid rgba(56, 189, 248, 0.3);
        }

        .recipe-title {
            font-size: 2rem;
            font-weight: 800;
            margin-bottom: 16px;
            color: #ffffff;
            letter-spacing: -0.02em;
        }

        /* Quick Stats Grid */
        .stats-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
            gap: 12px;
            margin-top: 16px;
        }

        .stat-box {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 10px;
            padding: 12px 14px;
            text-align: center;
        }

        .stat-label {
            font-size: 0.72rem;
            color: var(--text-muted);
            text-transform: uppercase;
            letter-spacing: 0.05em;
            margin-bottom: 4px;
        }

        .stat-val {
            font-size: 1.15rem;
            font-weight: 700;
            color: #ffffff;
        }

        .stat-val.primary { color: var(--primary); }
        .stat-val.success { color: var(--success); }

        /* Macros Bar */
        .macro-banner {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 18px 24px;
            margin-bottom: 24px;
        }

        .macro-banner-title {
            font-size: 0.8rem;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.06em;
            color: var(--text-muted);
            margin-bottom: 12px;
            display: flex;
            justify-content: space-between;
        }

        .macro-row {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(100px, 1fr));
            gap: 12px;
            text-align: center;
        }

        .macro-item {
            background: var(--surface-card);
            border-radius: 8px;
            padding: 10px 8px;
        }

        .macro-num {
            font-size: 1.3rem;
            font-weight: 800;
            color: #ffffff;
        }

        .macro-unit {
            font-size: 0.75rem;
            color: var(--text-muted);
        }

        .macro-tag {
            font-size: 0.75rem;
            font-weight: 600;
            margin-top: 2px;
            color: var(--primary);
        }

        /* Two-Column Layout */
        .content-grid {
            display: grid;
            grid-template-columns: 360px 1fr;
            gap: 24px;
        }

        @media (max-width: 840px) {
            .content-grid {
                grid-template-columns: 1fr;
            }
        }

        /* Panels */
        .panel {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 14px;
            padding: 20px;
            margin-bottom: 20px;
        }

        .panel-title {
            font-size: 1.1rem;
            font-weight: 700;
            margin-bottom: 16px;
            padding-bottom: 10px;
            border-bottom: 1px solid var(--border);
            display: flex;
            align-items: center;
            justify-content: space-between;
        }

        /* Checklist */
        .ingredient-list {
            list-style: none;
        }

        .aisle-group {
            margin-bottom: 16px;
        }

        .aisle-group:last-child {
            margin-bottom: 0;
        }

        .aisle-title {
            font-size: 0.78rem;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.06em;
            color: var(--text-muted);
            padding: 6px 8px;
            border-bottom: 1px solid rgba(51, 65, 85, 0.6);
            margin-bottom: 6px;
        }

        .ingredient-item {
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 10px 6px;
            border-bottom: 1px solid rgba(51, 65, 85, 0.6);
            transition: opacity 0.2s;
        }

        .ingredient-item:last-child {
            border-bottom: none;
        }

        .ingredient-checkbox-label {
            display: flex;
            align-items: center;
            cursor: pointer;
            user-select: none;
            flex: 1;
        }

        .ingredient-checkbox {
            margin-right: 12px;
            accent-color: var(--primary);
            width: 17px;
            height: 17px;
            cursor: pointer;
        }

        .ingredient-text {
            font-size: 0.95rem;
        }

        .ing-qty {
            font-weight: 700;
            color: var(--ing-color);
            margin-right: 6px;
        }

        a.ing-name {
            color: var(--text);
            text-decoration: underline dotted var(--text-muted);
            text-underline-offset: 3px;
        }

        a.ing-name:hover {
            color: var(--primary);
            text-decoration-color: var(--primary);
        }

        .ing-meta {
            font-size: 0.75rem;
            color: var(--text-muted);
            margin-left: 10px;
            white-space: nowrap;
        }

        /* Steps */
        .step-card {
            display: flex;
            gap: 16px;
            margin-bottom: 20px;
            padding: 16px;
            background: var(--surface-card);
            border: 1px solid rgba(51, 65, 85, 0.6);
            border-radius: 12px;
        }

        .step-num {
            font-size: 1.25rem;
            font-weight: 800;
            color: var(--primary);
            background: var(--primary-bg);
            width: 38px;
            height: 38px;
            border-radius: 50%;
            display: flex;
            align-items: center;
            justify-content: center;
            flex-shrink: 0;
            border: 1px solid rgba(56, 189, 248, 0.3);
        }

        .step-content {
            font-size: 0.98rem;
            line-height: 1.7;
            padding-top: 4px;
        }

        /* Cooklang Badges */
        .badge {
            display: inline-block;
            font-size: 0.85em;
            font-weight: 600;
            padding: 2px 7px;
            border-radius: 6px;
            margin: 0 2px;
            white-space: nowrap;
        }

        .badge-ingredient {
            color: var(--ing-color);
            background: var(--ing-bg);
            border: 1px solid rgba(245, 158, 11, 0.3);
        }

        .badge-cookware {
            color: var(--cw-color);
            background: var(--cw-bg);
            border: 1px solid rgba(6, 182, 212, 0.3);
        }

        .badge-timer {
            color: var(--timer-color);
            background: var(--timer-bg);
            border: 1px solid rgba(236, 72, 153, 0.3);
        }

        .storage-notes {
            font-size: 0.85rem;
            color: var(--text-muted);
            line-height: 1.5;
        }
"""


_KITCHEN_DENOMINATORS = (2, 3, 4, 8)
_METRIC_UNITS = frozenset({"g", "kg", "ml", "l"})


def _format_kitchen_number(quantity: float) -> str:
    """Show halves, thirds, quarters and eighths as fractions (``1 1/2``, ``2/3``).

    Authored fractions load as floats (``2/3`` -> 0.666...); printing them with
    ``:g`` gives ``0.666667``. Anything else falls back to ``:g``.
    """
    whole = int(quantity)
    rest = quantity - whole
    if rest < 1e-9:
        return f"{quantity:g}"
    for denominator in _KITCHEN_DENOMINATORS:
        numerator = round(rest * denominator)
        if 0 < numerator < denominator and abs(rest - numerator / denominator) < 1e-6:
            fraction = f"{numerator}/{denominator}"
            return f"{whole} {fraction}" if whole else fraction
    return f"{quantity:g}"


def _format_display_amount(quantity: float, unit: str) -> str:
    """Format a quantity + unit for display, dropping the reserved ``count`` noun.

    A count is just a number; appending the word "count" would be noise. Every
    other unit is shown verbatim (e.g. ``1 tbsp``). Kitchen measures read as
    fractions (``2/3 package``, ``1/8 tsp``); metric weights and volumes stay
    decimal (``0.5 g``).
    """
    number = (
        f"{quantity:g}" if unit in _METRIC_UNITS else _format_kitchen_number(quantity)
    )
    if unit == "count":
        return number
    return f"{number} {html.escape(unit)}"


def _format_step_text(
    text: str,
    ingredient_step_names: dict[str, str],
    ingredient_names: dict[str, str],
    ingredient_repeated: dict[str, bool],
    cookware_by_token: dict[str, str],
) -> str:
    """Render Cooklang instruction text into HTML with styled badges.

    The visible badge text uses the ingredient's ``step_name`` (prose-friendly
    short noun), while the ``title`` tooltip keeps the full canonical ``name``.
    Cookware badges resolve through the recipe's pre-resolved ``cookware_by_token``
    map (canonical id or alias -> display name), never against the raw registry.

    Amounts are omitted from step badges by default — the shopping checklist is
    the single source of truth for quantities. The exception is an ingredient
    declared with an amount more than once (``repeated``): there the inline
    amount is needed to disambiguate the steps.
    """
    # Escape the authored prose up front so surrounding text (and any embedded
    # ``&``/``<``/``>``) is never emitted raw; the badge HTML injected below is
    # generated and separately escaped. Cooklang tokens use only ``@ # ~ { } %``
    # and word characters, so escaping does not disturb the patterns. Quotes
    # stay literal (``quote=False``): prose is element text, never an
    # attribute, and ``'`` -> ``&#x27;`` would match the ``#cookware`` pattern.
    text = html.escape(text, quote=False)

    def replace_ingredient(match: re.Match[str]) -> str:
        if match.group(1):
            raw_id = match.group(1).strip().lower()
            qty = (match.group(2) or "").strip()
            unit = (match.group(3) or "").strip()
            step_name = ingredient_step_names.get(raw_id, raw_id)
            full_name = ingredient_names.get(raw_id, raw_id)
            if ingredient_repeated.get(raw_id, False):
                amount = f"{qty} {unit}".strip()
                label = f"{amount} {step_name}".strip()
            else:
                label = step_name
            return (
                f'<span class="badge badge-ingredient" title="Ingredient: {html.escape(full_name)}">'
                f"{html.escape(label)}</span>"
            )
        raw_id = match.group(4).strip().lower()
        step_name = ingredient_step_names.get(raw_id, raw_id)
        full_name = ingredient_names.get(raw_id, raw_id)
        return (
            f'<span class="badge badge-ingredient" title="Ingredient: {html.escape(full_name)}">'
            f"{html.escape(step_name)}</span>"
        )

    formatted = INGREDIENT_PATTERN.sub(replace_ingredient, text)

    def replace_cookware(match: re.Match[str]) -> str:
        raw_id = (match.group(1) or match.group(2)).strip().lower()
        name = cookware_by_token.get(raw_id)
        if name is None:
            # Enrichment guarantees every body token resolves; this is a
            # defensive fallback for a token the recipe did not carry.
            name = raw_id.replace("-", " ").title()
        return f'<span class="badge badge-cookware" title="Equipment: {html.escape(name)}">{html.escape(name)}</span>'

    formatted = COOKWARE_PATTERN.sub(replace_cookware, formatted)

    def replace_timer(match: re.Match[str]) -> str:
        name = (match.group(1) or "").strip()
        duration = match.group(2).strip()
        unit = match.group(3).strip()
        label = f"{duration} {unit}"
        if name:
            label = f"{label} ({name.replace('-', ' ')})"
        return f'<span class="badge badge-timer" title="Timer: {html.escape(label)}">⏱️ {html.escape(label)}</span>'

    formatted = TIMER_PATTERN.sub(replace_timer, formatted)

    paragraphs = [p.strip() for p in formatted.split("\n\n") if p.strip()]
    steps = []
    for index, paragraph in enumerate(paragraphs, 1):
        steps.append(
            f'<div class="step-card">\n'
            f'            <div class="step-num">{index}</div>\n'
            f'            <div class="step-content">{paragraph}</div>\n'
            f"        </div>"
        )
    return "\n\n".join(steps)


def _macro_item(value: str, unit: str, tag: str) -> str:
    return (
        f'<div class="macro-item">\n'
        f'            <div class="macro-num">{value}</div>\n'
        f'            <div class="macro-unit">{unit}</div>\n'
        f'            <div class="macro-tag">{tag}</div>\n'
        f"        </div>"
    )


def _macro_items(macros: MacrosInfo) -> str:
    items = [
        _macro_item(f"{macros.calories_kcal:.0f}", "kcal", "Calories"),
        _macro_item(f"{macros.protein_g:.1f}", "grams", "Protein"),
        _macro_item(f"{macros.fat_g:.1f}", "grams", "Total Fat"),
    ]
    if macros.saturated_fat_g > 0.05:
        items.append(_macro_item(f"{macros.saturated_fat_g:.1f}", "grams", "Sat Fat"))
    items.append(_macro_item(f"{macros.carbs_g:.1f}", "grams", "Total Carbs"))
    if macros.fiber_g > 0.05:
        items.append(_macro_item(f"{macros.fiber_g:.1f}", "grams", "Fiber"))
    if macros.sugars_g > 0.05:
        items.append(_macro_item(f"{macros.sugars_g:.1f}", "grams", "Sugars"))
    if macros.sodium_mg > 0:
        items.append(_macro_item(f"{macros.sodium_mg:.0f}", "mg", "Sodium"))
    if macros.potassium_mg > 0:
        items.append(_macro_item(f"{macros.potassium_mg:.0f}", "mg", "Potassium"))
    return "\n".join(items)


def _ingredient_row(item: RecipeIngredient, *, cards_root: Path | None = None) -> str:
    """One checklist line, with storage/shelf-life detail on hover."""
    title = (
        f'title="{html.escape(storage_display_name(item.storage))} · '
        f'keeps {item.shelf_life_days} days"'
    )
    if cards_root is None:
        name_html = f'<span class="ing-name">{html.escape(item.name)}</span>'
    else:
        href = (cards_root / item.aisle.value / f"{item.id}.html").as_posix()
        name_html = (
            f'<a class="ing-name" href="{html.escape(href)}">'
            f"{html.escape(item.name)}</a>"
        )
    return (
        f'<li class="ingredient-item" {title}>\n'
        f'            <label class="ingredient-checkbox-label">\n'
        f'                <input type="checkbox" class="ingredient-checkbox">\n'
        f'                <span class="checkmark"></span>\n'
        f'                <span class="ingredient-text">\n'
        f'                    <span class="ing-qty">{_format_display_amount(item.quantity, item.unit)}</span>\n'
        f"                    {name_html}\n"
        f"                </span>\n"
        f"            </label>\n"
        f'            <span class="ing-meta">{item.grams:.1f}g · ${item.cost:.2f} · {item.macros.calories_kcal:.0f} kcal</span>\n'
        f"        </li>"
    )


def render_recipe_card(
    recipe: Recipe, ingredient_cards_dir: str | Path | None = None
) -> str:
    """Render one enriched recipe into a standalone HTML card.

    Ingredient names link to their ingredient cards only when
    ``ingredient_cards_dir`` is given; otherwise they render as plain text.
    """
    cards_root = (
        Path(ingredient_cards_dir) if ingredient_cards_dir is not None else None
    )
    cat_label = category_display_name(recipe.category)
    portion_g = recipe.portion_cooked_g
    serving_macros = recipe.per_serving_macros
    batch_macros = recipe.batch_macros

    ingredient_names = {item.id: item.name for item in recipe.ingredients}
    ingredient_step_names = {item.id: item.step_name for item in recipe.ingredients}
    ingredient_repeated = {item.id: item.repeated for item in recipe.ingredients}

    # Group the checklist by aisle, ordered by supermarket walking order
    # (Aisle definition order), and keep authored (first-appearance) order
    # within each aisle. Display names are just the capitalized slug.
    by_aisle: dict[Aisle, list[RecipeIngredient]] = {}
    for item in recipe.ingredients:
        by_aisle.setdefault(item.aisle, []).append(item)

    walking_order = list(Aisle)
    aisle_blocks = []
    for aisle, items in sorted(
        by_aisle.items(), key=lambda kv: walking_order.index(kv[0])
    ):
        rows = "\n".join(_ingredient_row(item, cards_root=cards_root) for item in items)
        aisle_blocks.append(
            f'<div class="aisle-group">\n'
            f'    <h3 class="aisle-title">{html.escape(aisle.value.capitalize())}</h3>\n'
            f'    <ul class="ingredient-list">\n{rows}\n    </ul>\n'
            f"</div>"
        )
    ingredients_html = "\n\n".join(aisle_blocks)

    equipment_badges = " ".join(
        f'<span class="badge badge-cookware">{html.escape(name)}</span>'
        for name in recipe.equipment
    )

    steps_html = _format_step_text(
        recipe.instructions,
        ingredient_step_names,
        ingredient_names,
        ingredient_repeated,
        dict(recipe.cookware_by_token),
    )

    freezer_badge = (
        "❄️ Freezer Friendly" if recipe.freezer_friendly else "🚫 No Freezing"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{html.escape(recipe.title)} — Meal Prep Recipe</title>
    <style>{_CSS}
    </style>
</head>
<body>
    <div class="container">
        <!-- Header -->
        <header class="recipe-header">
            <span class="recipe-category" title="{html.escape(category_description(recipe.category))}">{html.escape(cat_label)}</span>
            <h1 class="recipe-title">{html.escape(recipe.title)}</h1>

            <div class="stats-grid">
                <div class="stat-box">
                    <div class="stat-label">Servings</div>
                    <div class="stat-val primary">{recipe.servings:g} meals</div>
                </div>
                <div class="stat-box">
                    <div class="stat-label">Portion (Cooked)</div>
                    <div class="stat-val">{portion_g:g} g</div>
                </div>
                <div class="stat-box">
                    <div class="stat-label">Cost / Portion</div>
                    <div class="stat-val success">${recipe.cost_per_portion:.2f}</div>
                </div>
                <div class="stat-box">
                    <div class="stat-label">Safe Fridge</div>
                    <div class="stat-val">{recipe.fridge_days} days</div>
                </div>
            </div>
        </header>

        <!-- Macros Banner -->
        <section class="macro-banner">
            <div class="macro-banner-title">
                <span>⚡ Per-Serving Nutrition ({portion_g:g}g cooked)</span>
                <span>Total Batch: {batch_macros.calories_kcal:.0f} kcal · {batch_macros.protein_g:.0f}g P</span>
            </div>
            <div class="macro-row">
{_macro_items(serving_macros)}
            </div>
        </section>

        <!-- Main Content -->
        <div class="content-grid">
            <!-- Left Column: Ingredients & Equipment -->
            <aside class="sidebar">
                <div class="panel">
                    <h2 class="panel-title">
                        <span>🛒 Ingredients</span>
                        <span style="font-size: 0.8rem; font-weight: 500; color: var(--text-muted);">{len(recipe.ingredients)} items</span>
                    </h2>
                    <ul class="ingredient-list">
                        {ingredients_html}
                    </ul>
                    <div style="margin-top: 14px; padding-top: 10px; border-top: 1px solid var(--border); font-size: 0.82rem; color: var(--text-muted); display: flex; justify-content: space-between;">
                        <span>Total Batch Cost:</span>
                        <strong style="color: var(--success);">${recipe.total_cost:.2f} CAD</strong>
                    </div>
                </div>

                <div class="panel">
                    <h2 class="panel-title">🍳 Equipment</h2>
                    <div style="display: flex; flex-wrap: wrap; gap: 8px;">
                        {equipment_badges}
                    </div>
                </div>

                <div class="panel">
                    <h2 class="panel-title">📦 Storage</h2>
                    <p class="storage-notes">
                        <strong>Fridge:</strong> Safe up to <strong>{recipe.fridge_days} days</strong> in an airtight container.<br>
                        <strong>Freezer:</strong> {freezer_badge}.
                    </p>
                </div>
            </aside>

            <!-- Right Column: Step-by-Step Instructions -->
            <main class="main-content">
                <div class="panel">
                    <h2 class="panel-title">👨‍🍳 Cooking Instructions</h2>
                    {steps_html}
                </div>
            </main>
        </div>
    </div>
</body>
</html>
"""


def render_all_recipe_cards(
    recipes: Iterable[Recipe],
    output_dir: Path | str,
    ingredient_cards_dir: str | Path | None = None,
) -> list[Path]:
    """Render every recipe into ``output_dir/<category>/<slug>.html``.

    All recipes are rendered to memory first; only then are stale ``*.html``
    files removed and fresh cards written. A mid-run failure therefore leaves
    the existing output untouched instead of half-deleted.

    The output directory must already exist — a typo'd path raises
    ``FileNotFoundError`` rather than silently "succeeding" with zero cards
    (``Path.rglob`` on a missing directory yields nothing). Category
    subdirectories are still created as needed.

    When ``ingredient_cards_dir`` is given, ingredient names link to their
    cards (relativized against each card file, like the logbook report does).
    """
    target_root = Path(output_dir)
    if not target_root.is_dir():
        raise FileNotFoundError(f"output directory does not exist: {target_root}")

    # Render everything before touching the filesystem, so a failure partway
    # through cannot destroy previously good output.
    rendered: list[tuple[Path, str]] = []
    for recipe in recipes:
        target = target_root / recipe.category.value / f"{recipe.id}.html"
        cards_rel: Path | None = None
        if ingredient_cards_dir is not None:
            with contextlib.suppress(ValueError):
                cards_rel = Path(
                    os.path.relpath(
                        Path(ingredient_cards_dir), start=target.parent.resolve()
                    )
                )
        rendered.append((target, render_recipe_card(recipe, cards_rel)))

    # Force cleanup: drop every stale card only after all renders succeeded.
    for stale in target_root.rglob("*.html"):
        stale.unlink()

    written: list[Path] = []
    for target, card in rendered:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(card, encoding="utf-8")
        written.append(target)
    return written
