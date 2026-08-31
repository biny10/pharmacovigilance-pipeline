"""Upstream API clients. Each yields raw pages; none of them transform."""

from .clinicaltrials import ClinicalTrialsClient
from .openfda import OpenFdaClient, Page

__all__ = ["ClinicalTrialsClient", "OpenFdaClient", "Page"]
