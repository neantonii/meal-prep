"""The planner's solver: one CP-SAT model over shared variables, an
objective made of named terms (``docs/planner.md``).

Variables: ``x[slot][(recipe, session)]``, how many portions of a recipe
from a session's batch are in a slot (history slots and pinned dishes
included); ``b[(session, recipe)]``, batches; and one archetype choice per
slot. Existing items only fix variables (a pin is a lower bound on ``x``; a
history slot is fixed entirely; a cooked batch is fixed, a planned one
keeps at least its batches). The only hard constraints are the diary's
own: a batch's meals never exceed its portions, and a portion is eaten on
or after its session's date (candidates are only created that way). So
pins can never make the model infeasible.

Each slot is one archetype (exact: every dish fits a role, every role's
count is met) or its mealtime's catch-all, which takes any dishes from the
mealtime's pools and pays the quadratic distance to the mealtime's macro
target plus a fixed cost larger than everything else the objective can
hold, so it is only used where no archetype can be met.

Each term reads the shared variables and returns weighted parts; the
objective is their sum, and the plan reports the points per term.

Convex quadratic objective terms (``ConvexQuadratic``) are added through
secant cuts by ``_add_quadratic``; see ``meal_prep.planner.quadratic``.
"""

from __future__ import annotations

import datetime
import math
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Protocol

from ortools.sat.python import cp_model
from ortools.sat.python.cp_model import LinearExpr

from meal_prep.enums import Mealtime, RecipeCategory
from meal_prep.models.recipe import Recipe
from meal_prep.planner.plan import (
    TAKEOUT,
    Archetype,
    Batch,
    Cook,
    Line,
    MealMacros,
    Placement,
    Plan,
    Problem,
    Slot,
)
from meal_prep.planner.quadratic import ConvexQuadratic, square_breakpoints

_ONE_DAY = datetime.timedelta(days=1)
# What a leftover portion of a session cut off by the horizon costs, as a
# share of a full leftover: enough to keep its batches minimal.
CUT_OFF_SHARE = 0.01

type _Key = tuple[str, datetime.date | None]  # (recipe id, session)


@dataclass(frozen=True, eq=False)
class Part:
    """One weighted value a term adds to the objective, labelled for the
    bill: where it applies (a slot, a day or a session) and why."""

    weight: float
    value: LinearExpr | cp_model.IntVar
    reason: str
    date: datetime.date | None = None
    mealtime: Mealtime | None = None
    session: datetime.date | None = None


class NoPlanError(RuntimeError):
    """The solver found no plan (only possible with inconsistent input)."""


@dataclass(eq=False)
class Context:
    """The shared model every term reads. Build-scratch only: it holds live
    solver variables, so it never leaves this module."""

    model: cp_model.CpModel
    problem: Problem
    category: Mapping[str, RecipeCategory | None]
    # recipe id -> (kcal, protein g, carbs g) per portion, rounded
    macros: Mapping[str, tuple[int, int, int]]
    # slot -> what its pins bring, rounded
    pinned_macros: dict[tuple[datetime.date, Mealtime], tuple[int, int, int]]
    # (date, mealtime) -> key -> portions in the slot
    x: dict[tuple[datetime.date, Mealtime], dict[_Key, cp_model.IntVar]]
    pinned: dict[tuple[datetime.date, Mealtime], Counter[_Key]]
    planned: set[tuple[datetime.date, Mealtime]]  # horizon slots (not history)
    batches: dict[tuple[datetime.date, str], cp_model.IntVar]
    servings: dict[tuple[datetime.date, str], int]
    existing: dict[tuple[datetime.date, str], int]  # batches already there
    outside: dict[tuple[datetime.date, str], int]
    titles: Mapping[str, str] = field(default_factory=dict)
    scoring: bool = False  # every dish pinned, no new batches: just the bill
    archetype: dict[tuple[datetime.date, Mealtime], dict[str, cp_model.IntVar]] = field(
        default_factory=dict
    )

    def title(self, recipe_id: str) -> str:
        """A dish's name for the bill."""
        if recipe_id == TAKEOUT:
            return "takeout"
        return self.titles.get(recipe_id, recipe_id)

    def day_uses(self, day: datetime.date, recipe_id: str) -> list[cp_model.IntVar]:
        """Every variable that puts ``recipe_id`` on ``day``."""
        return [
            var
            for (date, _), keys in self.x.items()
            if date == day
            for (rid, _), var in keys.items()
            if rid == recipe_id
        ]


class Term(Protocol):
    """One part of the objective: weighted values over the shared model."""

    @property
    def name(self) -> str: ...

    def build(self, ctx: Context) -> list[Part]: ...


def plan(
    recipes: Sequence[Recipe], problem: Problem, *, time_limit_s: float = 10.0
) -> Plan:
    """Solve ``problem``: what to add to each slot, and what to cook."""
    return _solve(recipes, problem, scoring=False, time_limit_s=time_limit_s)


def score(recipes: Sequence[Recipe], problem: Problem) -> Plan:
    """Score what is already in ``problem``'s slots, the same way the planner
    would: every dish stays as it is, no batch changes, each slot is read as
    an archetype it meets or the catch-all. The result has the bill
    (``points``, ``lines``), the archetypes and any broken hard rule, and
    adds nothing."""
    return _solve(recipes, problem, scoring=True, time_limit_s=10.0)


def _solve(
    recipes: Sequence[Recipe], problem: Problem, *, scoring: bool, time_limit_s: float
) -> Plan:
    by_id = {recipe.id: recipe for recipe in recipes if recipe.servings.is_integer()}
    ctx, problems = _build(by_id, problem, scoring=scoring)
    ctx.titles = {recipe.id: recipe.title for recipe in recipes}
    terms: list[Term] = [
        SameDayRepeat(problem.weights.same_day_repeat),
        NextDayRepeat(problem.weights.next_day_repeat),
        Leftovers(problem.weights.leftover),
    ]
    parts = {term.name: term.build(ctx) for term in terms}
    # A catch-all meal costs more than all the other terms can ever add up
    # to, so no saving on leftovers or repeats can make it win over a meal
    # an archetype can be met with.
    ceiling = sum(
        p.weight * _part_upper(p.value) for found in parts.values() for p in found
    )
    fit = ArchetypeFit(catch_all_cost=float(math.floor(ceiling)) + 1.0)
    parts = {fit.name: fit.build(ctx), **parts}
    ctx.model.minimize(
        LinearExpr.sum([p.weight * p.value for found in parts.values() for p in found])
    )

    solver = cp_model.CpSolver()
    solver.parameters.random_seed = 1
    solver.parameters.num_workers = 1  # same inputs, same plan
    solver.parameters.max_time_in_seconds = time_limit_s
    status = solver.solve(ctx.model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise NoPlanError(f"No plan found (solver: {solver.status_name(status)})")

    placements: list[Placement] = []
    for slot_key in sorted(ctx.planned, key=_slot_order):
        for (recipe_id, session), var in sorted(
            ctx.x[slot_key].items(), key=lambda kv: (kv[0][0], str(kv[0][1]))
        ):
            added = solver.value(var) - ctx.pinned[slot_key][(recipe_id, session)]
            if session is None or added <= 0:
                continue
            date, mealtime = slot_key
            placements.extend(
                Placement(date, mealtime, recipe_id, session) for _ in range(added)
            )
    cooks = [
        Cook(session, recipe_id, solver.value(var) - ctx.existing[(session, recipe_id)])
        for (session, recipe_id), var in sorted(ctx.batches.items())
        if solver.value(var) > ctx.existing[(session, recipe_id)]
    ]
    chosen = tuple(
        (date, mealtime, name)
        for (date, mealtime), options in sorted(
            ctx.archetype.items(), key=lambda kv: _slot_order(kv[0])
        )
        for name, var in options.items()
        if solver.boolean_value(var)
    )
    points = tuple(
        (name, round(sum(p.weight * solver.float_value(p.value) for p in found), 6))
        for name, found in parts.items()
    )
    totals: dict[tuple[object, ...], float] = defaultdict(float)
    for name, found in parts.items():
        for p in found:
            value = p.weight * solver.float_value(p.value)
            if value > 1e-6:
                totals[(name, p.reason, p.date, p.mealtime, p.session)] += value
    lines = tuple(
        Line(term, reason, round(value, 4), date, mealtime, session)  # type: ignore[arg-type]
        for (term, reason, date, mealtime, session), value in totals.items()
    )
    return Plan(
        placements=tuple(placements),
        cooks=tuple(cooks),
        archetypes=chosen,
        points=points,
        lines=lines,
        problems=tuple(problems),
    )


def _upper(var: cp_model.IntVar) -> int:
    """A variable's upper bound. (Its proto's domain is a repeated field
    where ``[-1]`` does not index from the end.)"""
    domain: list[int] = list(var.proto.domain)
    return domain[-1]


def _part_upper(value: LinearExpr | cp_model.IntVar) -> int:
    """The upper bound of a part's value (every event term counts with
    variables)."""
    if not isinstance(value, cp_model.IntVar):
        raise TypeError("an event term's part must be a variable")
    return _upper(value)


def _slot_order(key: tuple[datetime.date, Mealtime]) -> tuple[datetime.date, int]:
    return key[0], list(Mealtime).index(key[1])


def _build(
    recipes: Mapping[str, Recipe],
    problem: Problem,
    *,
    scoring: bool,
    carry_over: bool = False,
) -> tuple[Context, list[str]]:
    """The shared variables: dishes per slot (pins as lower bounds, history
    fixed), batches per session and recipe with their portion limit.

    ``carry_over``: a slot may also take portions from a batch cooked at an
    earlier session of this plan while it is still good (the prototype
    objective in ``prototype.py``); otherwise only its own cycle's session.

    Scoring: every slot is fixed to its pins and every batch to what it
    has; the hard rules are checked and reported instead of enforced, so
    an inconsistent week still gets its bill."""
    problems: list[str] = []
    model = cp_model.CpModel()
    category: dict[str, RecipeCategory | None] = {
        rid: r.category for rid, r in recipes.items()
    }
    macros = {rid: _macros_of(r) for rid, r in recipes.items()}
    pinned: dict[tuple[datetime.date, Mealtime], Counter[_Key]] = defaultdict(Counter)
    brought: dict[tuple[datetime.date, Mealtime], list[float]] = defaultdict(
        lambda: [0.0, 0.0, 0.0]
    )
    for pin in problem.pins:
        key = (pin.date, pin.mealtime)
        pinned[key][(pin.recipe_id, pin.session)] += 1
        category.setdefault(pin.recipe_id, None)
        got: tuple[float, float, float]
        if pin.macros is not None:
            got = (pin.macros.kcal, pin.macros.protein_g, pin.macros.carbs_g)
        else:
            got = macros.get(pin.recipe_id, (0, 0, 0))
        brought[key] = [a + b for a, b in zip(brought[key], got, strict=True)]

    existing = {(b.session, b.recipe_id): b for b in problem.batches}
    sessions = set(problem.sessions)
    x: dict[tuple[datetime.date, Mealtime], dict[_Key, cp_model.IntVar]] = {}

    for slot in problem.history:
        key = (slot.date, slot.mealtime)
        x[key] = {
            k: model.new_int_var(n, n, f"h_{slot.date}_{slot.mealtime}_{k[0]}")
            for k, n in pinned[key].items()
        }

    def candidates(slot: Slot) -> set[_Key]:
        """Recipes any archetype of the mealtime takes, from the slot's
        cycle session (cooked there) or from stock of an earlier session
        that is still good (fridge life, or freezable)."""
        found: set[_Key] = set()
        roles = [
            role
            for archetype in problem.archetypes.get(slot.mealtime, ())
            for role in archetype.roles
        ]
        for rid, recipe in recipes.items():
            if not any(role.accepts(rid, recipe.category) for role in roles):
                continue
            if slot.cycle in sessions:
                found.add((rid, slot.cycle))
            if carry_over:
                for session in sessions:
                    if session < slot.cycle and (
                        recipe.freezer_friendly
                        or (slot.date - session).days <= recipe.fridge_days
                    ):
                        found.add((rid, session))
            for batch in problem.batches:
                if (
                    batch.recipe_id == rid
                    and batch.unassigned > 0
                    and batch.session <= slot.date
                    and _still_good(batch, slot.date)
                ):
                    found.add((rid, batch.session))
        return found

    for slot in problem.slots:
        key = (slot.date, slot.mealtime)
        wanted = set(pinned[key]) if scoring else candidates(slot) | set(pinned[key])
        x[key] = {}
        for k in sorted(wanted, key=lambda k: (k[0], str(k[1]))):
            low = pinned[key][k]
            x[key][k] = model.new_int_var(
                low,
                low if scoring else max(low, 1),
                f"x_{slot.date}_{slot.mealtime}_{k[0]}_{k[1]}",
            )
            if k[1] is not None and k[1] > slot.date:
                problems.append(
                    f"{slot.date} {slot.mealtime.value}: {k[0]} is eaten before "
                    f"its session on {k[1]}"
                )

    uses: dict[tuple[datetime.date, str], list[cp_model.IntVar]] = defaultdict(list)
    for keys in x.values():
        for (rid, session), var in keys.items():
            if session is not None and rid != TAKEOUT:
                uses[(session, rid)].append(var)
    batches: dict[tuple[datetime.date, str], cp_model.IntVar] = {}
    servings: dict[tuple[datetime.date, str], int] = {}
    already: dict[tuple[datetime.date, str], int] = {}
    outside: dict[tuple[datetime.date, str], int] = {}
    for (session, rid), vars_ in sorted(uses.items()):
        known = existing.get((session, rid))
        if known is not None:
            serving, low = known.servings, known.batches
            high = low if known.fixed or scoring else low + len(vars_)
            outside[(session, rid)] = known.outside
        elif rid in recipes:
            serving, low, high = int(recipes[rid].servings), 0, len(vars_)
            outside[(session, rid)] = 0
        else:
            continue  # a pinned meal of a recipe that is gone: no batch to track
        var = model.new_int_var(low, high, f"b_{session}_{rid}")
        if scoring:
            meals = sum(_upper(v) for v in vars_) + outside[(session, rid)]
            if meals > low * serving:
                problems.append(
                    f"{rid} of the {session} session: {meals} meals for "
                    f"{low * serving} portions"
                )
        else:
            model.add(LinearExpr.sum(vars_) + outside[(session, rid)] <= var * serving)
        batches[(session, rid)] = var
        servings[(session, rid)] = serving
        already[(session, rid)] = low
    ctx = Context(
        scoring=scoring,
        model=model,
        problem=problem,
        category=category,
        macros=macros,
        pinned_macros={
            k: (round(v[0]), round(v[1]), round(v[2])) for k, v in brought.items()
        },
        x=x,
        pinned=pinned,
        planned={(s.date, s.mealtime) for s in problem.slots},
        batches=batches,
        servings=servings,
        existing=already,
        outside=outside,
    )
    return ctx, problems


def _macros_of(recipe: Recipe) -> tuple[int, int, int]:
    m = recipe.per_serving_macros
    return round(m.calories_kcal), round(m.protein_g), round(m.carbs_g)


def _still_good(batch: Batch, day: datetime.date) -> bool:
    """Whether an earlier batch's portion can still be eaten on ``day``."""
    if batch.fridge_days is None or batch.freezer_friendly:
        return True
    return (day - batch.session).days <= batch.fridge_days


# ---------------------------------------------------------------------------
# Terms
# ---------------------------------------------------------------------------


CATCH_ALL = "catch-all"


@dataclass(frozen=True)
class ArchetypeFit:
    """Each planned slot is one of its mealtime's archetypes or the
    catch-all.

    An archetype is exact: it can be chosen only when every dish in the
    slot fits one of its roles and every role's count is met (pins
    included; a pin that fits nowhere rules the archetype out). The
    catch-all takes any dishes (the plan only adds dishes of the
    mealtime's pools) and pays ``catch_all_cost`` plus, per quantity, the
    squared distance to the mealtime's target as a share of it (100% off
    on calories = 1 point).

    Every link is a plain linear constraint with tight coefficients (no
    enforcement literals), so the LP bound sees what a choice implies.
    """

    catch_all_cost: float
    name: str = "archetype fit"

    def build(self, ctx: Context) -> list[Part]:
        parts: list[Part] = []
        model = ctx.model
        for slot in ctx.problem.slots:
            key = (slot.date, slot.mealtime)
            dishes = ctx.x[key]
            pinned = ctx.pinned[key]
            if ctx.scoring and not pinned:
                continue  # an empty meal isn't planned yet: nothing to read
            tag = f"{slot.date}_{slot.mealtime}"
            offered = ctx.problem.archetypes.get(slot.mealtime, ())
            chosen = {a.name: model.new_bool_var(f"a_{tag}_{a.name}") for a in offered}
            catch_all = model.new_bool_var(f"a_{tag}_{CATCH_ALL}")
            model.add_exactly_one([*chosen.values(), catch_all])
            ctx.archetype[key] = {**chosen, CATCH_ALL: catch_all}

            def fits(rid: str, archetype: Archetype) -> bool:
                category = ctx.category.get(rid)
                return any(r.accepts(rid, category) for r in archetype.roles)

            for archetype in offered:
                _check_pools(archetype, dishes, ctx)
                if any(n and not fits(k[0], archetype) for k, n in pinned.items()):
                    model.add(chosen[archetype.name] == 0)  # a pin it has no place for

            # A dish is added only under an archetype that takes it, or the
            # catch-all.
            for k, var in dishes.items():
                room = _upper(var) - pinned[k]
                if room <= 0:
                    continue
                takers = [chosen[a.name] for a in offered if fits(k[0], a)]
                model.add(
                    var - pinned[k] <= room * LinearExpr.sum([*takers, catch_all])
                )

            # Each role's count holds under its archetype.
            for archetype in offered:
                pick = chosen[archetype.name]
                for role in archetype.roles:
                    members = [
                        var
                        for k, var in dishes.items()
                        if role.accepts(k[0], ctx.category.get(k[0]))
                    ]
                    low, high = role.count
                    total = LinearExpr.sum(members)
                    most = sum(_upper(v) for v in members)
                    model.add(total >= low * pick)
                    if most > high:
                        model.add(total <= high + (most - high) * (1 - pick))

            parts.append(
                Part(
                    self.catch_all_cost,
                    catch_all,
                    "no archetype fits: catch-all",
                    slot.date,
                    slot.mealtime,
                )
            )
            target = ctx.problem.targets.get(slot.mealtime)
            if target is not None:
                parts.extend(_off_target(ctx, key, catch_all, target, tag))
        return parts


_QUANTITIES = ("kcal", "protein", "carbs")


def _off_target(
    ctx: Context,
    key: tuple[datetime.date, Mealtime],
    catch_all: cp_model.IntVar,
    target: MealMacros,
    tag: str,
) -> list[Part]:
    """The catch-all's distance to ``target``: per quantity, the squared
    shortfall or excess as a share of the target. Zero when the slot is an
    archetype: the measured value is pulled to the target then."""
    model = ctx.model
    pinned = ctx.pinned[key]
    base = ctx.pinned_macros.get(key, (0, 0, 0))
    goals = (target.kcal, target.protein_g, target.carbs_g)
    parts: list[Part] = []
    date, mealtime = key
    for i, (label, goal) in enumerate(zip(_QUANTITIES, goals, strict=True)):
        added = [
            (ctx.macros[k[0]][i], var - pinned[k], _upper(var) - pinned[k])
            for k, var in ctx.x[key].items()
            if k[0] in ctx.macros and k[1] is not None
        ]
        aim = round(goal)
        meal = base[i] + LinearExpr.sum([m * a for m, a, _ in added])
        most = base[i] + sum(m * room for m, _, room in added)
        high = max(most, aim)
        value = model.new_int_var(0, high, f"{label}_{tag}")
        # value == meal under the catch-all, value == aim otherwise.
        model.add(value - meal <= aim * (1 - catch_all))
        model.add(value - meal >= (aim - most) * (1 - catch_all))
        model.add(value - aim <= (high - aim) * catch_all)
        model.add(value - aim >= -aim * catch_all)
        quad = _add_quadratic(
            model,
            value,
            0,
            high,
            ConvexQuadratic.deviation(aim, 1.0 / (goal * goal)),
            name=f"off_{label}_{tag}",
        )
        parts.append(
            Part(1.0, quad.objective, f"catch-all: {label} off target", date, mealtime)
        )
    return parts


def _check_pools(
    archetype: Archetype, dishes: Mapping[_Key, object], ctx: Context
) -> None:
    for rid in {k[0] for k in dishes}:
        roles = [r for r in archetype.roles if r.accepts(rid, ctx.category.get(rid))]
        if len(roles) > 1:
            raise ValueError(
                f"{rid} is in two roles of archetype '{archetype.name}': "
                f"{', '.join(r.name for r in roles)}"
            )


@dataclass(frozen=True)
class SameDayRepeat:
    """Points per extra use of a recipe in one planned day."""

    weight: float
    name: str = "same-day repeats"

    def build(self, ctx: Context) -> list[Part]:
        parts: list[Part] = []
        for day in sorted({d for d, _ in ctx.planned}):
            recipe_ids = {
                rid
                for (date, _), keys in ctx.x.items()
                if date == day
                for (rid, _) in keys
                if rid != TAKEOUT
            }
            for rid in sorted(recipe_ids):
                uses = ctx.day_uses(day, rid)
                if len(uses) < 2 and all(_upper(u) <= 1 for u in uses):
                    continue
                extra = ctx.model.new_int_var(0, 2 * len(uses), f"twice_{day}_{rid}")
                ctx.model.add(extra >= LinearExpr.sum(uses) - 1)
                parts.append(
                    Part(self.weight, extra, f"{ctx.title(rid)} more than once", day)
                )
        return parts


@dataclass(frozen=True)
class NextDayRepeat:
    """Points per recipe eaten on two days in a row (history included; a
    pair of two history days is left out, nothing can change it)."""

    weight: float
    name: str = "next-day repeats"

    def build(self, ctx: Context) -> list[Part]:
        model = ctx.model
        days = sorted({date for date, _ in ctx.x})
        planned_days = {d for d, _ in ctx.planned}
        eaten: dict[tuple[datetime.date, str], cp_model.IntVar] = {}

        def on(day: datetime.date, rid: str) -> cp_model.IntVar:
            if (day, rid) not in eaten:
                uses = ctx.day_uses(day, rid)
                flag = model.new_bool_var(f"on_{day}_{rid}")
                for use in uses:  # eaten that day as soon as one use is there
                    model.add(flag * _upper(use) >= use)
                model.add(flag <= LinearExpr.sum(uses))
                eaten[(day, rid)] = flag
            return eaten[(day, rid)]

        parts: list[Part] = []
        for first, second in pairwise(days):
            if second - first != _ONE_DAY:
                continue
            if first not in planned_days and second not in planned_days:
                continue
            both = {
                rid
                for (date, _), keys in ctx.x.items()
                if date in (first, second)
                for (rid, _) in keys
                if rid != TAKEOUT
            }
            for rid in sorted(both):
                if not ctx.day_uses(first, rid) or not ctx.day_uses(second, rid):
                    continue
                flag = model.new_bool_var(f"repeat_{first}_{rid}")
                model.add(flag >= on(first, rid) + on(second, rid) - 1)
                parts.append(
                    Part(
                        self.weight,
                        flag,
                        f"{ctx.title(rid)} again the next day",
                        second,
                    )
                )
        return parts


@dataclass(frozen=True)
class Leftovers:
    """Points per portion of a batch the plan leaves uneaten (Unassigned),
    for every batch it touches, manual ones included. A session the horizon
    cuts off pays a token ``CUT_OFF_SHARE`` of it: its cycle continues past
    the horizon, so its leftovers may still be eaten, but it must not cook
    more than its planned meals need."""

    weight: float
    name: str = "leftovers"

    def build(self, ctx: Context) -> list[Part]:
        parts: list[Part] = []
        for (session, rid), var in ctx.batches.items():
            weight = self.weight
            if session in ctx.problem.truncated:
                weight *= CUT_OFF_SHARE
            used = [
                v
                for keys in ctx.x.values()
                for (k_rid, k_session), v in keys.items()
                if k_rid == rid and k_session == session
            ]
            serving = ctx.servings[(session, rid)]
            unused = var * serving - LinearExpr.sum(used) - ctx.outside[(session, rid)]
            # Never below zero, even in a scored week with too many meals.
            left = ctx.model.new_int_var(
                0, _upper(var) * serving, f"left_{session}_{rid}"
            )
            ctx.model.add(left >= unused)
            cut = " (cut-off session)" if session in ctx.problem.truncated else ""
            parts.append(
                Part(
                    weight,
                    left,
                    f"{ctx.title(rid)}: portions left over{cut}",
                    session=session,
                )
            )
        return parts


@dataclass(eq=False)
class _QuadraticTerm:
    """One cut quadratic: what ``_add_quadratic`` built for ``q(x)``.

    ``t >= x²`` via secants at ``breakpoints`` (exact there, a slight
    overestimate between them); ``objective`` is ``c·t + b·x + d``. Report
    ``q(value of x)``, not the cut estimate.
    """

    x: LinearExpr
    t: cp_model.IntVar
    objective: LinearExpr
    q: ConvexQuadratic
    breakpoints: tuple[int, ...]


def _add_quadratic(
    model: cp_model.CpModel,
    x: LinearExpr,
    lo: int,
    hi: int,
    q: ConvexQuadratic,
    *,
    name: str,
    max_cuts: int = 100,
) -> _QuadraticTerm:
    """Add ``q(x)`` for an integer expression ``x`` known to lie in ``[lo, hi]``.

    Adds ``lo <= x <= hi`` (past the outer breakpoints a secant would
    underestimate ``x²``, so the bounds must hold), a variable ``t`` and at
    most ``max_cuts`` secant cuts ``t >= (p + r)·x - p·r`` for neighbouring
    breakpoints ``p``, ``r``. The caller adds the returned ``objective`` to
    its single ``minimize`` call.
    """
    model.add(x >= lo)
    model.add(x <= hi)
    squares = (lo * lo, hi * hi)
    t_min = 0 if lo <= 0 <= hi else min(squares)
    t = model.new_int_var(t_min, max(squares), f"{name}_sq")
    breakpoints = square_breakpoints(lo, hi, q.vertex, max_cuts)
    if len(breakpoints) == 1:
        model.add(t == lo * lo)
    for left, right in pairwise(breakpoints):
        model.add(t >= (left + right) * x - left * right)
    return _QuadraticTerm(
        x=x,
        t=t,
        objective=q.c * t + q.b * x + q.d,
        q=q,
        breakpoints=breakpoints,
    )
