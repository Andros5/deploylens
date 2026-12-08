"""The rule catalog. Each rule is documented in docs/rules.md."""

from __future__ import annotations

from deploylens.analysis.rules.base import Rule, RuleContext, Thresholds
from deploylens.analysis.rules.hygiene import dl004_redundant_prefix, dl005_unused_index
from deploylens.analysis.rules.indexing import (
    dl001_collection_scan,
    dl002_inefficient_index,
    dl003_in_memory_sort,
    dl007_unindexed_lookup,
)
from deploylens.analysis.rules.queries import dl006_regex
from deploylens.analysis.rules.schema import (
    dl008_unbounded_array,
    dl009_oversized_documents,
    dl010_monotonic_hotspot,
)

RULES: dict[str, Rule] = {
    "DL001": dl001_collection_scan,
    "DL002": dl002_inefficient_index,
    "DL003": dl003_in_memory_sort,
    "DL004": dl004_redundant_prefix,
    "DL005": dl005_unused_index,
    "DL006": dl006_regex,
    "DL007": dl007_unindexed_lookup,
    "DL008": dl008_unbounded_array,
    "DL009": dl009_oversized_documents,
    "DL010": dl010_monotonic_hotspot,
}

__all__ = ["RULES", "Rule", "RuleContext", "Thresholds"]
