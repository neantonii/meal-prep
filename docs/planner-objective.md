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
3. **A small soft core of three metrics:** effort, variety, macros. Each is
   one number, from a formula we design, hiding its internals from the level
   above.
4. **The trade-off between them is fitted, not typed.** A corpus of your
   judgments ("this plan is better than that one") is fitted by a
   deterministic algorithm into the top-level coefficients. When a criterion
   is added, the fit is redone against every judgment ever made, so earlier
   preferences are preserved by construction; when one can't be, the fit
   names the judgment that conflicts.
5. **The LLM works at calibration time, never in the planning loop.** It
   helps build the corpus and hunts for exploits. Its outputs are frozen as
   rules or judgments you review. The planner stays CP-SAT: deterministic,
   fast, explainable.

## Structure: three layers

The standard multi-attribute value model (Keeney & Raiffa):

  cost(plan) = Σ wᵢ · vᵢ(xᵢ)

1. **Measures xᵢ**: plain domain quantities, linear-ish, no preferences
   inside (active minutes, kcal off target, repeated dishes). They say what
   happened.
2. **Value functions vᵢ**: designed, convex, non-decreasing, anchored
   v(0) = 0 and v(1) = 1. They say how bad that is, edges included.
   Curvature lives here, not in the measures.
3. **Weights wᵢ**: three, fitted from the corpus (two degrees of freedom;
   only ratios decide the plan). They set the trade-off in the normal range.

Curvature goes inside a measure only when concentration *within* it matters
(one disaster day vs. several mild ones); everything about the size of the
total belongs in vᵢ.

**Separability.** Additive form assumes mutual preferential independence:
a trade-off between two metrics doesn't depend on the third. This is a
claim about how you *value* outcomes; the metrics still interact freely in
the feasible set, which the solver handles. Checked informally and
accepted. Joint extremes, where it is most likely to fail, are covered by
rules (session cap, catch-all tier). If the corpus later shows misfits
concentrated where several metrics are bad, the minimal repair is one cross
term for that pair.

**Extremes are designed, not fitted.** Weights are exchange rates measured
where your judgments are (ordinary weeks). Far outside, the shapes of vᵢ
decide which metric gives way: any quadratic eventually outgrows any linear
term, whatever the weights. Your ranking under stress: **macros protected,
effort important, variety gives first.**

## Step 1: three measures

Each measure is a **cost** (lower is better), **convex** in the decision
variables, and **normalized to fixed anchors**:

  x_norm = (x − x_ideal) / (x_bad − x_ideal)

- 0 = ideal; 1 = a reference bad week, the kind you'd complain about but
  plausible. These are anchors, not bounds: a week twice as bad scores 2.
  Never min-max per solve, never clip or squash; those flatten exactly the
  large deviations the value functions are meant to punish.
- Anchors make weights comparable across metrics and stable across re-fits
  (the range effect).
- Put anchors in the realistic range so typical plans spread over about
  0-1.5; otherwise the solver's integer resolution can't separate them.

**Effort** (decided). Active minutes (prepping or cooking; waiting excluded)
summed over new batches:

  effort = Σ new batches `active_min` − salvage, normalized by 210 min

- Value function: identity for now. Later, edge effects as extra convex
  terms sharing effort's single weight: a global one (a heavy week hurts
  more) and a per-session one (fatigue in a long session). Each is zero in
  the normal range (a hinge above a threshold), so adding it doesn't shift
  the fitted weight. Until then the per-session cap is a rule.

- `active_min` is a new recipe front-matter field; until a recipe has one,
  it counts 20 minutes.
- Made-fresh items are single-portion batches, so the plain sum covers them.
- Pinned meals, batches already cooked and takeout cost nothing (sunk).
- Session internals (parallel batches sharing work, per-session overhead)
  are ignored for now.
- Anchor: 1 = 210 min, a week of 21 meals (3 a day, snacks ignored) from
  2-meal batches of 20 minutes each (10.5 batches). Realistic batches of 3-6
  portions should score about 0.3-0.6.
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

**Variety.** Not yet defined. A linear measure (a count of repeats or of
missing distinct dishes, possibly piecewise-linear) with a linear value
function, so it gives way first under stress. Not Simpson's Σ pᵢ², which is
quadratic and would rank variety above effort. Open:
- what is counted: how many distinct dishes, how close repeats sit;
- long-term variety (dishes never coming up): coverage, spread or mix.
  Decide whether it is a rule (coverage) or part of this measure (spread,
  mix). Rejected so far: long-term caps (cheap dishes crowd out expensive
  ones) and aging discounts (mixes concerns, distorts the session
  calendar).
Variety is "higher is better" by nature, so it enters as a shortfall from
the ideal.

**Macros.** Absolute deviation of kcal, protein and carbs from target,
target-normalized. Value function convex (quadratic) so macros are
protected under stress. Open: the measure's scale, per meal (as the
catch-all does now), per day (meals within a day compensate, days summed
linearly) or per week; and whether one disaster day must cost more than
several mild ones (then curvature per day, inside the measure). Targets
live here, inside the measure, never in the weights.

## Step 2: the combined objective

cost = w_effort · v_effort + w_variety · v_variety + w_macros · v_macros

- v_effort and v_variety: identity for now; v_macros: quadratic. Anchored,
  so each weight means "the cost of a reference-bad week on this metric".
- Fitted: three weights, two degrees of freedom. Constrained ≥ 0.
- Solver composition: each measure is an auxiliary variable equal to its
  formula; a quadratic vᵢ of it is a quadratic of a linear expression
  (`_add_quadratic`, tangent cuts, correct because every vᵢ is convex).
  Degree never grows.
- No value tree: variety is one measure, so the fit stays flat and the
  questions are about whole plans.
- Family: may grow later only from a fixed menu of term types the solver
  can represent (edge hinges, a cross term), accepted only when it predicts
  held-out judgments better (fixed folds, deterministic). A family change is
  a versioned event: the corpus is re-scored and flipped judgments reported.
  New *measures* never emerge from the fit; they come by design, prompted
  by judgments the fit keeps getting wrong.

## Step 3: the corpus

- **Binary judgments in domain language**: plan A better than plan B, with
  an optional reason. The regression suite for preferences.
- **Store plans, not metric values**, so a judgment survives any later
  change to a metric formula and is re-featurized.
- **Contradictions are expected.** Judgments enter the fit softly
  (Bradley–Terry / logistic, or soft margin), never as hard cuts in the
  planning solver. Persistent misfits point to moods, mistakes or a missing
  feature.
- **Pairs equal on every tier.** A pair that differs on a rule or a
  computed tier (catch-all use) is already decided and teaches the fit
  nothing; the generator only shows pairs that differ in the three metrics.
- **Few questions, well chosen.** Random pairs are mostly dominated and
  teach nothing. Pairs come from the solver: two plausible coefficient
  settings that give different plans, always including the current
  optimum, so any spurious valley in the fit is shown to you. Order of
  magnitude: 5-10 judgments per weight, fewer with a good prior;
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

- Metric formulas defined once and used by both the solver (CP-SAT
  expressions) and the fitter (Python over stored plans), with a test that
  the two agree on sample plans within a margin well below the typical gap
  between judged pairs.
- Corpus storage: plans plus judgments, versioned with the feature set.
- Fitter: deterministic, convex, with shape constraints and sparsity
  (numpy/scipy is enough at this scale; any new dependency needs your OK).
- Question generator: solver runs at two coefficient settings, no-good cuts
  for diverse Pareto plans.
- Optional menu: a few Pareto points (reference points or ε-bounds) for you
  or the LLM to choose from; what-if explanations on request.
- Existing pieces kept: archetypes, catch-all with computed cost, pins,
  Explain (#217) reporting per-metric misses.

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
