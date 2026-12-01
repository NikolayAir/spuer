from dataclasses import dataclass
from enum import StrEnum

import pandas as pd

from .inputs import GROUP_FIELDS, GroupKey, Inputs, Position


class Outcome(StrEnum):
    MATCHED = "matched"
    DIFFERENCE = "difference"
    MISSING_TOTAL = "missing_total"
    MISSING_DETAIL = "missing_detail"


@dataclass(frozen=True, slots=True)
class Group:
    key: GroupKey
    status: Outcome
    calculated_minor: int | None
    reported_minor: int | None
    positions: tuple[Position, ...]
    reported_line: int | None

    @property
    def difference_minor(self) -> int | None:
        if self.calculated_minor is None or self.reported_minor is None:
            return None
        return self.calculated_minor - self.reported_minor


def reconcile(inputs: Inputs) -> list[Group]:
    keys = list(GROUP_FIELDS)
    positions = pd.DataFrame(
        ((*row.key, row.value_minor, row) for row in inputs.positions),
        columns=[*keys, "calculated_minor", "position"],
    )
    # Keep exact integers when the outer join adds missing values.
    positions["calculated_minor"] = positions["calculated_minor"].astype("Int64")
    calculated = positions.groupby(keys, as_index=False, sort=False).agg(
        calculated_minor=("calculated_minor", "sum"),
        positions=("position", list),
    )
    reported = pd.DataFrame(
        ((*row.key, row.value_minor, row.line) for row in inputs.reported_totals),
        columns=[*keys, "reported_minor", "reported_line"],
    ).astype({"reported_minor": "Int64", "reported_line": "Int64"})
    compared = calculated.merge(
        reported,
        on=keys,
        how="outer",
        validate="one_to_one",
        indicator="origin",
        sort=True,
    )

    groups = []
    for row in compared.itertuples(index=False):
        key = (row.fund_id, row.as_of, row.currency)
        if row.origin == "left_only":
            group = Group(
                key,
                Outcome.MISSING_TOTAL,
                int(row.calculated_minor),
                None,
                tuple(row.positions),
                None,
            )
        elif row.origin == "right_only":
            group = Group(
                key,
                Outcome.MISSING_DETAIL,
                None,
                int(row.reported_minor),
                (),
                int(row.reported_line),
            )
        else:
            status = (
                Outcome.MATCHED
                if row.calculated_minor == row.reported_minor
                else Outcome.DIFFERENCE
            )
            group = Group(
                key,
                status,
                int(row.calculated_minor),
                int(row.reported_minor),
                tuple(row.positions),
                int(row.reported_line),
            )
        groups.append(group)
    return groups
