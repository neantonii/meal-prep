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

## Step 1: three metric formulas

Each metric is a **cost** (lower is better), **convex** in the decision
variables, and **normalized to fixed anchors**:

  V_norm = (V − V_ideal) / (V_bad − V_ideal)

- 0 = ideal; 1 = a reference bad week, the kind you'd complain about but
  plausible. These are anchors, not bounds: a week twice as bad scores 2.
  Never min-max per solve, never clip or squash; those flatten exactly the
  large deviations a quadratic is meant to punish.
- Anchors keep coefficients comparable across metrics (so priors and
  sparsity are fair) and stable across re-fits (the value-tree range
  effect).
- The internal shape of each formula (how meal misses combine, how repeats
  combine) is a design choice the fitter can't change. That is where the
  careful design goes.

**Effort** (decided). Active minutes (prepping or cooking; waiting excluded)
summed over new batches:

  effort = Σ new batches `active_min` − salvage, normalized by 210 min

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

**Variety.** The one metric not yet defined, and possibly two numbers (the
value tree below). Candidates:
- composition: how many dishes and how evenly portions spread. These
  measures are collinear, so collapse them into one index. Simpson's
  Σ pᵢ² is quadratic and separable, which our machinery already handles.
  Hill numbers give the theory (effective number of dishes).
- timing: how close repeats sit; largely independent of composition.
- long-term variety (dishes never coming up): coverage, spread or mix.
  Decide whether it is a rule (coverage) or part of this metric (spread,
  mix) before the corpus, because it decides the metric's shape. Rejected
  so far: long-term caps (cheap dishes crowd out expensive ones) and aging
  discounts (mixes concerns, distorts the session calendar).
Variety is "higher is better" by nature, so it enters as a shortfall from
the ideal.

**Macros.** Target-normalized squared deviation of kcal, protein and carbs,
summed. Open: per meal (as the catch-all does now), per day (breakfast and
dinner balance each other), or per week. Targets live here, inside the
metric, never at the top level.

**Value tree.** If a metric has independent sub-dimensions (variety:
composition and timing), it gets its own small fitted model, asked narrow
questions ("same effort and macros: which variety is better?"). Two small
models cost less of your time than one big one: parameters add instead of
multiplying through cross terms, questions vary fewer things, and adding a
leaf refits only its parent. Valid when preferential independence holds
(the internal trade-off doesn't depend on siblings); test by asking the
same question at two effort levels.

## Step 2: the combined objective

Top level, per metric: a·V + b·V² on the normalized value.

- Fitted: 3 coefficients if linear, 6 with quadratic terms. Only ratios
  decide the plan, so 2 or 5 degrees of freedom.
- Shape constraints, linear in (a, b), so the fit stays convex:
  a quadratic coefficient ≥ 0 and the function non-decreasing from 0
  ("worse is never better"). Needed because a convex non-decreasing function
  of a convex metric is convex, and our quadratic is enforced by tangent
  cuts that are only correct for convex functions.
- Sparsity prior leaning linear: a quadratic over an already-quadratic
  metric is quartic in the deviations and harsh on extremes.
- Solver composition: each metric is an auxiliary variable equal to its
  formula, so the top-level quadratic is again a quadratic of a linear
  expression (`_add_quadratic`). Degree never grows.
- Family: start from this hand-crafted family. It may grow later only from
  a fixed menu of term types the solver can represent (cross terms
  included), activated by sparsity and accepted only when it predicts
  held-out judgments better (fixed folds, deterministic). A family change is
  a versioned event: the corpus is re-scored and flipped judgments reported.
  New *features* never emerge from the fit; they come by design, prompted by
  judgments the fit keeps getting wrong.

## Step 3: the corpus

- **Binary judgments in domain language**: plan A better than plan B, with
  an optional reason. The regression suite for preferences.
- **Store plans, not metric values**, so a judgment survives any later
  change to a metric formula and is re-featurized.
- **Contradictions are expected.** Judgments enter the fit softly
  (Bradley–Terry / logistic, or soft margin), never as hard cuts in the
  planning solver. Persistent misfits point to moods, mistakes or a missing
  feature.
- **Few questions, well chosen.** Random pairs are mostly dominated and
  teach nothing. Pairs come from the solver: two plausible coefficient
  settings that give different plans, always including the current
  optimum, so any spurious valley in the fit is shown to you. Order of
  magnitude: 20-40 judgments for 4-5 criteria, fewer with a good prior;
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
  von Winterfeldt & Edwards (1986).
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
