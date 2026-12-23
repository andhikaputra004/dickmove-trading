//! Single source of truth for instrument specs and quote -> account currency conversion.
//! Mirrors `server/app/instruments.py` with fail-closed semantics.

pub const LOT_STEP: f64 = 0.01;
pub const FX_CONTRACT_SIZE: f64 = 100_000.0;

pub const CURRENCIES: &[&str] = &[
    "USD", "EUR", "GBP", "JPY", "CHF", "AUD", "NZD", "CAD", "SEK", "NOK", "DKK",
    "SGD", "HKD", "MXN", "ZAR", "TRY", "PLN", "CZK", "HUF", "CNH", "CNY",
];

#[derive(Debug, Clone, PartialEq)]
pub struct Instrument {
    pub symbol: String,
    pub base_ccy: String,
    pub quote_ccy: String,
    pub pip_size: f64,
    pub contract_size: f64,
    pub lot_step: f64,
}

fn is_currency(code: &str) -> bool {
    CURRENCIES.contains(&code)
}

fn metal_spec(code: &str) -> Option<(f64, f64)> {
    match code {
        "XAU" => Some((0.10, 100.0)),
        "XAG" => Some((0.01, 5_000.0)),
        _ => None,
    }
}

/// `(base, quote)` of a six-letter pair, or `None` when not a known FX/metal pair.
pub fn parse_pair(symbol: &str) -> Option<(String, String)> {
    let cleaned: String = symbol
        .trim()
        .to_ascii_uppercase()
        .chars()
        .filter(|&c| c != '/' && c != '_')
        .collect();
    if cleaned.len() != 6 || !cleaned.is_ascii() {
        return None;
    }
    let base = &cleaned[0..3];
    let quote = &cleaned[3..6];
    if (is_currency(base) || metal_spec(base).is_some()) && is_currency(quote) && base != quote {
        Some((base.to_string(), quote.to_string()))
    } else {
        None
    }
}

pub fn spec_for(symbol: &str) -> Option<Instrument> {
    let (base, quote) = parse_pair(symbol)?;
    let full = format!("{base}{quote}");
    if let Some((pip_size, contract_size)) = metal_spec(&base) {
        return Some(Instrument {
            symbol: full,
            base_ccy: base,
            quote_ccy: quote,
            pip_size,
            contract_size,
            lot_step: LOT_STEP,
        });
    }
    let pip_size = if quote == "JPY" { 0.01 } else { 0.0001 };
    Some(Instrument {
        symbol: full,
        base_ccy: base,
        quote_ccy: quote,
        pip_size,
        contract_size: FX_CONTRACT_SIZE,
        lot_step: LOT_STEP,
    })
}

pub fn pip_size(symbol: &str) -> Option<f64> {
    spec_for(symbol).map(|s| s.pip_size)
}

pub fn contract_size(symbol: &str) -> Option<f64> {
    spec_for(symbol).map(|s| s.contract_size)
}

/// Optional historical FX conversion series: `(pair_name, sorted_utc_ms_times, close_prices)`.
pub struct FxSeries<'a> {
    pub pair: &'a str,
    pub times: &'a [i64],
    pub closes: &'a [f64],
}

/// Account currency per one unit of the quote currency of `symbol`.
/// Fails closed for crosses without `fx_rate` or `fx_series`.
pub fn quote_to_account_rate(
    symbol: &str,
    account_ccy: &str,
    price: Option<f64>,
    time: Option<i64>,
    fx_rate: Option<f64>,
    fx_series: Option<&FxSeries<'_>>,
) -> Result<f64, String> {
    let Some((base, quote)) = parse_pair(symbol) else {
        // not a known pair: an explicit rate is honoured, otherwise the legacy "already in account units"
        return Ok(fx_rate.filter(|&r| r != 0.0).unwrap_or(1.0));
    };
    let account = account_ccy.to_ascii_uppercase();
    if quote == account {
        return Ok(1.0);
    }
    if let Some(rate) = fx_rate {
        if rate != 0.0 {
            return Ok(rate);
        }
    }
    if base == account {
        match price {
            Some(p) if p > 0.0 => return Ok(1.0 / p),
            _ => {
                return Err(format!(
                    "Harga {symbol} tidak valid untuk konversi ke {account}."
                ));
            }
        }
    }
    if let Some(series) = fx_series {
        let link: String = series
            .pair
            .to_ascii_uppercase()
            .chars()
            .filter(|&c| c != '/')
            .collect();
        let direct = format!("{quote}{account}");
        let inverse = format!("{account}{quote}");
        if link != direct && link != inverse {
            return Err(format!(
                "Seri kurs {link} tidak menghubungkan {quote} ke {account}."
            ));
        }
        if series.times.is_empty() || series.closes.is_empty() {
            return Err(format!("Seri kurs {link} berisi harga <= 0."));
        }
        let idx = match time {
            None => series.times.len() - 1,
            Some(t) => {
                let pos = series.times.partition_point(|&x| x <= t);
                if pos == 0 { 0 } else { pos - 1 }
            }
        };
        let value = series.closes[idx];
        if !(value > 0.0) {
            return Err(format!("Seri kurs {link} berisi harga <= 0."));
        }
        return Ok(if link == direct { value } else { 1.0 / value });
    }
    Err(format!(
        "{symbol} pada akun {account} butuh kurs {quote}/{account}: isi config fx_rate atau sediakan seri kurs; tanpa itu PnL akan salah skala."
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_pairs_and_metals() {
        assert_eq!(parse_pair("EUR/USD"), Some(("EUR".into(), "USD".into())));
        assert_eq!(parse_pair("xau_usd"), Some(("XAU".into(), "USD".into())));
        assert_eq!(parse_pair("BTCUSD"), None);
        assert_eq!(parse_pair("USDUSD"), None);
        assert_eq!(pip_size("USDJPY"), Some(0.01));
        assert_eq!(pip_size("EURUSD"), Some(0.0001));
        assert_eq!(contract_size("XAUUSD"), Some(100.0));
        assert_eq!(contract_size("XAGUSD"), Some(5000.0));
    }

    #[test]
    fn quote_conversion_rules_and_fail_closed() {
        assert_eq!(
            quote_to_account_rate("EURUSD", "USD", Some(1.1), None, None, None).unwrap(),
            1.0
        );
        assert!(
            (quote_to_account_rate("USDJPY", "USD", Some(150.0), None, None, None).unwrap()
                - 1.0 / 150.0)
                .abs()
                < 1e-15
        );
        assert!(quote_to_account_rate("GBPJPY", "USD", Some(190.0), None, None, None).is_err());
        let times = [1000_i64, 2000, 3000];
        let closes = [140.0_f64, 150.0, 160.0];
        let series = FxSeries {
            pair: "USD/JPY",
            times: &times,
            closes: &closes,
        };
        let rate =
            quote_to_account_rate("GBPJPY", "USD", Some(190.0), Some(2500), Some(0.0), Some(&series))
                .unwrap();
        assert!((rate - 1.0 / 150.0).abs() < 1e-15);
    }
}
