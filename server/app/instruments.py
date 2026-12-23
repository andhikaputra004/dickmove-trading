"""Single source of truth for instrument specs and the quote -> account currency conversion."""
from dataclasses import dataclass
from typing import Optional

import numpy as np

from . import rust_bridge

LOT_STEP = 0.01
FX_CONTRACT_SIZE = 100_000.0
METALS = {"XAU": {"pip_size": 0.10, "contract_size": 100.0}, "XAG": {"pip_size": 0.01, "contract_size": 5_000.0}}
CURRENCIES = {"USD", "EUR", "GBP", "JPY", "CHF", "AUD", "NZD", "CAD", "SEK", "NOK", "DKK", "SGD", "HKD", "MXN",
              "ZAR", "TRY", "PLN", "CZK", "HUF", "CNH", "CNY"}


class UnsupportedConversion(ValueError):
    """The quote currency cannot be converted to the account currency without an explicit rate."""


@dataclass(frozen=True)
class Instrument:
    symbol: str
    base_ccy: str
    quote_ccy: str
    pip_size: float
    contract_size: float
    lot_step: float = LOT_STEP


def parse_pair(symbol) -> Optional[tuple]:
    """`(base, quote)` of a six letter pair, or None when the symbol is not a known FX/metal pair."""
    native = rust_bridge.get_native("aggregate")
    if native is not None:
        return native.parse_pair(str(symbol or ""))
    text = str(symbol or "").strip().upper().replace("/", "").replace("_", "")
    if len(text) != 6:
        return None
    base, quote = text[:3], text[3:]
    if (base in CURRENCIES or base in METALS) and quote in CURRENCIES and base != quote:
        return base, quote
    return None


def spec_for(symbol) -> Optional[Instrument]:
    pair = parse_pair(symbol)
    if pair is None:
        return None
    base, quote = pair
    if base in METALS:
        return Instrument(base + quote, base, quote, **METALS[base])
    return Instrument(base + quote, base, quote, 0.01 if quote == "JPY" else 0.0001, FX_CONTRACT_SIZE)


def pip_size(symbol) -> Optional[float]:
    spec = spec_for(symbol)
    return spec.pip_size if spec else None


def contract_size(symbol) -> Optional[float]:
    spec = spec_for(symbol)
    return spec.contract_size if spec else None


def quote_to_account_rate(symbol, account_ccy, price=None, time=None, fx_rate=None, fx_series=None) -> float:
    """Account currency per one unit of the quote currency of `symbol`.

    Same currency -> 1. Account currency is the base (USDJPY on a USD account) -> 1 / price. Otherwise (GBPJPY on a USD
    account) an explicit `fx_rate` or an `fx_series` ({"pair", "time", "close"}) is required: this fails closed
    instead of silently treating JPY as dollars. A symbol that is not a known pair takes `fx_rate` when given, else stays unconverted."""
    native = rust_bridge.get_native("aggregate")
    if native is not None:
        fx_pair = fx_times = fx_closes = None
        if fx_series is not None:
            fx_pair = str(fx_series["pair"])
            fx_times = np.ascontiguousarray(fx_series["time"], dtype=np.int64)
            fx_closes = np.ascontiguousarray(fx_series["close"], dtype=np.float64)
        try:
            return float(native.quote_to_account_rate(
                str(symbol or ""), str(account_ccy),
                None if price is None else float(price),
                None if time is None else int(time),
                None if fx_rate is None else float(fx_rate),
                fx_pair, fx_times, fx_closes,
            ))
        except ValueError as error:
            raise UnsupportedConversion(str(error)) from error
    pair = parse_pair(symbol)
    if pair is None:  # not a known pair: an explicit rate is honoured, otherwise the legacy "already in account units"
        return float(fx_rate) if fx_rate else 1.0
    base, quote = pair
    account = str(account_ccy).upper()
    if quote == account:
        return 1.0
    if fx_rate:
        return float(fx_rate)
    if base == account:
        if not price or price <= 0:
            raise UnsupportedConversion("Harga %s tidak valid untuk konversi ke %s." % (symbol, account))
        return 1.0 / float(price)
    if fx_series is not None:
        link = str(fx_series["pair"]).upper().replace("/", "")
        if link not in (quote + account, account + quote):
            raise UnsupportedConversion("Seri kurs %s tidak menghubungkan %s ke %s." % (link, quote, account))
        times, closes = fx_series["time"], fx_series["close"]
        at = len(times) - 1 if time is None else int(times.searchsorted(time, side="right")) - 1
        if at < 0:
            at = 0  # before the first quote of the series: use the first one
        value = float(closes[at])
        if value <= 0:
            raise UnsupportedConversion("Seri kurs %s berisi harga <= 0." % link)
        return value if link == quote + account else 1.0 / value
    raise UnsupportedConversion(
        "%s pada akun %s butuh kurs %s/%s: isi config fx_rate atau sediakan seri kurs; "
        "tanpa itu PnL akan salah skala." % (symbol, account, quote, account))
