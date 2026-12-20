"""Turns a CSV export into clean UTC base bars plus a data quality report."""
import csv as csvlib
import io
import re
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from . import market, rust_bridge

PRICE_COLUMNS = ("open", "high", "low", "close")
HEADER_NAMES = {
    "time": ("time", "timestamp", "datetime", "gmt time", "date time"),
    "date": ("date",),
    "open": ("open", "o"),
    "high": ("high", "h"),
    "low": ("low", "l"),
    "close": ("close", "c"),
    "volume": ("volume", "vol", "tickvol", "v"),
}
DATETIME_FORMATS = (
    "%Y.%m.%d %H:%M", "%Y.%m.%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M", "%Y/%m/%d %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M:%S.%f", "%Y%m%d %H%M%S", "%Y%m%d %H:%M:%S",
)
DATE_PATTERN = re.compile(r"^\d{4}[.\-/]?\d{2}[.\-/]?\d{2}$|^\d{2}[./]\d{2}[./]\d{4}$")
OFFSET_PATTERN = re.compile(r"\d{2}:\d{2}.*(Z|[+-]\d{2}:?\d{2})$")
TIME_PATTERN = re.compile(r"^\d{2}:\d{2}(:\d{2})?$|^\d{6}$")


class ImportFailed(ValueError):
    pass


def _sample_rows(head: str, delimiter: str, count: int = 20):
    lines = [line for line in head.splitlines() if line.strip()][:count]
    return [[cell.strip() for cell in row] for row in csvlib.reader(lines, delimiter=delimiter)]


def detect(head: str) -> dict:
    """Guess delimiter, header and column mapping from the first lines of a file."""
    native = rust_bridge.get_native("importer")
    if native is not None:
        try:
            return native.detect_csv(head)
        except ValueError as error:
            raise ImportFailed(str(error)) from error
    first_line = next((line for line in head.splitlines() if line.strip()), "")
    delimiter = max((",", ";", "\t"), key=first_line.count)
    rows = _sample_rows(head, delimiter)
    if not rows:
        raise ImportFailed("File kosong.")
    first = rows[0]
    has_header = not any(_is_number(cell) for cell in first)
    columns = {}
    if has_header:
        names = [cell.strip("<>").strip().lower() for cell in first]
        found = {}
        for key, aliases in HEADER_NAMES.items():
            for index, name in enumerate(names):
                if name in aliases:
                    found[key] = index
                    break
        if "date" in found and "time" in found:
            columns["time"] = [found["date"], found["time"]]
        elif "time" in found or "date" in found:
            columns["time"] = [found.get("time", found.get("date"))]
        for key in PRICE_COLUMNS + ("volume",):
            if key in found:
                columns[key] = found[key]
    else:
        split = len(first) > 1 and bool(DATE_PATTERN.match(first[0])) and bool(TIME_PATTERN.match(first[1]))
        offset = 2 if split else 1
        if len(first) >= offset + 4:
            columns["time"] = [0, 1] if split else [0]
            for position, key in enumerate(PRICE_COLUMNS):
                columns[key] = offset + position
            if len(first) > offset + 4:
                columns["volume"] = offset + 4
    return {"delimiter": delimiter, "has_header": has_header, "columns": columns, "datetime_format": None}


def preview(head: str) -> dict:
    mapping = detect(head)
    return {"mapping": mapping, "rows": _sample_rows(head, mapping["delimiter"], 10)}


def _is_number(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def _line_of(index: int, has_header: bool) -> int:
    return index + 1 + (1 if has_header else 0)


def _parse_times(text: pd.Series, fmt: Optional[str], has_header: bool) -> pd.Series:
    if not fmt:
        sample = text.iloc[0]
        if _is_number(sample) and len(sample.split(".")[0]) >= 9:
            unit = "ms" if float(sample) > 1e11 else "s"
            parsed = pd.to_datetime(pd.to_numeric(text, errors="coerce"), unit=unit, utc=True)
            return _checked(parsed, text, has_header)
        for candidate in DATETIME_FORMATS:
            try:
                datetime.strptime(sample, candidate)
                fmt = candidate
                break
            except ValueError:
                continue
        fmt = fmt or "ISO8601"
    try:
        # Values carrying their own offset are converted to UTC right away (offsets may differ per row).
        parsed = pd.to_datetime(text, format=fmt, errors="coerce", utc=bool(OFFSET_PATTERN.search(text.iloc[0])))
    except ValueError as error:
        raise ImportFailed("Kolom waktu tidak bisa dibaca: %s" % error)
    return _checked(parsed, text, has_header)


def _checked(parsed: pd.Series, original: pd.Series, has_header: bool) -> pd.Series:
    bad = np.flatnonzero(parsed.isna().to_numpy())
    if len(bad):
        raise ImportFailed("Baris %d: waktu tidak bisa dibaca (%r)." % (_line_of(bad[0], has_header), original.iloc[bad[0]]))
    return parsed


def _to_utc_ms(times: pd.Series, timezone: str) -> np.ndarray:
    if times.dt.tz is None:
        shift = pd.Timedelta(0)
        zone = timezone
        if timezone == "NY+7":
            zone, shift = "America/New_York", pd.Timedelta(hours=7)
        try:
            ZoneInfo(zone)
        except Exception:
            raise ImportFailed("Zona waktu tidak dikenal: %s" % timezone)
        # In the repeated hour when summer time ends, the second time a wall clock value appears is winter time.
        times = times - shift
        times = times.dt.tz_localize(zone, ambiguous=(~times.duplicated()).to_numpy(), nonexistent="shift_forward")
    utc = times.dt.tz_convert("UTC").dt.tz_localize(None)
    return utc.to_numpy().astype("datetime64[ms]").astype("int64")


def read(source, mapping: Optional[dict], timezone: str):
    """Return (bars DataFrame sorted by UTC ms `time`, report dict)."""
    native = rust_bridge.get_native("importer")
    if native is not None:
        raw = source.read()
        if isinstance(raw, str):
            raw = raw.encode("utf-8")
        try:
            arrays, report = native.read_csv_bytes(raw, mapping, str(timezone))
        except ValueError as error:
            raise ImportFailed(str(error)) from error
        return pd.DataFrame(arrays, copy=False), report
    head = source.read(65536)
    source.seek(0)
    head = head.decode("utf-8-sig", errors="replace") if isinstance(head, bytes) else head
    mapping = mapping or detect(head)
    columns = mapping.get("columns", {})
    missing = [key for key in ("time",) + PRICE_COLUMNS if columns.get(key) in (None, [], "")]
    if missing:
        raise ImportFailed("Kolom wajib tidak ditemukan: %s." % ", ".join(missing))
    has_header = bool(mapping.get("has_header"))
    time_columns = columns["time"] if isinstance(columns["time"], list) else [columns["time"]]
    try:
        raw = pd.read_csv(source, sep=mapping.get("delimiter", ","), header=None, skiprows=1 if has_header else 0,
                          dtype={index: str for index in time_columns}, encoding="utf-8-sig")
    except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError) as error:
        raise ImportFailed("File CSV tidak bisa dibaca: %s" % error)
    wanted = time_columns + [columns[key] for key in PRICE_COLUMNS]
    if columns.get("volume") is not None:
        wanted.append(columns["volume"])
    if raw.empty or max(wanted) >= raw.shape[1]:
        raise ImportFailed("Kolom wajib tidak ditemukan: file hanya punya %d kolom." % raw.shape[1])

    text = raw[time_columns[0]].astype(str).str.strip()
    for index in time_columns[1:]:
        text = text + " " + raw[index].astype(str).str.strip()
    bars = pd.DataFrame({"time": _to_utc_ms(_parse_times(text, mapping.get("datetime_format"), has_header), timezone)})
    for key in PRICE_COLUMNS + ("volume",):
        if columns.get(key) is None:
            bars[key] = 0.0
            continue
        values = pd.to_numeric(raw[columns[key]], errors="coerce")
        bad = np.flatnonzero(values.isna().to_numpy())
        if len(bad):
            raise ImportFailed("Baris %d: nilai %s bukan angka." % (_line_of(bad[0], has_header), key))
        bars[key] = values.to_numpy(dtype="float64")
    del raw
    return _clean(bars)


def _clean(bars: pd.DataFrame):
    out_of_order = int((np.diff(bars["time"].to_numpy()) < 0).sum())
    o, h, l, c = (bars[key].to_numpy() for key in PRICE_COLUMNS)
    invalid = (h < np.maximum(o, c)) | (l > np.minimum(o, c)) | (l <= 0)
    bars = bars[~invalid].sort_values("time", kind="stable")
    duplicated = bars["time"].duplicated(keep="last")
    bars = bars[~duplicated].reset_index(drop=True)
    if bars.empty:
        raise ImportFailed("Tidak ada baris yang valid di file ini.")

    times = bars["time"].to_numpy()
    steps = np.diff(times)
    base = _base_step(steps)
    gap_at = np.flatnonzero(steps > base)
    largest = gap_at[np.argsort(steps[gap_at])[::-1][:10]]
    report = {
        "duplicates": int(duplicated.sum()),
        "out_of_order": out_of_order,
        "invalid_ohlc": int(invalid.sum()),
        "gaps": int(len(gap_at)),
        "largest_gaps": [{"from": int(times[i]), "to": int(times[i + 1]), "missing": int(steps[i] // base - 1)}
                         for i in largest],
        "base_seconds": base // 1000,
        "dense_from": _dense_from(times, steps, base),
        "market_gaps": market.market_gaps(times, base),
    }
    # Session offset needs intraday bars, bad ticks need M1; nothing is removed, the user decides.
    anomalies = []
    if base <= 3_600_000:
        report["friday_close"] = market.friday_close(times, base)
        report["rollover"] = market.rollover(times, base)
        warning = market.offset_warning(report["friday_close"], report["rollover"])
        if warning:
            anomalies.append(warning)
    if base == 60_000:
        ticks = market.bad_ticks(bars)
        report["bad_ticks"] = len(ticks)
        anomalies.extend(ticks[:market.LIMIT])
    report["anomalies"] = anomalies
    return bars, report


def _base_step(steps) -> int:
    """Smallest bar spacing that really occurs, ignoring a few stray rows in large files."""
    if not len(steps):
        return 60_000
    values, counts = np.unique(steps, return_counts=True)
    common = values[counts >= max(1, len(steps) // 1000)]
    return int(common[0] if len(common) else values[counts.argmax()])


def _dense_from(times, steps, base) -> int:
    """First bar from which data is really at the base resolution (not older, coarser history)."""
    if not len(steps):
        return int(times[0])
    window = min(100, len(steps))
    typical = pd.Series(steps[::-1]).rolling(window, min_periods=1).median().to_numpy()[::-1]
    dense = np.flatnonzero((steps <= 5 * base) & (typical <= 5 * base))
    return int(times[dense[0]]) if len(dense) else int(times[0])
