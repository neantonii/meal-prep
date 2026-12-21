"""Run the prototype objective (``meal_prep.planner.prototype``) on the real
library: an empty diary, a two-week horizon, and a few behaviour scenarios.

    uv run python scripts/spike_objective.py [--days 14] [--seconds 60]
"""

from __future__ import annotations

import argparse
import datetime
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path

from meal_prep.enums import Mealtime
from meal_prep.library import load_library
from meal_prep.models.recipe import Recipe
from meal_prep.planner.plan import Pin, Problem, Slot
from meal_prep.planner.prototype import Outcome, Prior, solve
from meal_prep.server.editing import Editor
from meal_prep.server.journal import Journal
from meal_prep.server.store import DiaryStore
from meal_prep.services import prep

_ONE_DAY = datetime.timedelta(days=1)
START = datetime.date(2027, 1, 3)  # a Sunday, a session day


def problem_for(
    library_archetypes: dict[Mealtime, tuple[object, ...]],
    days: int,
    history: dict[datetime.date, dict[Mealtime, list[str]]] | None = None,
    pins: list[Pin] | None = None,
) -> Problem:
    """An empty horizon of ``days`` from START; the start day's breakfast and
    lunch also belong to the first session (no earlier cycle exists)."""
    slots = []
    for offset in range(days):
        day = START + offset * _ONE_DAY
        for mealtime in Mealtime:
            cycle = max(prep.cycle_day(day, mealtime), START)
            slots.append(Slot(day, mealtime, cycle))
    hist_slots, hist_pins = [], []
    for day, by_mt in (history or {}).items():
        for mealtime in Mealtime:
            hist_slots.append(Slot(day, mealtime, day))
            for rid in by_mt.get(mealtime, []):
                hist_pins.append(Pin(day, mealtime, rid))
    return Problem(
        slots=tuple(slots),
        history=tuple(hist_slots),
        pins=tuple(hist_pins + (pins or [])),
        batches=(),
        sessions=tuple(sorted({s.cycle for s in slots})),
        archetypes=dict(library_archetypes),  # type: ignore[arg-type]
    )


# Recipes the scenarios name; --trim keeps them.
_NAMED = frozenset(
    {
        "chicken-pork-stuffed-peppers",
        "air-fried-chicken-breast",
        "convection-pork-chops",
        "flat-white",
        "boiled-basmati-rice",
        "avocado-oil-mashed-potatoes",
        "honeycrisp-apple",
    }
)


def trimmed(recipes: list[Recipe], archetypes: object) -> list[Recipe]:
    """About half the library: every other recipe of each category pool (by
    id). Recipes a role names by id (breakfast, snacks) and the ones the
    scenarios name stay, so every meal shape stays possible."""
    named = set(_NAMED) | {
        rid
        for found in archetypes.values()  # type: ignore[attr-defined]
        for archetype in found
        for role in archetype.roles
        for rid in role.recipe_ids
    }
    by_category: dict[object, list[Recipe]] = defaultdict(list)
    for recipe in sorted(recipes, key=lambda r: r.id):
        if recipe.id not in named:
            by_category[recipe.category].append(recipe)
    kept = [r for group in by_category.values() for r in group[::2]]
    return kept + [r for r in recipes if r.id in named]


def report(
    title: str, out: Outcome, prior: Prior, recipes: Mapping[str, Recipe]
) -> None:
    print(f"\n=== {title} ===")
    print(
        f"{out.status} in {out.seconds:.1f}s, objective {out.objective:.1f} "
        f"(bound {out.bound:.1f}); {out.size}; catch-all {out.catch_all_cost:.0f}"
    )
    print("costs (minutes):", out.costs)
    days = sorted({d for d, _ in out.meals})
    for day in days:
        row = []
        for mealtime in Mealtime:
            dishes = out.meals.get((day, mealtime), [])
            shape = out.archetypes.get((day, mealtime), "?")
            row.append(f"{mealtime.value[:2]}[{shape[:6]}] " + "+".join(dishes))
        m = out.day_macros[day]
        t = prior.target
        dev = " ".join(
            f"{k[:3]}{100 * (m[k] - t[k]) / t[k]:+.0f}%"
            for k in ("kcal", "protein", "carbs", "fiber")
        )
        print(f"{day:%a %d}  {dev}")
        for cell in row:
            print("      ", cell)
    print("cooks (portions made -> eaten on):")
    eaten: dict[tuple[str, datetime.date], list[datetime.date]] = defaultdict(list)
    for (day, _mt), dishes in out.sessions_of.items():
        for rid, session in dishes:
            eaten[(rid, session)].append(day)
    wasted = 0
    for session, rid, n in out.cooks:
        made = n * int(recipes[rid].servings)
        days = sorted(eaten[(rid, session)])
        wasted += made - len(days)
        print(
            f"   {session:%a %d} {rid} x{n} ({made}) -> "
            + " ".join(f"{d:%d}" for d in days)
        )
    print(f"left over: {wasted} portions")


def write_diary(directory: Path, library: object, out: Outcome) -> None:
    """Write ``out`` into a fresh diary at ``directory`` the way the app's
    Plan button does, so the week pages show it (today = the day before)."""
    directory.mkdir(parents=True, exist_ok=False)
    editor = Editor(
        library,  # type: ignore[arg-type]
        DiaryStore(directory),
        lambda: START - _ONE_DAY,
        Journal(directory),
    )
    cooks = [prep.PlannedCook(s, rid, n) for s, rid, n in out.cooks]
    meals = [
        prep.PlannedMeal(day, mealtime, rid, session)
        for (day, mealtime), dishes in out.sessions_of.items()
        for rid, session in dishes
    ]

    def op(diary: prep.Diary) -> prep.Change:
        return prep.apply_plan(
            diary, editor.policy(False), editor.library.recipes, cooks, meals
        )

    editor.edit(prep.week_id(START), op, action="plan.run", params={}, admin=False)
    print(f"diary written to {directory}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--seconds", type=float, default=60, help="0: no limit")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--only", default="")
    parser.add_argument("--diary", type=Path, default=None)
    parser.add_argument(
        "--trim", action="store_true", help="every other recipe per category"
    )
    parser.add_argument("--progress", action="store_true")
    args = parser.parse_args()
    library = load_library(Path("data"), Path("recipes"))
    recipes = list(library.recipes.values())
    if args.trim:
        recipes = trimmed(recipes, library.archetypes)
        print(f"trimmed to {len(recipes)} of {len(library.recipes)} recipes")
    prior = Prior()
    # Neglect start: as if every recipe was last had 0-21 days ago.
    start = {r.id: (sum(map(ord, r.id)) % 22) for r in recipes}

    def go(title: str, problem: Problem, **kw: object) -> Outcome:
        out = solve(
            recipes,
            problem,
            time_limit_s=args.seconds or None,
            workers=args.workers,
            progress=args.progress,
            **kw,  # type: ignore[arg-type]
        )
        report(title, out, kw.get("prior", prior), library.recipes)  # type: ignore[arg-type]
        return out

    base_problem = problem_for(library.archetypes, args.days)
    if args.only in ("", "base"):
        out = go("base: empty horizon", base_problem, neglect_start=start)
        if args.diary is not None:
            write_diary(args.diary, library, out)
    if args.only in ("", "starve"):
        # Stuffed peppers last had 40 days ago; everything else recently.
        recent = dict.fromkeys(start, 3) | {"chicken-pork-stuffed-peppers": 40}
        out = go(
            "starvation: peppers neglected 40 days", base_problem, neglect_start=recent
        )
        print(
            "peppers planned:",
            sum(d.count("chicken-pork-stuffed-peppers") for d in out.meals.values()),
        )
    if args.only in ("", "party"):
        party = problem_for(
            library.archetypes,
            args.days,
            pins=[
                Pin(START + _ONE_DAY, Mealtime.DINNER, "air-fried-chicken-breast"),
                Pin(START + _ONE_DAY, Mealtime.DINNER, "convection-pork-chops"),
            ],
        )
        go("party pin: two proteins at Monday dinner", party, neglect_start=start)
    if args.only in ("", "protein"):
        low = ["honeycrisp-apple"]
        history = {
            START - k * _ONE_DAY: {
                Mealtime.BREAKFAST: ["flat-white"],
                Mealtime.LUNCH: ["boiled-basmati-rice"],
                Mealtime.DINNER: ["avocado-oil-mashed-potatoes"],
                Mealtime.SNACKS: low,
            }
            for k in (1, 2, 3)
        }
        go(
            "compensation: three protein-poor history days",
            problem_for(library.archetypes, args.days, history=history),
            neglect_start=start,
        )


if __name__ == "__main__":
    main()
