"""Best labs in each field, and the test that keeps it hidden (DESIGN 53, 59).

The user chose to hide it until its data is good. "Good" is this rule, and nothing else decides:

1. A part is *known* for a lab only with the day it was looked up (``checked_facts``). "Looked,
   and there is none" is known; "nobody looked" is not.
2. A field with ``MIN_LABS`` labs or more at home is *ready* when ``READY_SHARE`` of them have
   "active now" (``recent``) and one other part (grants, awards or citations) known.
3. It may be offered when ``OFFER_SHARE`` of those fields are ready,
4. and somebody has then opened the sources of the top three labs in five fields and found no
   wrong one. No code can say that, so ``CHECKED_BY_HAND`` is set by the person who did it.

Task A5 fills ``order`` (percentiles within the field, a missing part in its middle). Until then
``offered`` stays False whatever the counts say, because there is no order to show.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

MIN_LABS = 5
READY_SHARE = 0.6
OFFER_SHARE = 0.8
OTHER_PARTS = ("grants", "awards", "citations")
CHECKED_BY_HAND = False


@dataclass(frozen=True)
class Best:
    """``offered`` False: the sort stands in no menu, view or panel. ``ready`` and ``fields`` are
    the count the Status page says ("0 of 10 fields"); ``order`` maps a field to its lab ids."""

    offered: bool
    ready: int
    fields: int
    order: Mapping[str, tuple[str, ...]]


def lab_known(lab: Mapping[str, Any]) -> bool:
    """Rule 2 for one lab: active now, and one other part, have been looked up."""
    days = lab["checked_facts"]
    return bool(days.get("recent")) and any(days.get(part) for part in OTHER_PARTS)


def ready_fields(payload: Mapping[str, Any]) -> dict[str, bool]:
    """Each field with enough labs at home, and whether enough of them are known. Partners stand
    apart on the page, so their labs do not count for the field."""
    known: dict[str, list[bool]] = {}
    for lab in payload["labs"]:
        if lab["org"] == payload["home"] and lab["field_main"] is not None:
            known.setdefault(lab["field_main"], []).append(lab_known(lab))
    return {
        field: sum(labs) >= READY_SHARE * len(labs)
        for field, labs in known.items()
        if len(labs) >= MIN_LABS
    }


def data_is_good(payload: Mapping[str, Any]) -> bool:
    """Rules 1 to 3. A directory with no field of ``MIN_LABS`` labs has nothing to offer."""
    fields = ready_fields(payload)
    return bool(fields) and sum(fields.values()) >= OFFER_SHARE * len(fields)


def best_in_field(payload: Mapping[str, Any], weights: Mapping[str, Any]) -> Best:
    """The counts for the Status page. ``weights`` (``local/best.toml``) wait for A5."""
    fields = ready_fields(payload)
    order: dict[str, tuple[str, ...]] = {}
    offered = data_is_good(payload) and CHECKED_BY_HAND and bool(order)
    return Best(offered, sum(fields.values()), len(fields), order)
