"""Surface-form normalization.  >>> YOURS TO IMPLEMENT <<<

The problem, drawn from the actual data:

    ATORVASTATIN                        plain ingredient
    ATORVASTATIN CALCIUM                salt form
    ATORVASTATIN CALCIUM.               trailing punctuation
    ATORVASTATIN CALCIUM TABLETS        dosage form attached
    ATORVASTATIN (ATORVASTATIN)         parenthetical restatement
    LIPITOR (ATORVASTATIN)              brand, with generic in parentheses
    PROMETRIUM         /00110701/       embedded junk code
    ATORVASTATINE                       variant spelling

Sixteen surface forms for one ingredient. Your job is to reduce the noise that
is mechanical - punctuation, salts, dosage forms, codes - so that the scorer
only has to deal with the noise that is genuinely linguistic.

Two design points worth thinking about before you start.

**Do not throw the parentheticals away.** "LIPITOR (ATORVASTATIN)" carries its
own answer. So does "TAHOR (ATORVASTATIN CALCIUM)" - a French brand name that
no string metric on earth will match to "atorvastatin" on its own. Keep them
in a separate field and let the scorer use them as a second chance.

**Stripping can go too far.** "CALCIUM" appears 95 times as a mention in its
own right, and "POTASSIUM" 67 times - people really do report taking calcium.
A rule that strips salt words unconditionally turns those into empty strings.
The guard is specified in the tests.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Salt and hydrate forms. FAERS is full of these and they almost never change
# which drug is meant. Extend freely - this list is a starting point, not a
# closed set, and widening it is a legitimate part of the work.
SALT_TOKENS: frozenset[str] = frozenset(
    {
        "hydrochloride", "hcl", "sodium", "potassium", "calcium", "magnesium",
        "sulfate", "sulphate", "tartrate", "bitartrate", "maleate", "succinate",
        "besylate", "mesylate", "citrate", "acetate", "phosphate", "fumarate",
        "bromide", "chloride", "nitrate", "carbonate", "gluconate", "lactate",
        "malate", "pamoate", "tosylate", "xinafoate", "propionate", "valerate",
        "oxide", "hydrate", "trihydrate", "dihydrate", "monohydrate", "hydrobromide",
    }
)

# Dosage forms and release qualifiers.
DOSAGE_TOKENS: frozenset[str] = frozenset(
    {
        "tablet", "tablets", "capsule", "capsules", "injection", "injectable",
        "solution", "suspension", "cream", "ointment", "gel", "patch", "spray",
        "inhaler", "syrup", "drops", "powder", "lotion", "suppository",
        "er", "xr", "sr", "cr", "la", "xl", "odt",
        "extended", "controlled", "delayed", "immediate", "release",
        "oral", "topical", "intravenous", "iv", "film", "coated",
    }
)

# Placeholder text that carries no information.
NULL_TOKENS: frozenset[str] = frozenset({"unknown", "unspecified", "nos", "unk"})

# FAERS embeds product codes like  /00110701/  in the middle of names.
JUNK_CODE_RE = re.compile(r"/\s*\d{4,}\s*/")

# Anything parenthesised. Note that nesting occurs in the wild - see the tests.
PARENTHETICAL_RE = re.compile(r"\(([^()]*)\)")


@dataclass(frozen=True)
class NormalizedMention:
    """The result of normalizing one surface form.

    text
        The cleaned primary name: lowercase, single-spaced, with junk codes,
        parentheticals, salts, and dosage forms removed. This is what gets
        compared against RxNorm concept names.
    tokens
        ``text`` split on whitespace. Convenience for token-based scoring.
    parentheticals
        Contents of any parentheses, cleaned the same way, in the order they
        appeared. These are second-chance match targets, not noise.
    dropped
        Every token removed as a salt, dosage form, or null token, so a
        decision can be explained later. Order does not matter.
    """

    text: str
    tokens: tuple[str, ...]
    parentheticals: tuple[str, ...]
    dropped: tuple[str, ...]

    @property
    def is_empty(self) -> bool:
        return not self.text


def normalize_mention(raw: str | None) -> NormalizedMention:
    """Normalize one free-text drug mention.

    The tests in ``tests/test_normalize.py`` are the specification; read them
    first. In summary, in roughly this order:

    1. Handle ``None`` and blank input by returning an empty result.
    2. Lowercase, and collapse all whitespace runs to a single space.
    3. Remove junk product codes (:data:`JUNK_CODE_RE`).
    4. Extract parenthetical contents into ``parentheticals`` and remove them
       from the main text. Normalize each the same way you normalize the rest.
    5. Strip punctuation from the edges of tokens (``.``, ``,``, ``?``, ``;``,
       ``:``, ``-`` when trailing).
    6. Split into tokens on whitespace and on ``/`` and ``\\`` - combination
       products are written both ways.
    7. Drop null tokens (:data:`NULL_TOKENS`) unconditionally - they carry no
       information, so "UNKNOWN" is allowed to normalize to the empty string.
    8. Drop salt and dosage tokens, recording them in ``dropped``.
       **Guard: if this would leave nothing, keep the tokens and record
       nothing as dropped.** "CALCIUM" must normalize to "calcium", because
       people really do report taking calcium.
    9. Join the survivors with single spaces.

    A parenthetical that normalizes to the empty string is omitted rather than
    stored as ``""``.

    Returning :class:`NormalizedMention` rather than a bare string is
    deliberate: the parentheticals and the dropped tokens are both useful to
    the scorer, and throwing them away here cannot be undone later.
    """
    raise NotImplementedError("Phase 2: implement normalize_mention")


def normalize_concept_name(raw: str | None) -> str:
    """Normalize an RxNorm concept name for comparison against mentions.

    Both sides of a comparison must be normalized the same way or the scores
    are meaningless - that is the single most common bug in this kind of code.
    The obvious implementation is ``normalize_mention(raw).text``, and if that
    is right, say so here and move on.

    It may not be entirely right. RxNorm ingredient names are already clean and
    lowercase, but precise-ingredient names carry real salt information
    ("atorvastatin calcium" is a distinct concept from "atorvastatin"), so
    stripping salts from the *concept* side can collapse two concepts you
    wanted to tell apart. Decide, and leave a comment saying which you chose.
    """
    raise NotImplementedError("Phase 2: implement normalize_concept_name")
