"""Prototype of the redesigned objective (``docs/planner-objective.md``).

A spike, not wired into the app: it reuses the current model (dishes per
slot, batches, archetypes with a bare catch-all tier) and replaces the
hand-weighted terms with the three measures, priced by the initial values
(``Prior``), all in minutes of active cooking:

- effort: active minutes of new batches; a per-session cap as a rule;
- macros: daily and 7-day rolling deviation of kcal, protein, carbs and
  fiber from the daily target, convex piecewise-linear (hinges);
- variety: exposure (pairs of similar recipes 0-3 days apart, in day
  shares) and neglect (days since something like each recipe, charged per
  day).

The catch-all costs an upper bound of everything else plus one.
"""

from __future__ import annotations

import datetime
import math
import time
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import combinations

from ortools.sat.python import cp_model
from ortools.sat.python.cp_model import LinearExpr

from meal_prep.enums import Aisle, Mealtime, RecipeCategory
from meal_prep.models.recipe import Recipe
from meal_prep.planner.plan import TAKEOUT, Problem
from meal_prep.planner.solver import ArchetypeFit, Context, _build, _upper

_ONE_DAY = datetime.timedelta(days=1)
MACROS = ("kcal", "protein", "carbs", "fiber")
# Grams scaled by 10 so protein, carbs and fiber stay integers.
_SCALE = {"kcal": 1, "protein": 10, "carbs": 10, "fiber": 10}

# (threshold %, slope increase in minutes per %): a convex hinge sum.
type Hinges = tuple[tuple[float, float], ...]
type _On = Callable[[str, datetime.date], cp_model.IntVar | int]

NEUTRAL_IDS = frozenset(
    {
        "olive-oil",
        "avocado-oil",
        "sesame-oil",
        "chicken-broth",
        "apple-cider-vinegar",
        "rice-vinegar",
        "soy-sauce",
        "soy-sauce-less-sodium",
    }
)


@dataclass(frozen=True)
class Prior:
    """The initial values, before any corpus (``docs/planner-objective.md``,
    "Initial values")."""

    # Active minutes per batch until recipes carry ``active_min``: your
    # effort points (protein / veg / salad 2, one dish 3, carb 1, breakfast
    # 2, snack 1) at 10 minutes a point. Single-portion recipes are made
    # fresh: 5 minutes, outside the session cap.
    active_min: Mapping[RecipeCategory, int] = field(
        default_factory=lambda: {
            RecipeCategory.MODULAR_PROTEIN: 20,
            RecipeCategory.MODULAR_COOKED_VEG: 20,
            RecipeCategory.FRESH_SALAD_VEG: 20,
            RecipeCategory.ONE_DISH: 30,
            RecipeCategory.MODULAR_CARB: 10,
            RecipeCategory.BREAKFAST: 20,
            RecipeCategory.SNACKS: 10,
        }
    )
    made_fresh_min: int = 5
    session_cap: int = 150
    target: Mapping[str, float] = field(
        default_factory=lambda: {
            "kcal": 2168,
            "protein": 158,
            "carbs": 228,
            "fiber": 30,
        }
    )
    # (macro, side) -> hinges; side "short" or "over".
    daily: Mapping[tuple[str, str], Hinges] = field(
        default_factory=lambda: {
            ("protein", "short"): ((5, 2), (20, 3)),
            ("protein", "over"): ((20, 0.5),),
            ("kcal", "over"): ((5, 1.5), (15, 1.5)),
            ("kcal", "short"): ((10, 1),),
            ("carbs", "short"): ((15, 0.5),),
            ("carbs", "over"): ((20, 0.3),),
            ("fiber", "short"): ((20, 0.5),),
        }
    )
    rolling_scale: float = 3.0
    rolling_window: int = 7
    exposure: tuple[float, float, float, float] = (15, 20, 10, 4)  # c0..c3
    neglect: Hinges = ((14, 0.2), (30, 0.3))  # (days, slope increase)
    tau: float = 0.2
    sigma: float = 0.6
    n_max: int = 60
    nominal_day_g: float = 2000.0
    effort_price: float = 1.0


@dataclass(frozen=True)
class Outcome:
    """What the prototype found."""

    status: str
    seconds: float
    objective: float
    bound: float
    # (date, mealtime) -> recipe ids added
    meals: dict[tuple[datetime.date, Mealtime], list[str]]
    # the same, with the session each portion comes from
    sessions_of: dict[tuple[datetime.date, Mealtime], list[tuple[str, datetime.date]]]
    cooks: list[tuple[datetime.date, str, int]]  # session, recipe, batches
    archetypes: dict[tuple[datetime.date, Mealtime], str]
    costs: dict[str, float]  # per measure, in minutes
    day_macros: dict[datetime.date, dict[str, float]]
    size: dict[str, int]
    catch_all_cost: float


def similarity(recipes: Mapping[str, Recipe]) -> dict[tuple[str, str], float]:
    """S(i, j): the share of ingredients (by mass, neutral ones left out) two
    recipes have in common; S(i, i) = 1."""
    vectors: dict[str, dict[str, float]] = {}
    for rid, recipe in recipes.items():
        grams: dict[str, float] = defaultdict(float)
        for ing in recipe.ingredients:
            if ing.aisle == Aisle.SPICES or ing.id in NEUTRAL_IDS:
                continue
            grams[ing.id] += ing.grams
        total = sum(grams.values())
        if total > 0:
            vectors[rid] = {k: g / total for k, g in grams.items()}
    sims: dict[tuple[str, str], float] = {}
    for a, b in combinations(sorted(vectors), 2):
        va, vb = vectors[a], vectors[b]
        s = sum(min(va[k], vb[k]) for k in va.keys() & vb.keys())
        if s > 0:
            sims[(a, b)] = sims[(b, a)] = s
    for rid in vectors:
        sims[(rid, rid)] = 1.0
    return sims


def day_share(recipe: Recipe, prior: Prior) -> float:
    """A portion's non-neutral mass as a share of a nominal day."""
    grams = sum(
        ing.grams
        for ing in recipe.ingredients
        if ing.aisle != Aisle.SPICES and ing.id not in NEUTRAL_IDS
    )
    return grams / recipe.servings / prior.nominal_day_g


def _nutrients(recipe: Recipe) -> dict[str, int]:
    m = recipe.per_serving_macros
    raw = {
        "kcal": m.calories_kcal,
        "protein": m.protein_g,
        "carbs": m.carbs_g,
        "fiber": m.fiber_g,
    }
    return {k: round(v * _SCALE[k]) for k, v in raw.items()}


class _Costs:
    """Weighted parts per measure, with their upper bounds (for the tier)."""

    def __init__(self) -> None:
        self.parts: dict[str, list[tuple[float, cp_model.IntVar]]] = defaultdict(list)

    def add(self, measure: str, weight: float, var: cp_model.IntVar) -> None:
        if weight > 0:
            self.parts[measure].append((weight, var))

    def ceiling(self) -> float:
        return sum(w * _upper(v) for found in self.parts.values() for w, v in found)


def _hinge(
    model: cp_model.CpModel,
    expr: LinearExpr,
    threshold: int,
    high: int,
    name: str,
) -> cp_model.IntVar:
    """h >= expr - threshold, h >= 0 (exact under a positive cost)."""
    h = model.new_int_var(0, max(high, 0), name)
    model.add(h >= expr - threshold)
    return h


class _Progress(cp_model.CpSolverSolutionCallback):
    """Prints each better plan: wall time, objective, bound."""

    def on_solution_callback(self) -> None:
        print(
            f"  {self.wall_time:8.1f}s  objective {self.objective_value:10.1f}"
            f"  bound {self.best_objective_bound:10.1f}",
            flush=True,
        )


def solve(
    recipes: Sequence[Recipe],
    problem: Problem,
    *,
    prior: Prior | None = None,
    neglect_start: Mapping[str, int] | None = None,
    time_limit_s: float | None = 60.0,
    workers: int = 8,
    progress: bool = False,
) -> Outcome:
    """Plan ``problem`` with the prototype objective."""
    prior = prior or Prior()
    by_id = {r.id: r for r in recipes if r.servings.is_integer()}
    ctx, _ = _build(by_id, problem, scoring=False, carry_over=True)
    model = ctx.model
    costs = _Costs()
    planned_days = sorted({s.date for s in problem.slots})
    all_days = sorted({d for d, _ in ctx.x})

    # Which recipes each day has: y[(rid, day)] in {0, 1} (no recipe twice a
    # day, the rule), constants where the day is fully pinned.
    uses: dict[tuple[str, datetime.date], list[cp_model.IntVar]] = defaultdict(list)
    for (day, _mt), keys in ctx.x.items():
        for (rid, _session), var in keys.items():
            if rid != TAKEOUT:
                uses[(rid, day)].append(var)
    y: dict[tuple[str, datetime.date], cp_model.IntVar | int] = {}
    for (rid, day), vars_ in uses.items():
        if all(_upper(v) == v.proto.domain[0] for v in vars_):
            y[(rid, day)] = min(1, sum(_upper(v) for v in vars_))
            continue
        var = model.new_bool_var(f"y_{rid}_{day}")
        model.add(LinearExpr.sum(vars_) == var)
        y[(rid, day)] = var

    def on(rid: str, day: datetime.date) -> cp_model.IntVar | int:
        return y.get((rid, day), 0)

    # A planned meal is never empty (the catch-all must not skip a meal).
    for key in ctx.planned:
        model.add(LinearExpr.sum(list(ctx.x[key].values())) >= 1)

    _effort(ctx, by_id, prior, costs)
    _macros(ctx, by_id, prior, costs, all_days, planned_days)
    sims = similarity(by_id)
    shares = {rid: day_share(r, prior) for rid, r in by_id.items()}
    scope = sorted(
        rid
        for rid, recipe in by_id.items()
        if any(
            role.accepts(rid, recipe.category)
            for archetypes in problem.archetypes.values()
            for a in archetypes
            for role in a.roles
        )
    )
    n_pairs = _exposure(model, prior, costs, sims, shares, scope, on, planned_days)
    _neglect(model, prior, costs, sims, scope, on, planned_days, neglect_start or {})

    ceiling = costs.ceiling()
    catch_all_cost = float(math.floor(ceiling)) + 1.0
    fit = ArchetypeFit(catch_all_cost=catch_all_cost)
    tier = fit.build(ctx)
    objective = [p.weight * p.value for p in tier]
    for found in costs.parts.values():
        objective.extend(w * v for w, v in found)
    model.minimize(LinearExpr.sum(objective))

    solver = cp_model.CpSolver()
    solver.parameters.random_seed = 1
    solver.parameters.num_workers = workers
    if time_limit_s is not None:
        solver.parameters.max_time_in_seconds = time_limit_s
    started = time.monotonic()
    status = solver.solve(model, _Progress() if progress else None)
    seconds = time.monotonic() - started
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError(f"no plan: {solver.status_name(status)}")

    meals: dict[tuple[datetime.date, Mealtime], list[str]] = defaultdict(list)
    sessions_of: dict[
        tuple[datetime.date, Mealtime], list[tuple[str, datetime.date]]
    ] = defaultdict(list)
    for key in sorted(ctx.planned):
        for (rid, session), var in ctx.x[key].items():
            added = solver.value(var) - ctx.pinned[key][(rid, session)]
            for _ in range(solver.value(var)):
                meals[key].append(rid)
            if session is not None:
                sessions_of[key].extend([(rid, session)] * max(added, 0))
    cooks = [
        (session, rid, solver.value(var) - ctx.existing[(session, rid)])
        for (session, rid), var in sorted(ctx.batches.items())
        if solver.value(var) > ctx.existing[(session, rid)]
    ]
    chosen = {
        key: name
        for key, options in ctx.archetype.items()
        for name, var in options.items()
        if solver.boolean_value(var)
    }
    measured = {
        name: round(sum(w * solver.value(v) for w, v in found), 2)
        for name, found in costs.parts.items()
    }
    measured["catch-all"] = round(
        sum(p.weight * solver.float_value(p.value) for p in tier), 2
    )
    day_macros = {
        day: {
            m: sum(
                solver.value(var) * _nutrients(by_id[rid])[m] / _SCALE[m]
                for (d, _mt), keys in ctx.x.items()
                if d == day
                for (rid, _s), var in keys.items()
                if rid in by_id
            )
            for m in MACROS
        }
        for day in planned_days
    }
    proto = model.proto
    return Outcome(
        status=solver.status_name(status),
        seconds=seconds,
        objective=solver.objective_value,
        bound=solver.best_objective_bound,
        meals=dict(meals),
        sessions_of=dict(sessions_of),
        cooks=cooks,
        archetypes=chosen,
        costs=measured,
        day_macros=day_macros,
        size={
            "variables": len(proto.variables),
            "constraints": len(proto.constraints),
            "similar pairs": n_pairs,
        },
        catch_all_cost=catch_all_cost,
    )


def _effort(
    ctx: Context, recipes: Mapping[str, Recipe], prior: Prior, costs: _Costs
) -> None:
    """Active minutes of new batches; the session cap (batch cooking only)
    as a rule."""
    per_session: dict[datetime.date, list[LinearExpr]] = defaultdict(list)
    for (session, rid), var in ctx.batches.items():
        recipe = recipes.get(rid)
        if recipe is None:
            continue
        fresh = recipe.servings == 1
        minutes = prior.made_fresh_min if fresh else prior.active_min[recipe.category]
        new = ctx.model.new_int_var(0, _upper(var), f"new_{session}_{rid}")
        ctx.model.add(new == var - ctx.existing[(session, rid)])
        costs.add("effort", prior.effort_price * minutes, new)
        if not fresh:
            per_session[session].append(minutes * var)
    for minutes_ in per_session.values():
        ctx.model.add(LinearExpr.sum(minutes_) <= prior.session_cap)


def _macros(
    ctx: Context,
    recipes: Mapping[str, Recipe],
    prior: Prior,
    costs: _Costs,
    all_days: list[datetime.date],
    planned_days: list[datetime.date],
) -> None:
    """Daily and rolling deviation from the daily target, as hinge sums."""
    model = ctx.model
    nutrients = {rid: _nutrients(r) for rid, r in recipes.items()}
    totals: dict[datetime.date, dict[str, LinearExpr]] = {}
    highs: dict[datetime.date, dict[str, int]] = {}
    for day in all_days:
        totals[day], highs[day] = {}, {}
        for m in MACROS:
            terms = [
                nutrients[rid][m] * var
                for (d, _mt), keys in ctx.x.items()
                if d == day
                for (rid, _s), var in keys.items()
                if rid in nutrients
            ]
            totals[day][m] = LinearExpr.sum(terms)
            highs[day][m] = sum(
                nutrients[rid][m] * _upper(var)
                for (d, _mt), keys in ctx.x.items()
                if d == day
                for (rid, _s), var in keys.items()
                if rid in nutrients
            )

    def charge(
        label: str,
        total: LinearExpr,
        high: int,
        target: float,
        hinges_by_side: Mapping[str, Hinges],
        scale: float,
        zone: float,
    ) -> None:
        for side, hinges in hinges_by_side.items():
            for k, (pct, slope) in enumerate(hinges):
                pct *= zone
                if side == "over":
                    expr = total
                    threshold = round(target * (1 + pct / 100))
                    top = high - threshold
                else:
                    expr = -total
                    threshold = -round(target * (1 - pct / 100))
                    top = -threshold
                h = _hinge(model, expr, threshold, top, f"{label}_{side}_{k}")
                # slope is minutes per %; one unit of h is 100/target %
                costs.add("macros", scale * slope * 100 / target, h)

    for day in planned_days:
        for m in MACROS:
            target = prior.target[m] * _SCALE[m]
            sides = {
                side: prior.daily[(m, side)]
                for side in ("short", "over")
                if (m, side) in prior.daily
            }
            charge(f"d_{m}_{day}", totals[day][m], highs[day][m], target, sides, 1, 1)
            window = [
                d
                for d in all_days
                if day - (prior.rolling_window - 1) * _ONE_DAY <= d <= day
            ]
            charge(
                f"r_{m}_{day}",
                LinearExpr.sum([totals[d][m] for d in window]),
                sum(highs[d][m] for d in window),
                target * len(window),
                sides,
                prior.rolling_scale,
                0.5,
            )


def _exposure(
    model: cp_model.CpModel,
    prior: Prior,
    costs: _Costs,
    sims: Mapping[tuple[str, str], float],
    shares: Mapping[str, float],
    scope: Sequence[str],
    on: _On,
    planned_days: list[datetime.date],
) -> int:
    """Pairs of similar recipes 0-3 days apart, weighted
    min(share_i, share_j) * S(i, j)."""
    pairs = [
        (i, j, sims[(i, j)])
        for i in scope
        for j in scope
        if sims.get((i, j), 0.0) >= prior.tau
    ]
    for day in planned_days:
        for gap, price in enumerate(prior.exposure):
            earlier = day - gap * _ONE_DAY
            for i, j, s in pairs:
                if gap == 0 and i >= j:
                    continue
                a, b = on(i, day), on(j, earlier)
                if (isinstance(a, int) and a == 0) or (isinstance(b, int) and b == 0):
                    continue
                weight = price * min(shares[i], shares[j]) * s
                p = model.new_bool_var(f"p{gap}_{i}_{j}_{day}")
                model.add(p >= a + b - 1)
                model.add(p <= a)
                model.add(p <= b)
                costs.add("exposure", weight, p)
    return len(pairs)


def _neglect(
    model: cp_model.CpModel,
    prior: Prior,
    costs: _Costs,
    sims: Mapping[tuple[str, str], float],
    scope: Sequence[str],
    on: _On,
    planned_days: list[datetime.date],
    start: Mapping[str, int],
) -> None:
    """Days since something like each recipe (S >= sigma), charged per day;
    a recipe without a known start is at N_max."""
    n_max = prior.n_max
    for i in scope:
        alike = [j for j in scope if sims.get((i, j), 0.0) >= prior.sigma]
        previous: cp_model.IntVar | int = min(start.get(i, n_max), n_max)
        for day in planned_days:
            had = [on(j, day) for j in alike]
            had_vars = [h for h in had if not isinstance(h, int)]
            fixed = any(isinstance(h, int) and h == 1 for h in had)
            n = model.new_int_var(0, n_max, f"n_{i}_{day}")
            if fixed:
                model.add(n == 0)
            else:
                e = model.new_bool_var(f"e_{i}_{day}")
                for h in had_vars:
                    model.add(e >= h)
                model.add(e <= LinearExpr.sum(had_vars))
                grown = model.new_int_var(0, n_max, f"g_{i}_{day}")
                model.add_min_equality(grown, [previous + 1, n_max])
                model.add(n <= grown)
                model.add(n >= grown - n_max * e)
                model.add(n <= n_max * (1 - e))
            for k, (days, slope) in enumerate(prior.neglect):
                at = round(days)
                h = _hinge(model, n, at, n_max - at, f"nh{k}_{i}_{day}")
                # lambda_v = |P| undoes the scope average: per recipe as stated
                costs.add("neglect", slope, h)
            previous = n
