"""RxNav / RxNorm vocabulary client.

Endpoint: https://rxnav.nlm.nih.gov/REST/

RxNorm is the NIH's canonical drug vocabulary and the resolution target for
Phase 2. No API key, no pagination - ``allconcepts`` returns an entire term
type in one response, so the whole working vocabulary is two calls:

    IN  (ingredient)  ~14,700 concepts
    BN  (brand name)   ~5,100 concepts

Term types worth knowing:

* ``IN``  - ingredient, e.g. "atorvastatin"
* ``PIN`` - precise ingredient, e.g. "atorvastatin calcium" (the salt form)
* ``BN``  - brand name, e.g. "Lipitor"

``PIN`` is available too and is tempting, because FAERS is full of salt forms.
Adding it is a one-line change - but think about what it does to your scoring
before you do: "atorvastatin calcium" then matches a PIN exactly *and* an IN
approximately, and you have to decide which answer you actually want.

There is also a ``/approximateTerm`` endpoint that does fuzzy matching
server-side. Deliberately not used for resolution: building the matcher is the
point of Phase 2. It is fair game for generating labels to check yourself
against, as long as you say that is what you did.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

from ..http import HttpClient

log = logging.getLogger(__name__)

BASE_URL = "https://rxnav.nlm.nih.gov/REST"
DEFAULT_TERM_TYPES = ("IN", "BN")


class RxNormClient:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    def iter_concepts(
        self, term_types: tuple[str, ...] = DEFAULT_TERM_TYPES
    ) -> Iterator[tuple[str, list[dict[str, Any]]]]:
        """Yield ``(tty, concepts)`` for each requested term type.

        One request per term type; the response is the complete set.
        """
        for tty in term_types:
            body = self.http.get_json(f"{BASE_URL}/allconcepts.json", {"tty": tty})
            concepts = ((body or {}).get("minConceptGroup") or {}).get("minConcept") or []
            log.info("rxnorm tty=%s concepts=%d", tty, len(concepts))
            yield tty, concepts


def extract_concept(record: dict[str, Any]) -> tuple[str, str] | None:
    """Pull ``(rxcui, name)`` out of a minConcept entry."""
    rxcui = record.get("rxcui")
    name = record.get("name")
    if not rxcui or not name:
        return None
    return str(rxcui), str(name)
