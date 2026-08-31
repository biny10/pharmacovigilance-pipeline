"""Phase 2: entity resolution from free-text drug names to RxNorm concepts.

Module map, and who writes what:

    normalize.py   YOU   clean a messy surface form into a comparable string
    blocking.py    YOU   cut 118.8M candidate pairs down to something scorable
    scoring.py     YOU   decide whether a mention and a concept are the same drug
    evaluate.py    done  precision / recall / F1 and blocking recall
    mentions.py    done  lift distinct names out of the raw FAERS payloads
    vocabulary.py  done  pull RxNorm concepts from RxNav into Postgres

The three you own are stubs raising NotImplementedError, and their tests are
marked xfail. Implement a function, and its tests flip to XPASS - that is your
progress bar. See PHASE2.md for the suggested order.
"""
