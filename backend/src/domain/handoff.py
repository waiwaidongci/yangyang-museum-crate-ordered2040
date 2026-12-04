"""Prioritize empty transport cases and total their liner stock by thickness."""

from collections import Counter


def plan(records, capacity: int) -> dict:
    released = sorted(
        (row for row in records if not row["review"]),
        key=lambda row: (row["pickup_hours"], -row["expected_liner_tier"], row["id"]),
    )
    items = released[:capacity]
    thickness = Counter(f'{row["recommended_liner_mm"]}mm' for row in items)
    return {
        "capacity_unit": "empty_crate_fitting_slots", "items": items,
        "sets_by_liner_thickness": dict(sorted(thickness.items())),
        "sets_by_depot": dict(sorted(Counter(row["depot"] for row in items).items())),
        "deferred_crate_fits": [row["id"] for row in released[capacity:]],
        "recheck_with_fixture_ids": sorted(row["id"] for row in records if row["review"]),
    }
