# Planner objective: design

Status: agreed direction, not built. It replaces the hand-weighted point
system in `docs/planner.md` (Point system, Terms). The hard structure stays:
slots, archetypes, pins, sessions and batches, the catch-all.

## Why a redesign

The planner balances things that conflict: cooking effort, variety,
macros. Every version so far put these in one objective with hand-picked
weights, and each fix exposed the next absurdity (all chili; expensive
dishes starved; leftovers penalised twice). The causes:

- **A trade-off can't be avoided.** Effort alone plans chili every day; the
  smallest meaningful problem already contains the effort-vs-variety
  conflict. Picking one of several Pareto-optimal plans needs trade-off
  information. Methods only change where that information lives (weights,
  targets, priorities, a choice from a menu); none removes it.
- **People hold no exchange rates.** Nobody can say "effort is worth 0.7
  variety". People can easily say "this week is better than that one".
- **Hand weights don't compose.** Each weight means something only relative
  to the others, so every new criterion forces re-tuning them all. With 4-5
  weights, tuning by hand is itself a high-dimensional, non-smooth search.
- **An optimizer exploits every gap.** Any stated proxy for "a good week"
  gets pushed to its extremes (Goodhart's law).

## The approach

1. **Rules stay rules.** Anything strict is a hard constraint. It needs no
   weight and never upsets a balance; it cuts the feasible set.
2. **Priorities between tiers are computed, never tuned.** A tier that must
   always lose (the catch-all today) costs an upper bound of everything else
   plus one. Recomputed from the terms that exist, so additions can't break
   it.
3. **A small soft core of three measures:** effort, variety, macros, in
   domain units, from formulas we design.
4. **How much each matters, and how that changes as it gets worse, is
   fitted, not typed.** A corpus of your judgments ("this plan is better
   than that one") is fitted by a deterministic algorithm into one convex
   value curve per measure. When a criterion
   is added, the fit is redone against every judgment ever made, so earlier
   preferences are preserved by construction; when one can't be, the fit
   names the judgment that conflicts.
5. **The LLM works at calibration time, never in the planning loop.** It
   helps build the corpus and hunts for exploits. Its outputs are frozen as
   rules or judgments you review. The planner stays CP-SAT: deterministic,
   fast, explainable.

## Structure: three layers

The standard multi-attribute value model (Keeney & Raiffa):

  cost(plan) = Σ vᵢ(xᵢ)

1. **Measures xᵢ**: plain domain quantities in linear units (active
   minutes, grams of protein off target, repeated dishes). No preferences
   inside. They say what happened. **This is the only part we design.**
2. **Value functions vᵢ**: one per measure, convex, piecewise-linear,
   **fitted** from the corpus, all at once from whole-plan judgments. They
   carry both the weight (how large the slopes are) and the shape (where
   they bend); there are no separate weights.
3. **Judgments**: the corpus the fit learns from.

**Why fitted shapes, not fixed ones.** A fixed shape that is wrong anywhere
in the judged range forces the fit to compromise one weight: it scales the
measure down to limit the damage at the bad end and undercounts it
everywhere else (misspecification bias). Fitted piecewise-linear shapes
bend only where your answers need them to. This is the UTA method
(Jacquet-Lagrèze & Siskos, 1982).

**A value curve has no meaning in isolation.** Minimizing one measure alone
picks the same plan under any increasing transform; "twice as bad" is not a
property of one measure. Curvature means how the exchange rate with the
other measures changes as this one gets worse ("fixing the next 100 kcal is
worth more cooking when you're 600 off than when you're 100 off"). That is
why shapes are fitted jointly, not designed one by one.

Curvature goes inside a measure only when concentration *within* it matters
(one disaster day vs. several mild ones); everything about the size of the
total belongs in vᵢ.

**Separability.** The additive form assumes mutual preferential
independence: a trade-off between two measures doesn't depend on the
third. This is a claim about how you *value* outcomes; the measures still
interact freely in the feasible set, which the solver handles. Checked
informally and accepted. Joint extremes, where it is most likely to fail,
are covered by rules (session cap, catch-all tier). If the corpus later
shows misfits concentrated where several measures are bad, the minimal
repair is one cross term for that pair.

**Ranking under stress:** macros protected, effort important, variety gives
first. Recorded as the intent for the tails (Step 2).

## Design checks (apply to every decision)

Concerns that came up along the way and hold for every measure, rule and
fit. Every new decision is checked against this list.

**Method**
- **Domain meaning first.** Start from a plain statement of what matters
  ("I haven't had X in ages"), then attack it with the known complications.
  Never start from what the solver happens to encode well.
- **No magic numbers.** Every constant either has a domain meaning you can
  state (210 minutes of cooking, a 7-day window), is computed (the
  catch-all's cost), or is fitted from judgments. Anything else is a
  smell. Keep a list of the design constants (neutral list, τ, α, window
  lengths) and review them.
- **Additions never re-tune what exists.** A new measure or rule may change
  the plan, never the meaning of earlier numbers. Earlier judgments stay
  valid; when one can't be honoured, the fit names it.
- **Keep concerns apart.** Never pay for one concern in another's currency
  (aging discounted effort to buy variety, and distorted the session
  calendar). Split into sub-models where trade-offs are internal (macros).
- **Rules for what is strict.** A hard rule needs no weight and never
  upsets a balance.

**Optimizer behaviour**
- **Goodhart: the optimizer exploits every gap.** For each measure ask:
  what is the cheapest absurd plan that scores well on it?
- **Starvation and overuse.** Does a cheap option crowd out everything
  else? Does something get scheduled more because it looks cheap?
- **Concentration.** Convex curves spread badness; concave ones invite one
  disaster day or one dish all week. Convex by default; concave only on
  purpose.
- **Rolling horizon.** Only the first week is cooked. A measure scored at
  the horizon's end can be satisfied in look-ahead days that are never
  executed (procrastination). Charge per day; look further ahead than you
  act; edge terms only where they can't be gamed.
- **Extremes are designed, not fitted.** Fits are valid where judgments
  are; beyond, the shapes and rules decide. Joint extremes go to rules.
- **Library growth.** A measure must not grow just because recipes are
  added (neglect of every recipe nags more as the library grows).

**Fitting**
- **Identifiability.** Collinear measures (kcal and its macros, several
  variety counts) can't be told apart by a fit; drop or combine them.
- **Separability.** The additive form assumes a trade-off between two
  measures doesn't depend on a third. Check new measures against it.
- **Stability and scale.** Each fit has an arbitrary overall scale;
  re-fitting a part re-fits everything downstream (cascade). If scales
  drift, anchor outputs to reference profiles.
- **Corpus durability.** Store plans, not measure values, so judgments
  survive formula changes. Contradictions are expected; judgments enter
  softly.
- **Questions must be informative.** Pairs equal on every rule and tier;
  pairs where the measures being separated disagree.

**Numerics and engineering**
- **Numeric resolution.** CP-SAT is integer: scaled values must separate
  plans that judgments separate; approximation error stays below the
  typical gap between judged pairs. Keep magnitudes in a sensible range.
- **One source of truth.** Each formula defined once, used by solver and
  fitter, with a test that they agree.
- **Determinism and explainability.** Same input, same plan; every cost
  traceable to a measure (Explain, #217).
- **Exact semantics.** State whether a measure counts exposure or overlap,
  pairs or events; make indicators exact so reports don't lie.
- **Size: estimate, then measure.** Revisit an encoding only when measured
  performance says so.
- **History and pins** are constants, never decisions; sunk effort is free.
- **Missing data** goes to a filling layer, not into measure definitions.
- **Every measure is bounded.** Computed tiers (the catch-all) cost an
  upper bound of all soft terms plus one, so each measure needs a
  computable upper bound over its range (finite plans, capped neglect).

## Archetypes (decided)

A parallel system of rules, not part of the objective. Its only job: force
every meal into a recognised shape, with the simplest escape hatch for
clashes with manual planning.

- **Shapes are rules.** Per mealtime, archetypes with roles, pools and
  counts ("a plate has one protein"). They define the feasible set; the
  objective only ranks plans inside it. Role counts are structural domain
  statements, not tuning constants.
- **Catch-all: the escape hatch.** A slot that no archetype can take (a pin
  that fits nowhere, two proteins, party leftovers) uses the catch-all,
  which takes any dishes from the mealtime's pools. It is a computed tier:
  it costs an upper bound of all soft terms plus one, so it loses to any
  real archetype whatever the soft terms say.
- **No extra machinery.** The catch-all has no macro model of its own: the
  per-mealtime targets and its 1/goal² quadratic go. A catch-all meal is
  scored by the daily and rolling macro measures like any other meal. No
  manual constants remain beyond the shapes themselves.
- **Implementation rework** (the idea stays; the code was tangled):
  - split the archetype constraints (choice per slot, exactly one shape,
    role counts, pins ruling shapes out, linear links) from the tier
    pricing;
  - a generic tier step runs after all soft measures exist and prices the
    catch-all from their fitted curves' upper bounds; `plan()` no longer
    orders terms around it;
  - keep the plain linear links with no enforcement literals (a week from
    10 s to 0.8 s) and pool validation at load time.
- **Test before trusting:** without a meal-level pull, a catch-all meal
  might be odd alone but balance the day (a tiny dinner after a huge
  lunch). Check the two-protein and party-chicken cases once the macro
  measures exist.
- **Scope P** for neglect is taken from the pools after the redesign.

## Step 1: three measures

Each measure is in domain units, convex in the decision variables (linear,
or an absolute value of a linear expression), with an obvious **minimum**
(the one domain input to its value function: zero minutes, on target).

- **Two-sided measures are signed** (protein short vs. over). The fit can
  learn different slopes on each side, so the value function is V-shaped
  around the target: convex, not monotone over the signed scale.
- **No anchors or normalization.** Measures stay in natural units; the
  fitted slopes absorb them.

**Effort** (decided). Active minutes (prepping or cooking; waiting excluded)
summed over new batches:

  effort = Σ new batches `active_min` − salvage, in minutes

- Minimum: 0 minutes. Until fatigue is modelled, the per-session cap on
  active minutes is a rule; a per-session convex term is a later option.

- `active_min` is a new recipe front-matter field; until a recipe has one,
  it counts 20 minutes.
- Made-fresh items are single-portion batches, so the plain sum covers them.
- Pinned meals, batches already cooked and takeout cost nothing (sunk).
- Session internals (parallel batches sharing work, per-session overhead)
  are ignored for now.
- For scale: 210 min is a week of 21 meals (3 a day, snacks ignored) from
  2-meal batches of 20 minutes each (10.5 batches). Realistic batches of 3-6
  portions should land around 70-130 min.
- Every cooked batch counts full effort whether or not it is eaten:
  unused portions are wasted effort. No separate leftover penalty.
- **Horizon edge**: the plan looks further ahead than the week you cook, so
  end-of-horizon effects fall outside the executed part.
- **Salvage**, to smooth the far edge: portions still within their fridge or
  freezer life at the horizon end are credited
  `active_min × remaining / batch_portions`. Credit applies only to batches
  cooked in the look-ahead part, never in the executed week: full credit
  makes surplus cooking free, and a freezer batch cooked this week would
  otherwise net to zero effort.

**Variety.** Two different measurements, not one at two scales:

- **Exposure** ("had too much of it lately"): local time. Concentration of
  what you eat; covers repeats, streaks and overuse.
- **Neglect** ("haven't had anything like it in ages"): longer term.
  Coverage; the only measure that brings an expensive dish back when
  enough cheap variety exists.

They are linked but not interchangeable: a large pool allows neglect
without overuse (an even rotation of cheap dishes while expensive ones
never appear), and overuse without neglect (everything once a month, chili
every 4 days).

*Exposure (decided): recent exposure, per pair of similar recipes.*
Boredom builds with every recent serving, not just the last one: a third
day of the same dish is worse than the second, and a three-day streak is
worse than two separate two-day repeats. Local, intra-week only.

**Rule:** no recipe twice on the same day, across all mealtimes (snacks
included).

**Precomputed constants** (outside the solver):
- **Ingredient vector** v_i per recipe: ingredient shares **by mass,
  excluding a neutral list** (oils, salt and spices, broth, vinegar:
  flavour or cooking function, not "what I ate"), summing to 1. Not by
  calories: oil would dominate. Neutral items are a tag on catalog entries.
- **Similarity** S(i,j) = Σ_k min(v_ik, v_jk), the fraction of ingredients
  two recipes share; S(i,i) = 1, so a plain repeat is the special case.
  Chicken breast on a plate and a soup with chicken overlap partially.
- **Threshold:** S(i,j) = 0 below τ ≈ 0.2, keeping the model sparse.
- **Day share** w_i = recipe i's portion mass / a nominal daily food mass
  (nominal, not the plan's actual total, which would make it non-linear).
- **Pair weight** a(i,j) = min(w_i, w_j) · S(i,j). A full day repeated
  identically sums to exactly 1, whatever the meals' shapes.

**Measures,** with s(i,d) = 1 if recipe i is eaten on day d (diary days and
pins are constants):

  R_g = Σ over planned days d, recipes i, j of a(i,j) · s(i,d) · s(j,d−g),
  for g = 1, 2, 3 (the earlier day may be logged)

  R₀ = Σ over planned days d, pairs i < j of a(i,j) · s(i,d) · s(j,d)
  (different recipes on the same day, any mealtimes)

Four days or more apart is free. The 3-day cutoff is tunable: extending
the gaps (up to about 28, with smaller fitted costs) turns the same measure
into an overuse measure, since same-dish pairs in a window are about
Σ f(f−1)/2 over dish frequencies f, a concentration index (Simpson). The
fit decides how far exposure still matters.

- **Meaning:** R_g = how much of each day's food, in day-shares, is like
  food you ate g days earlier, summed over planned days. A full day
  repeated next day adds 1 to R₁; repeating only a lunch protein that is
  30% of the day adds 0.3, a similar but different recipe 0.3 × S.
- **Streaks** build up as exposure: a full repeat on days 1-2-3 gives
  R₁ = 2, R₂ = 1; two separate repeats (1-2, 5-6) give R₁ = 2. Per meal
  ("staleness"): a meal costs c₁ per similar thing eaten yesterday, c₂ two
  days ago, c₃ three days ago.
- **Exposure, not overlap:** if yesterday had two chicken recipes, today's
  chicken plate pairs with both, so the cost can exceed the grams actually
  shared. Intended: having had chicken twice yesterday makes today's
  staler.
- **Cost:** c₀·R₀ + c₁·R₁ + c₂·R₂ + c₃·R₃; fitted, c₁ ≥ c₂ ≥ c₃ ≥ 0,
  c₀ ≥ 0 (the fit decides where it sits).
- **Encoding:** s(i,d) = the sum of the recipe's slot assignments that day
  (≤ 1 by the rule). Each product s·s is an exact AND boolean
  (p ≥ s₁ + s₂ − 1, p ≤ s₁, p ≤ s₂). One per similar recipe pair (S ≥ τ),
  day and gap, only for recipes in some pool. For 40 recipes with about 5
  similar partners each: gaps 1-3 count ordered pairs (440 × 14 days × 3 ≈
  18.5k), gap 0 unordered pairs of different recipes (200 × 14 ≈ 2.8k):
  about 21k booleans. Fewer in practice: products with a diary day or a pin
  are linear (no boolean), and pairs that can never share those days
  (mealtime pools, archetypes) need none. Relaxation: p ≥ s₁ + s₂ − 1 is
  the tightest linear relaxation of an AND (McCormick). Revisit only if
  performance is a concern: a pair-free encoding exists (per recipe, day
  and gap, t ≥ E − M·(1 − s) with E = Σ_j a(i,j)·s(j,d−g) linear; ≈ 2.2k
  variables, weaker relaxation), as does an ingredient formulation (gram
  variables, min overlap in the solver) if pairs above τ approach
  recipes². 3 days of history (macros need 6).
- **Review after implementing:** you want to look at the similarity table
  (which recipes count as similar, how strongly) and maybe tweak the
  neutral list, τ or the weighting.
- **Later: cooking method.** A method tag per recipe (roasted, boiled,
  braised, pan-fried, steamed, raw; LLM-drafted from the steps, cookware a
  strong hint), folded into S: S = S_ingredients × (1 − α · [methods
  differ]), α a design constant set by looking at the table. Refinements if
  needed: a method-distance table (roasted closer to pan-fried than to
  boiled); other dimensions (flavour profile, texture) as further tags and
  discounts in S. Only S changes; solver, fit and corpus don't.
- Considered and rejected: counting only the gap to the *previous* serving
  (blind to streaks); "the nth time this week" (blind to timing); daily
  ingredient sums with min overlap in the solver (exact grams, but
  ingredient math in the solver, nothing to review, gap 0 needs its own
  formula).

*Neglect (decided).* "I haven't had anything like X in ages."

For each recipe i in a scope P (which recipes count is decided with the
archetype redesign, not here) and each planned day d:

- **Had something like X:** e(i,d) = 1 if some recipe j with S(i,j) ≥ σ is
  eaten on day d. S is the exposure similarity; σ ("close enough to count
  as having it") is stricter than τ. σ = 1 means only the recipe itself.
- **Neglect:** N(i,d) = 0 if e(i,d), otherwise min(N(i,d−1) + 1, N_max),
  N_max = 60 days (arbitrary). The first planned day starts from the diary
  (a constant).
- **Cost,** charged every planned day and averaged over the scope:

  neglect = (1/|P|) · Σ over planned days d, Σ over i ∈ P of v(N(i,d))

  v fitted: rising, convex, probably zero for the first couple of weeks.
  Meaning: the average daily cost of how long, across your recipes, it's
  been since you had something like each one.

Checks:
- **Procrastination:** charged every day, so pushing a neglected dish into
  look-ahead days keeps costing until it is eaten.
- **Concentration:** convex v makes one dish neglected 40 days cost more
  than two neglected 20 each; the most neglected comes first.
- **Library growth:** averaged over |P|.
- **Concerns apart:** discounts no effort, changes no session cost; none of
  aging's problems. Rejected earlier: long-term caps (cheap dishes crowd out
  expensive ones) and aging discounts.
- **Stand-ins (Goodhart):** one generic dish similar to many resets them
  all if σ is low. σ must be strict; the similarity-table review covers it.
- **Token portions:** one serving resets neglect. Accepted: you did have
  it, and batch effort makes token batches expensive.
- **Identifiability:** neglect and long-range exposure tend to move in
  opposite directions; the corpus needs pairs where they disagree (an even
  cheap rotation vs. one that brings back a neglected dish at some extra
  repetition).
- **Numerics and size:** N is a small bounded integer, v a lookup table
  (`AddElement`), exact without convexity. One OR-boolean and one integer
  per scope recipe and day. Up to N_max days of diary, all constants.
- **σ is selected, not hand-set:** it sits inside the measure, so it can't
  be fitted like a slope (the fit isn't linear in σ). Instead, fit the
  model for each σ on a small grid (0.4 … 1.0) and keep the one that best
  predicts held-out judgments (fixed folds, deterministic), as for any
  family change. Start from a default (0.6); the corpus moves it only when
  it clearly predicts better, which needs judgments involving similar
  stand-ins.
- **Starting value:** having something like X once resets N to 0. A
  recipe with nothing like it eaten in the last N_max days (a new recipe,
  or a long-forgotten one) starts at N_max: maximum priority, exactly what
  it would have reached had it not been chosen for N_max days. A new recipe
  similar (S ≥ σ) to something eaten recently starts lower, since the
  diary already counts that as having it.
- **Seasonal dishes:** deferred to v2 (none yet).
- **Open:** the scope P (with the archetype redesign).

**Variety sub-model** (decided), like macros: the top level sees one
variety number.

  variety = exposure + λ_v · neglect

1. Exposure costs (c₀ … c₃, or longer gaps) fitted from repetition
   patterns alone ("which week repeats worse?").
2. The neglect curve v fitted from neglect patterns alone ("which set of
   neglected dishes is worse?").
3. λ_v from weeks where the two disagree, with effort and macros held
   equal: an even rotation of cheap dishes vs. one that brings back a
   neglected dish at some extra repetition. These are exactly the pairs
   identifiability needs.

Fitted separately from the top-level trade-off, as the macros node is.
Valid if the exposure-vs-neglect trade-off doesn't depend on effort or
macros. Re-fitting a part cascades downstream.

**Macros** (decided). Its own sub-model, so trade-offs between macros stay
inside nutrition and never meet effort or variety. The top level sees one
macros number.

- **Measures:** kcal, protein, carbs, fiber. Each is a signed deviation
  from target, relative to the target (fraction off). Fat stays out: given
  kcal, protein and carbs it is the residual (kcal ≈ 4P + 4C − 2Fib + 9F,
  carbs being total carbohydrate), and keeping all five would make the fit
  unidentifiable.
- **Two time scales:**
  - *daily*: each day's total vs. the daily target (meals within a day
    compensate). "Missing hard on a day is not good."
  - *rolling*: the 7-day average ending on each day vs. the target.
    "Missing hard on average is super bad." Windows reach 6 days back into
    the diary, so planning history grows from 1 day to 6.
- **Per day, then averaged:** each day's value goes through its curve, and
  the costs are averaged over the horizon's days (not summed), so units stay
  "per day" whatever the horizon length. With a convex curve, one very bad
  day costs more than the same miss spread thin.
- **Curves:** one convex V-shaped curve per macro and scale, the two sides
  independent (protein short is not protein over). Stated so far, as a
  prior: protein short steepest; kcal over moderate; carbs short mild.
- **Fitted in three parts:**
  1. the daily sub-model, from single-day profiles ("which day is worse?");
  2. the rolling sub-model, from 7-day average profiles ("which week
     average is worse?");
  3. one number λ between them, macros = daily + λ · rolling, from
     concrete weeks where the scales disagree (a few hard days that average
     out vs. a mild drift every day), each scored by both sub-models.
     Read back as a sentence ("a week averaging 15% protein short is as bad
     as N days at 40% short") for a sanity check.
  Each fit pins its own arbitrary overall scale, so re-fitting a part
  re-fits everything downstream of it (λ, then the top level) against
  their stored judgments: a cascade, cheap at a few parameters. No anchors
  needed. Valid if within-day trade-offs don't depend on the weekly average
  and vice versa. Fitting stability across re-fits is a known concern;
  acceptable with a fixed corpus and automatic fitters. If scales drift,
  anchoring each part's output to a reference profile is the remedy.
- **Targets** are config values per person, given to the scorer as they
  are; the measures are already relative (fraction off), so curves are
  scale-agnostic.
- **Missing data** (unlogged days, entries without macros) is handled by a
  data-filling layer, outside this design.
- **Scorer:** an AI role-playing a nutritionist judges the profiles and
  weeks; you spot-check and correct, your corrections counting more.
- **Catch-all:** no macro model of its own (see Archetypes); a catch-all
  meal is judged by this measure like any other.

## Initial values (prior, before any corpus)

Arbitrary but reasoned starting values, so the planner can run and be
tested before judgments exist. The corpus replaces them. Everything is
priced in one currency, **minutes of active cooking**, so each number reads
as "how many minutes of cooking would I spend to avoid this?". Meal prep
repeats on purpose (a batch of 4 lunches is eaten over 4 days), so repeat
prices stay modest next to a batch's effort.

**Effort:** 1 per active minute; 20 minutes per batch for a recipe without
`active_min`. Session cap 150 active minutes (rule).

**Daily targets** (placeholder until set per person): the sum of today's
per-mealtime averages, kcal 2168, protein 158 g, carbs 228 g; fiber 30 g.

**Daily macros,** minutes per day per % off target:

| | Free up to | Then | Beyond |
|---|---|---|---|
| Protein short | 5% | 2 per % to 20% | 5 per % |
| Protein over | 20% | 0.5 per % | |
| Kcal over | 5% | 1.5 per % to 15% | 3 per % |
| Kcal under | 10% | 1 per % | |
| Carbs short | 15% | 0.5 per % | |
| Carbs over | 20% | 0.3 per % | |
| Fiber short | 20% | 0.5 per % | |
| Fiber over | free | | |

A day 20% short on protein costs 30 minutes; 25% over on kcal, 45.

**Rolling macros** (7-day average): the same slopes, free zones halved,
λ = 3.

**Exposure** (per pair, in day shares): c₀ = 15, c₁ = 20, c₂ = 10, c₃ = 4.
A whole day repeated next day costs 20; a lunch protein (30% of the day)
repeated next day, 6; a 4-day run of one lunch protein, about 13 in all,
well under a second batch's effort.

**Neglect** (per recipe per day): free to 14 days, +0.2 per day from 15 to
30 (3.2 per day at 30), +0.5 per day beyond (about 18 per day at the cap).
λ_v is set so a recipe's cost is as stated: λ_v = |P| at today's scope size
(averaging over the scope only guards future growth). A dish neglected for
a month builds up about 45 minutes over a 14-day horizon, enough for one
extra 20-30 minute batch.

**Similarity:** τ = 0.2, σ = 0.6, N_max = 60. Neutral ingredients: the
spices aisle, oils, broth, vinegars, soy sauce. Nominal daily food mass for
day shares: computed from the library (see the prototype).

**Behaviour tests** (survive re-fits; exact plans don't):
1. Empty horizon: several distinct dishes, no dish all week, daily macros
   mostly in their free zones.
2. Starvation: a dish neglected 40 days appears; the same dish eaten
   yesterday doesn't.
3. Streaks: no recipe 3 days running unless archetypes leave no choice.
4. Party pin: chicken that fits no archetype takes the catch-all, and that
   day's macros still land near target.
5. Compensation: three protein-short history days lead to more protein in
   the first planned days.
6. Session cap: no session over 150 active minutes.
7. Raising c₁ never lowers the number of distinct batches.
8. Raising effort's price never raises total active minutes.
9. Raising the protein-short slope never raises total protein shortfall.
10. Adding a recipe nobody plans doesn't make neglect jump (averaging).

## Step 2: fitting the value functions

cost = Σ vᵢ(xᵢ), each vᵢ convex piecewise-linear with vᵢ(minimum) = 0.

- **Breakpoints** are a statistical and computational choice, not a domain
  one: they set the resolution at which a bend can be learned. Placed at
  the quantiles of judged plans. Convex
  regression (Hildreth 1954; Seijo & Sen 2011) could fit without preset
  breakpoints; a grid is simpler and close enough.
- **Fit:** "A better than B" is linear in the slopes, so the fit is a small
  convex LP/QP, deterministic. Judgments enter softly (contradictions are
  expected). Constraints:
  - convex: each slope ≥ the previous one (plain convexity; piecewise
    linear can't be strictly convex and needn't be);
  - non-decreasing away from the minimum (worse is never better);
  - vᵢ(minimum) = 0 and one overall scale fixed (e.g. a margin of 1), since
    only differences between plans are observed.
- **Smoothness penalty** on slope changes keeps each curve near-linear
  until answers show a bend, so extra slopes cost questions only where
  curvature really exists.
- **Tails** (beyond the last breakpoint, where there are no judgments):
  continue the last fitted slope. The ranking under stress then follows the
  fitted tail slopes. If those don't protect macros, a designed tail for
  macros (quadratic beyond the last breakpoint, matching its value and
  slope) is the fallback; effort is held by the session cap.
- **Solver:** a convex piecewise-linear function is a max of linear pieces,
  plain linear constraints (a quadratic tail would use `_add_quadratic`).
- **Diagnosing misfit:** residuals clustered in one region of one measure
  ask for a breakpoint there, a local change that re-tunes nothing else.
  New *measures* never emerge from the fit; they come by design, prompted
  by judgments the fit keeps getting wrong. A change of breakpoints or
  measures is a versioned event: the corpus is re-scored and flipped
  judgments reported.
- No value tree: the fit is flat and the questions are about whole plans.

## Step 3: the corpus

- **Binary judgments in domain language**: plan A better than plan B, with
  an optional reason. The regression suite for preferences.
- **Store plans, not measure values**, so a judgment survives any later
  change to a measure's formula and is re-featurized.
- **Contradictions are expected.** Judgments enter the fit softly
  (Bradley–Terry / logistic, or soft margin), never as hard cuts in the
  planning solver. Persistent misfits point to moods, mistakes or a missing
  feature.
- **Pairs equal on every tier.** A pair that differs on a rule or a
  computed tier (catch-all use) is already decided and teaches the fit
  nothing; the generator only shows pairs that differ in the three measures.
- **Few questions, well chosen.** Random pairs are mostly dominated and
  teach nothing. Pairs come from the solver: two plausible value-curve
  fits that give different plans, always including the current
  optimum, so any spurious valley in the fit is shown to you. Order of
  magnitude: 5-10 judgments per fitted slope, fewer with a good prior;
  spread over normal use, one or two when planning a week.
- **Prior from "people in general"**, so your answers only correct where
  you differ.
- **LLM help (RLAIF-style):** you write vague preferences as plain-text
  principles; an LLM judges candidate pairs by them; your answers correct
  where it misreads. LLM-as-judge biases (position, verbosity,
  inconsistency) are handled by structured summaries, random order and
  judging both orders.
- **Exploit hunting:** an LLM inspects many solves for odd patterns and
  turns each finding into a candidate rule or a labelled judgment you
  approve. The formulation improves permanently instead of being patched
  per run.

## Step 4: code

Shape only; details after steps 1-3.

- Measure formulas defined once and used by both the solver (CP-SAT
  expressions) and the fitter (Python over stored plans), with a test that
  the two agree on sample plans within a margin well below the typical gap
  between judged pairs.
- Corpus storage: plans plus judgments, versioned with the measures and breakpoints.
- Fitter: deterministic convex LP/QP over segment slopes, with convexity,
  monotonicity and a smoothness penalty (numpy/scipy is enough at this scale; any new dependency needs your OK).
- Question generator: solver runs under two plausible fits, no-good cuts
  for diverse Pareto plans.
- Optional menu: a few Pareto points (reference points or ε-bounds) for you
  or the LLM to choose from; what-if explanations on request.
- Existing pieces kept: archetypes (reworked, see Archetypes), pins,
  Explain (#217) reporting per-measure costs.

## Literature

- Goal programming: Charnes & Cooper (1955, 1961); Jones & Tamiz,
  *Practical Goal Programming* (2010); extended GP, Romero (2001).
- Reference points: Wierzbicki. Satisficing: Simon.
- Multi-attribute value theory and value trees: Keeney & Raiffa (1976);
  von Winterfeldt & Edwards (1986). Preferential independence: Debreu
  (1960), Gorman (1968); measurable value functions: Dyer & Sarin (1979).
- Rolling-horizon lot sizing, end effects: Wagner–Whitin planning
  horizons; Stadtler (2000), proportional set-up charging; Fisher, Ramdas &
  Zheng (2001), ending inventory valuation.
- Convex regression: Hildreth (1954); Seijo & Sen (2011).
- Interactive trade-off estimation: Geoffrion, Dyer & Feinberg (1972);
  Zionts & Wallenius (1976). Preference disaggregation (UTA):
  Jacquet-Lagrèze & Siskos. Inverse optimization: Ahuja & Orlin.
- Pairwise choice: Bradley–Terry (1952); choice-based conjoint and optimal
  experimental design.
- Bayesian preference learning: Chu & Ghahramani (2005); González et al.
  (2017); Lin et al. (2022), EUBO.
- Diversity indices: Hill numbers; Simpson.
- LLMs: Constitutional AI (Bai et al. 2022); RLAIF (Lee et al. 2023);
  LLM-as-judge biases (Zheng et al. 2023); OptiGuide (Li et al. 2023);
  NL4Opt, OptiMUS.
