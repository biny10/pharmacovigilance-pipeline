# Phase 2 — Entity Resolution

Map 6,005 free-text FAERS drug names onto RxNorm concepts.

Scaffolding, schema, vocabulary ingestion, and the evaluation harness are
done. **You implement three modules.** Their tests are written and currently
`xfail`; making them pass is the work.

```bash
pytest -rx          # lists every unimplemented behavior
```

92 xfails today. That is the to-do list, and it shrinks as you go.

---

## Setup (already run once, re-runnable)

```bash
docker compose up -d postgres
python -m pv_pipeline ingest-rxnorm      # 19,786 concepts from RxNav, ~2 calls
python -m pv_pipeline extract-mentions   # 6,005 distinct names out of the raw layer
```

Neither touches openFDA. The mentions come from payloads Phase 1 already
stored, which is exactly what a raw layer is for.

---

## What you're implementing

| File | Job |
|---|---|
| [`er/normalize.py`](src/pv_pipeline/er/normalize.py) | Clean a surface form into something comparable |
| [`er/blocking.py`](src/pv_pipeline/er/blocking.py) | Cut 118.8M pairs to something scorable |
| [`er/scoring.py`](src/pv_pipeline/er/scoring.py) | Decide whether a mention and a concept are the same drug |

Each function has a docstring specifying its contract, and tests that enforce
it. Read the test file before writing the function — the tests are the spec,
and every case in them is a real string from the data.

### Suggested order

**1. `normalize.py`.** Everything downstream depends on it, and it's the one
with the most judgment in it. Start with `normalize_mention`; leave
`normalize_concept_name` until you've decided whether concepts should be
stripped the same way mentions are. The docstring lays out that question.

**2. `blocking.py`.** `trigrams` first (four lines), then `reduction_ratio`
(one line), then `BlockIndex`. The index is an inverted dictionary — key to
set of rxcuis — built once, queried per mention.

**3. `scoring.py`.** `jaro` is the only genuinely fiddly function here; the
match-window off-by-one is where everyone loses an hour. The reference values
in the tests will tell you immediately whether you have it right.

Then:

```bash
python -m pv_pipeline resolve
```

which runs normalize → block → score → evaluate and prints the numbers.

---

## The numbers to produce

SPEC.md wants these on your resume, so get them from real runs:

- **Blocking reduction ratio** — against the 6,005 × 19,786 = **118,814,330**
  full cross product.
- **Blocking recall** — fraction of true pairs that survived blocking. Report
  it *next to* the reduction ratio, always. A 99.9% reduction with 0.6 recall
  is a bad result wearing a good number, and anyone who does this for a living
  will ask.
- **Precision / recall / F1** — printed by `resolve`.
- **Coverage** — the share of mentions you were willing to link at all.
- **Resolution rate vs. the FDA baseline.** openFDA's own annotation resolves
  **1,648 of 6,005** distinct names (27.4%). That's the number to beat, and
  having a baseline makes your figure mean something.

---

## Ground truth

Two sources, and never conflate them:

**Silver — free, plentiful, imperfect.** openFDA's `rxcui` on 1,648 mentions,
loaded automatically. Good for iterating quickly. But FDA only annotates
surface forms it could tie to a labeled product, so this set is *biased toward
the easy cases* — it systematically excludes the hard ones. A great F1 here is
not a great F1.

**Gold — expensive, small, honest.** Hand-label ~200 pairs sampled from the
4,357 mentions FDA left unmapped. That is where the real difficulty lives, and
where your resolver earns its keep.

```bash
python -m pv_pipeline label            # interactive, resumable, 200 by default
```

Stratified 40/30/30 across frequent, mid, and rare mentions, so the set isn't
swamped by one-off junk. The sample is seeded, so it can be regenerated and
audited. Progress saves after every label; `q` quits, and re-running picks up
where you left off. `--no-suggest` labels blind.

**Do this before you run `resolve`.** Labels created after you have seen your
resolver's output drift toward agreeing with it, and you will not notice it
happening. Labeling first is what makes the number mean something.

Suggestions come from RxNav's `approximateTerm` — a *different* matcher than
the one you are building, so it is a legitimate aid. But you are the labeler.
Accepting its answer uncritically turns your gold set into a measurement of
how well you imitate RxNav.

What the first sample actually looks like:

| Mention | RxNav suggests | The judgment |
|---|---|---|
| `TAMOXIFEN` | tamoxifen | Trivial. FDA simply never annotated it. |
| `WELCHOL` | Welchol | Easy brand match. |
| `FLIXONASE` | Flonase (8.4) | International vs. US brand for the same steroid. Is Flonase the right label, or the ingredient fluticasone? Your call, and worth a note. |
| `URSOFALK` | *nothing* | European brand for ursodiol. |
| `BESACOLIN` | *nothing* | Japanese brand for bethanechol. |

The tail is dominated by **non-US brand names** — the same pattern as TAHOR
and ZARATOR. This is the finding that makes Phase 2 interesting: the residue
FDA could not resolve is largely foreign brands, which no string metric can
reach. Deciding what to do about that (a brand synonym source? accept the
ceiling and report it?) is a real engineering judgment, and describing it well
is worth more than a slightly higher F1.

Report both numbers separately. "F1 0.94 on silver, 0.71 on hand-labeled hard
cases" is a far more credible claim than a single unqualified figure, and it
is the kind of distinction that makes an interviewer trust the rest of what
you say.

---

## Things worth knowing before you start

**Some pairs are unlearnable from the string.** `TAHOR` and `ZARATOR` are
French and Nordic brand names for atorvastatin. No character or token metric
will ever connect them — the information simply isn't in the string. The only
link is the parenthetical, which is why `normalize` keeps parentheticals in
their own field. When you report errors, separate *wrong* from *impossible*.

**Normalize both sides identically.** Comparing a stripped mention against an
unstripped concept name is the most common bug in this kind of code, and it
shows up as mysteriously low scores rather than as an error.

**Abstention is a feature.** A mention you refuse to link is a countable gap
you can improve. A confidently wrong RxCUI silently corrupts every PRR and ROR
you compute in Phase 4. The threshold exists so you can choose.

**Look at the mistakes, not just the metric.** `evaluate.confusion_examples`
buckets errors into wrong-link, missed, and spurious. Read them every time the
number moves — the aggregate tells you how you're doing, the examples tell you
what to fix.

**Ship before you optimize.** A hand-tuned weighted sum you can explain beats
a classifier you can't. Get an end-to-end number first, then improve it. The
logistic regression SPEC.md suggests is Phase 2.5, and it needs a baseline to
have beaten.

---

## Useful queries

```sql
-- The unmapped tail: what FDA could not resolve, by frequency
SELECT raw_text, occurrences FROM er.mention
 WHERE fda_rxcui IS NULL ORDER BY occurrences DESC LIMIT 50;

-- How normalization is collapsing surface forms
SELECT normalized_text, count(*) AS surface_forms, sum(occurrences) AS mentions
  FROM er.mention WHERE normalized_text IS NOT NULL
 GROUP BY 1 HAVING count(*) > 1 ORDER BY 2 DESC LIMIT 30;

-- Where your resolver disagrees with FDA
SELECT m.raw_text, m.fda_rxcui, x.rxcui AS mine, round(x.score::numeric, 3)
  FROM er.mention m JOIN er.match x USING (mention_id)
 WHERE m.fda_rxcui IS NOT NULL AND x.rxcui IS DISTINCT FROM m.fda_rxcui
 ORDER BY x.score DESC LIMIT 30;

-- Cross-check your trigrams against Postgres
SELECT show_trgm('atorvastatin');
```
