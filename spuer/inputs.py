import csv
import hashlib
import re
from codecs import BOM_UTF8
from dataclasses import dataclass
from datetime import date
from io import StringIO
from pathlib import Path

GROUP_FIELDS = ("fund_id", "as_of", "currency")
POSITION_COLUMNS = (*GROUP_FIELDS, "position_id", "market_value")
REPORTED_COLUMNS = (*GROUP_FIELDS, "reported_total")
CURRENCIES = frozenset({"EUR", "GBP", "USD"})
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_ROWS = 100_000
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
AMOUNT = re.compile(r"-?(?:0|[1-9][0-9]{0,9})\.[0-9]{2}")

type GroupKey = tuple[str, str, str]


class InputError(ValueError):
    """A file could not be read or did not meet the input contract."""


@dataclass(frozen=True, slots=True)
class Position:
    key: GroupKey
    position_id: str
    value_minor: int
    line: int


@dataclass(frozen=True, slots=True)
class ReportedTotal:
    key: GroupKey
    value_minor: int
    line: int


@dataclass(frozen=True, slots=True)
class Inputs:
    positions: tuple[Position, ...]
    reported_totals: tuple[ReportedTotal, ...]
    positions_sha256: str
    reported_totals_sha256: str


def _read_csv(
    path: Path, columns: tuple[str, ...]
) -> tuple[str, list[tuple[int, list[str]]]]:
    try:
        with path.open("rb") as source:
            data = source.read(MAX_FILE_BYTES + 1)
    except OSError as exc:
        raise InputError(f"{path}: {exc.strerror or exc}") from exc
    if len(data) > MAX_FILE_BYTES:
        raise InputError(f"{path}: file exceeds {MAX_FILE_BYTES} bytes")
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        prefix_size = len(BOM_UTF8) if data.startswith(BOM_UTF8) else 0
        byte = exc.start + prefix_size + 1
        raise InputError(f"{path}: invalid UTF-8 at byte {byte}") from exc

    reader = csv.reader(StringIO(content, newline=""), strict=True)
    rows = []
    start_line = 1
    try:
        if next(reader, None) != list(columns):
            raise InputError(f"{path}:1: expected header {','.join(columns)}")
        start_line = reader.line_num + 1
        for values in reader:
            if len(values) != len(columns):
                raise InputError(f"{path}:{start_line}: expected {len(columns)} fields")
            if len(rows) == MAX_ROWS:
                raise InputError(
                    f"{path}:{start_line}: file exceeds {MAX_ROWS} data rows"
                )
            rows.append((start_line, values))
            start_line = reader.line_num + 1
    except csv.Error as exc:
        raise InputError(f"{path}:{start_line}: invalid CSV ({exc})") from exc
    return hashlib.sha256(data).hexdigest(), rows


def _validate_id(value: str, field: str, location: str) -> None:
    if not IDENTIFIER.fullmatch(value):
        raise InputError(f"{location}: invalid {field}")


def _group_key(values: list[str], location: str) -> GroupKey:
    fund_id, as_of, currency = values[:3]
    _validate_id(fund_id, "fund_id", location)
    try:
        parsed_date = date.fromisoformat(as_of)
    except ValueError as exc:
        raise InputError(
            f"{location}: as_of must be a date in YYYY-MM-DD format"
        ) from exc
    if parsed_date.isoformat() != as_of:
        raise InputError(f"{location}: as_of must be a date in YYYY-MM-DD format")
    if currency not in CURRENCIES:
        raise InputError(f"{location}: currency must be EUR, GBP or USD")
    return fund_id, as_of, currency


def _minor_units(value: str, field: str, location: str) -> int:
    if not AMOUNT.fullmatch(value):
        raise InputError(
            f"{location}: {field} must have one to ten whole digits without leading "
            "zeros and exactly two decimal places. A minus sign is optional."
        )
    return int(value.replace(".", ""))


def read_inputs(positions_path: Path, totals_path: Path) -> Inputs:
    positions_hash, position_rows = _read_csv(positions_path, POSITION_COLUMNS)
    totals_hash, total_rows = _read_csv(totals_path, REPORTED_COLUMNS)
    if not position_rows and not total_rows:
        raise InputError("The two input files contain no data rows")

    positions = []
    position_keys = {}
    for line, values in position_rows:
        location = f"{positions_path}:{line}"
        key = _group_key(values, location)
        position_id, value = values[3:]
        _validate_id(position_id, "position_id", location)
        identity = (key[0], key[1], position_id)
        if identity in position_keys:
            raise InputError(
                f"{location}: duplicate position {position_id} for this fund and date "
                f"(first on line {position_keys[identity]})"
            )
        position_keys[identity] = line
        positions.append(
            Position(
                key, position_id, _minor_units(value, "market_value", location), line
            )
        )

    totals = []
    total_keys = {}
    for line, values in total_rows:
        location = f"{totals_path}:{line}"
        key = _group_key(values, location)
        if key in total_keys:
            raise InputError(
                f"{location}: duplicate reported total for this fund, date and currency "
                f"(first on line {total_keys[key]})"
            )
        total_keys[key] = line
        totals.append(
            ReportedTotal(
                key, _minor_units(values[3], "reported_total", location), line
            )
        )
    return Inputs(tuple(positions), tuple(totals), positions_hash, totals_hash)
