//! Fast CSV importer, timestamp/timezone normalizer, OHLC cleaner, and quality report builder.
//! Mirrors `server/app/importer.py`.

use std::collections::{HashMap, HashSet};

use chrono::{DateTime, NaiveDateTime};
use chrono_tz::Tz;

use crate::market::{
    bad_ticks, friday_close, market_gaps, offset_warning, rollover, BadTick, FridayCloseInfo,
    GapRecord, MarketGaps, OffsetWarning, RolloverInfo, LIMIT,
};
use crate::time_tz::{local_ms_to_utc_ms, HOUR_MS, MINUTE_MS};

const DATETIME_FORMATS: &[&str] = &[
    "%Y.%m.%d %H:%M",
    "%Y.%m.%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M:%S.%f",
    "%Y%m%d %H%M%S",
    "%Y%m%d %H:%M:%S",
];

#[derive(Debug, Clone)]
pub struct DetectedMapping {
    pub delimiter: u8,
    pub has_header: bool,
    pub time_cols: Vec<usize>,
    pub open_col: Option<usize>,
    pub high_col: Option<usize>,
    pub low_col: Option<usize>,
    pub close_col: Option<usize>,
    pub volume_col: Option<usize>,
    pub datetime_format: Option<String>,
}

fn is_number(s: &str) -> bool {
    s.trim().parse::<f64>().is_ok()
}

fn is_date_token(s: &str) -> bool {
    let b = s.as_bytes();
    // YYYY.MM.DD / YYYY-MM-DD / YYYY/MM/DD / YYYYMMDD / DD.MM.YYYY / DD/MM/YYYY
    match b.len() {
        8 => b.iter().all(|c| c.is_ascii_digit()),
        10 => {
            let ymd = b[0..4].iter().all(|c| c.is_ascii_digit())
                && matches!(b[4], b'.' | b'-' | b'/')
                && b[5..7].iter().all(|c| c.is_ascii_digit())
                && matches!(b[7], b'.' | b'-' | b'/')
                && b[8..10].iter().all(|c| c.is_ascii_digit());
            let dmy = b[0..2].iter().all(|c| c.is_ascii_digit())
                && matches!(b[2], b'.' | b'/')
                && b[3..5].iter().all(|c| c.is_ascii_digit())
                && matches!(b[5], b'.' | b'/')
                && b[6..10].iter().all(|c| c.is_ascii_digit());
            ymd || dmy
        }
        _ => false,
    }
}

fn is_time_token(s: &str) -> bool {
    let b = s.as_bytes();
    match b.len() {
        5 => {
            b[0..2].iter().all(|c| c.is_ascii_digit())
                && b[2] == b':'
                && b[3..5].iter().all(|c| c.is_ascii_digit())
        }
        6 => b.iter().all(|c| c.is_ascii_digit()),
        8 => {
            b[0..2].iter().all(|c| c.is_ascii_digit())
                && b[2] == b':'
                && b[3..5].iter().all(|c| c.is_ascii_digit())
                && b[5] == b':'
                && b[6..8].iter().all(|c| c.is_ascii_digit())
        }
        _ => false,
    }
}

fn has_offset_suffix(s: &str) -> bool {
    let t = s.trim();
    if !t.contains(':') {
        return false;
    }
    if t.ends_with('Z') || t.ends_with('z') {
        return true;
    }
    let b = t.as_bytes();
    // +HH:MM / -HH:MM
    if b.len() >= 6
        && matches!(b[b.len() - 6], b'+' | b'-')
        && b[b.len() - 5..b.len() - 3].iter().all(|c| c.is_ascii_digit())
        && b[b.len() - 3] == b':'
        && b[b.len() - 2..].iter().all(|c| c.is_ascii_digit())
    {
        return true;
    }
    // +HHMM / -HHMM
    if b.len() >= 5
        && matches!(b[b.len() - 5], b'+' | b'-')
        && b[b.len() - 4..].iter().all(|c| c.is_ascii_digit())
    {
        return true;
    }
    false
}

fn sample_rows(head: &str, delim: u8, max_rows: usize) -> Vec<Vec<String>> {
    let mut out = Vec::new();
    let lines: String = head
        .lines()
        .filter(|l| !l.trim().is_empty())
        .take(max_rows)
        .collect::<Vec<_>>()
        .join("\n");
    if lines.is_empty() {
        return out;
    }
    let mut rdr = csv::ReaderBuilder::new()
        .delimiter(delim)
        .has_headers(false)
        .flexible(true)
        .from_reader(lines.as_bytes());
    for rec in rdr.records().flatten() {
        out.push(rec.iter().map(|c| c.trim().to_string()).collect());
    }
    out
}

pub fn detect(head: &str) -> Result<DetectedMapping, String> {
    let first_line = head.lines().find(|l| !l.trim().is_empty()).unwrap_or("");
    let delim = [b',', b';', b'\t']
        .into_iter()
        .max_by_key(|&d| first_line.bytes().filter(|&b| b == d).count())
        .unwrap_or(b',');
    let rows = sample_rows(head, delim, 20);
    if rows.is_empty() {
        return Err("File kosong.".to_string());
    }
    let first = &rows[0];
    let has_header = !first.iter().any(|c| is_number(c));
    let mut m = DetectedMapping {
        delimiter: delim,
        has_header,
        time_cols: Vec::new(),
        open_col: None,
        high_col: None,
        low_col: None,
        close_col: None,
        volume_col: None,
        datetime_format: None,
    };
    if has_header {
        let names: Vec<String> = first
            .iter()
            .map(|c| c.trim_matches(|ch| ch == '<' || ch == '>').trim().to_ascii_lowercase())
            .collect();
        let find_alias = |aliases: &[&str]| -> Option<usize> {
            names.iter().position(|n| aliases.contains(&n.as_str()))
        };
        let time_idx = find_alias(&["time", "timestamp", "datetime", "gmt time", "date time"]);
        let date_idx = find_alias(&["date"]);
        match (date_idx, time_idx) {
            (Some(d), Some(t)) => m.time_cols = vec![d, t],
            (_, Some(t)) => m.time_cols = vec![t],
            (Some(d), None) => m.time_cols = vec![d],
            (None, None) => {}
        }
        m.open_col = find_alias(&["open", "o"]);
        m.high_col = find_alias(&["high", "h"]);
        m.low_col = find_alias(&["low", "l"]);
        m.close_col = find_alias(&["close", "c"]);
        m.volume_col = find_alias(&["volume", "vol", "tickvol", "v"]);
    } else {
        let split = first.len() > 1 && is_date_token(&first[0]) && is_time_token(&first[1]);
        let offset = if split { 2 } else { 1 };
        if first.len() >= offset + 4 {
            m.time_cols = if split { vec![0, 1] } else { vec![0] };
            m.open_col = Some(offset);
            m.high_col = Some(offset + 1);
            m.low_col = Some(offset + 2);
            m.close_col = Some(offset + 3);
            if first.len() > offset + 4 {
                m.volume_col = Some(offset + 4);
            }
        }
    }
    Ok(m)
}

#[derive(Clone)]
enum TimeParser {
    Numeric { is_ms: bool },
    FormatWithOffset(String),
    FormatNaive(String),
    IsoWithOffset,
    IsoNaive,
}

fn choose_time_parser(sample: &str, explicit_fmt: Option<&str>) -> TimeParser {
    if let Some(fmt) = explicit_fmt {
        if has_offset_suffix(sample) {
            return TimeParser::FormatWithOffset(fmt.to_string());
        }
        return TimeParser::FormatNaive(fmt.to_string());
    }
    if is_number(sample) {
        let int_part = sample.split('.').next().unwrap_or("");
        if int_part.len() >= 9 {
            let val = sample.parse::<f64>().unwrap_or(0.0);
            return TimeParser::Numeric { is_ms: val > 1e11 };
        }
    }
    for &cand in DATETIME_FORMATS {
        if NaiveDateTime::parse_from_str(sample, cand).is_ok() {
            return TimeParser::FormatNaive(cand.to_string());
        }
    }
    if has_offset_suffix(sample) {
        TimeParser::IsoWithOffset
    } else {
        TimeParser::IsoNaive
    }
}

fn parse_one_time(text: &str, parser: &TimeParser) -> Option<(i64, bool)> {
    // Returns (timestamp_ms, already_utc)
    match parser {
        TimeParser::Numeric { is_ms } => {
            let v: f64 = text.parse().ok()?;
            if !v.is_finite() {
                return None;
            }
            let ms = if *is_ms {
                v.round() as i64
            } else {
                (v * 1000.0).round() as i64
            };
            Some((ms, true))
        }
        TimeParser::FormatNaive(fmt) => {
            let dt = NaiveDateTime::parse_from_str(text, fmt).ok()?;
            Some((dt.and_utc().timestamp_millis(), false))
        }
        TimeParser::FormatWithOffset(fmt) => {
            let dt = DateTime::parse_from_str(text, fmt).ok()?;
            Some((dt.timestamp_millis(), true))
        }
        TimeParser::IsoWithOffset => {
            if let Ok(dt) = DateTime::parse_from_rfc3339(text) {
                return Some((dt.timestamp_millis(), true));
            }
            for fmt in [
                "%Y-%m-%d %H:%M:%S%.f%:z",
                "%Y-%m-%d %H:%M:%S%:z",
                "%Y-%m-%d %H:%M%:z",
                "%Y-%m-%dT%H:%M:%S%.f%z",
                "%Y-%m-%d %H:%M:%S%z",
            ] {
                if let Ok(dt) = DateTime::parse_from_str(text, fmt) {
                    return Some((dt.timestamp_millis(), true));
                }
            }
            None
        }
        TimeParser::IsoNaive => {
            for fmt in [
                "%Y-%m-%dT%H:%M:%S%.f",
                "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%dT%H:%M",
                "%Y-%m-%d %H:%M:%S%.f",
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M",
            ] {
                if let Ok(dt) = NaiveDateTime::parse_from_str(text, fmt) {
                    return Some((dt.and_utc().timestamp_millis(), false));
                }
            }
            None
        }
    }
}

fn line_of(index: usize, has_header: bool) -> usize {
    index + 1 + if has_header { 1 } else { 0 }
}

fn base_step(steps: &[i64]) -> i64 {
    if steps.is_empty() {
        return MINUTE_MS;
    }
    let mut counts: HashMap<i64, usize> = HashMap::new();
    for &s in steps {
        *counts.entry(s).or_insert(0) += 1;
    }
    let threshold = (steps.len() / 1000).max(1);
    let mut sorted: Vec<(i64, usize)> = counts.into_iter().collect();
    sorted.sort_by_key(|&(v, _)| v);
    if let Some(&(v, _)) = sorted.iter().find(|&&(_, c)| c >= threshold) {
        return v;
    }
    sorted
        .into_iter()
        .max_by(|(va, ca), (vb, cb)| ca.cmp(cb).then_with(|| vb.cmp(va)))
        .map(|(v, _)| v)
        .unwrap_or(MINUTE_MS)
}

fn dense_from(times: &[i64], steps: &[i64], base: i64) -> i64 {
    if steps.is_empty() {
        return times[0];
    }
    let m = steps.len();
    let window = m.min(100);
    // Reversed rolling median (min_periods=1): for index i in 0..m, window is steps[i .. (i + window).min(m)]
    let limit = 5 * base;
    let mut buf = Vec::with_capacity(window);
    for i in 0..m {
        if steps[i] > limit {
            continue;
        }
        let end = (i + window).min(m);
        buf.clear();
        buf.extend_from_slice(&steps[i..end]);
        buf.sort_unstable();
        let len = buf.len();
        let med = if len % 2 == 1 {
            buf[len / 2] as f64
        } else {
            0.5 * (buf[len / 2 - 1] as f64 + buf[len / 2] as f64)
        };
        if med <= limit as f64 {
            return times[i];
        }
    }
    times[0]
}

#[derive(Debug, Clone)]
pub struct CleanBars {
    pub time: Vec<i64>,
    pub open: Vec<f64>,
    pub high: Vec<f64>,
    pub low: Vec<f64>,
    pub close: Vec<f64>,
    pub volume: Vec<f64>,
}

#[derive(Debug, Clone)]
pub struct ImportReport {
    pub duplicates: usize,
    pub out_of_order: usize,
    pub invalid_ohlc: usize,
    pub gaps: usize,
    pub largest_gaps: Vec<GapRecord>,
    pub base_seconds: i64,
    pub dense_from: i64,
    pub market_gaps: MarketGaps,
    pub friday_close: Option<FridayCloseInfo>,
    pub rollover: Option<RolloverInfo>,
    pub has_intraday: bool,
    pub bad_ticks_count: Option<usize>,
    pub offset_warning: Option<OffsetWarning>,
    pub bad_ticks_listed: Vec<BadTick>,
}

pub fn read_csv_bytes(
    raw: &[u8],
    explicit_mapping: Option<DetectedMapping>,
    timezone: &str,
) -> Result<(CleanBars, ImportReport), String> {
    // Strip UTF-8 BOM if present
    let data = raw.strip_prefix(&[0xEF, 0xBB, 0xBF]).unwrap_or(raw);
    let head_len = data.len().min(65536);
    let head = String::from_utf8_lossy(&data[..head_len]);
    let mapping = match explicit_mapping {
        Some(m) => m,
        None => detect(&head)?,
    };

    let mut missing = Vec::new();
    if mapping.time_cols.is_empty() {
        missing.push("time");
    }
    if mapping.open_col.is_none() {
        missing.push("open");
    }
    if mapping.high_col.is_none() {
        missing.push("high");
    }
    if mapping.low_col.is_none() {
        missing.push("low");
    }
    if mapping.close_col.is_none() {
        missing.push("close");
    }
    if !missing.is_empty() {
        return Err(format!("Kolom wajib tidak ditemukan: {}.", missing.join(", ")));
    }
    let open_col = mapping.open_col.unwrap();
    let high_col = mapping.high_col.unwrap();
    let low_col = mapping.low_col.unwrap();
    let close_col = mapping.close_col.unwrap();
    let vol_col = mapping.volume_col;

    let mut max_col = mapping
        .time_cols
        .iter()
        .copied()
        .chain([open_col, high_col, low_col, close_col])
        .max()
        .unwrap_or(0);
    if let Some(vc) = vol_col {
        max_col = max_col.max(vc);
    }

    // Validate timezone upfront
    let (tz, tz_shift_ms): (Tz, i64) = if timezone == "NY+7" {
        (chrono_tz::America::New_York, 7 * HOUR_MS)
    } else {
        let parsed = timezone
            .parse::<Tz>()
            .map_err(|_| format!("Zona waktu tidak dikenal: {timezone}"))?;
        (parsed, 0)
    };
    let is_utc = timezone == "UTC";

    let mut rdr = csv::ReaderBuilder::new()
        .delimiter(mapping.delimiter)
        .has_headers(false)
        .flexible(true)
        .from_reader(data);

    let mut records = rdr.records();
    if mapping.has_header {
        let _ = records.next();
    }

    let mut raw_time_local: Vec<i64> = Vec::new();
    let mut raw_open: Vec<f64> = Vec::new();
    let mut raw_high: Vec<f64> = Vec::new();
    let mut raw_low: Vec<f64> = Vec::new();
    let mut raw_close: Vec<f64> = Vec::new();
    let mut raw_vol: Vec<f64> = Vec::new();

    let mut parser: Option<TimeParser> = None;
    let mut all_already_utc = false;
    let mut time_buf = String::with_capacity(32);

    for (row_idx, rec_res) in records.enumerate() {
        let rec = rec_res.map_err(|e| format!("File CSV tidak bisa dibaca: {e}"))?;
        if row_idx == 0 && max_col >= rec.len() {
            return Err(format!(
                "Kolom wajib tidak ditemukan: file hanya punya {} kolom.",
                rec.len()
            ));
        }
        if max_col >= rec.len() {
            return Err(format!(
                "Baris {}: jumlah kolom kurang ({}).",
                line_of(row_idx, mapping.has_header),
                rec.len()
            ));
        }
        time_buf.clear();
        for (k, &ci) in mapping.time_cols.iter().enumerate() {
            if k > 0 {
                time_buf.push(' ');
            }
            time_buf.push_str(rec.get(ci).unwrap_or("").trim());
        }
        if parser.is_none() {
            let p = choose_time_parser(&time_buf, mapping.datetime_format.as_deref());
            all_already_utc = matches!(
                p,
                TimeParser::Numeric { .. } | TimeParser::FormatWithOffset(_) | TimeParser::IsoWithOffset
            );
            parser = Some(p);
        }
        let Some((ts, _)) = parse_one_time(&time_buf, parser.as_ref().unwrap()) else {
            return Err(format!(
                "Baris {}: waktu tidak bisa dibaca ({:?}).",
                line_of(row_idx, mapping.has_header),
                time_buf
            ));
        };
        let parse_f = |ci: usize, label: &str| -> Result<f64, String> {
            let s = rec.get(ci).unwrap_or("").trim();
            let v: f64 = s.parse().map_err(|_| {
                format!(
                    "Baris {}: nilai {label} bukan angka.",
                    line_of(row_idx, mapping.has_header)
                )
            })?;
            if !v.is_finite() {
                return Err(format!(
                    "Baris {}: nilai {label} bukan angka.",
                    line_of(row_idx, mapping.has_header)
                ));
            }
            Ok(v)
        };
        let o = parse_f(open_col, "open")?;
        let h = parse_f(high_col, "high")?;
        let l = parse_f(low_col, "low")?;
        let c = parse_f(close_col, "close")?;
        let v = match vol_col {
            Some(vc) => parse_f(vc, "volume")?,
            None => 0.0,
        };
        raw_time_local.push(ts);
        raw_open.push(o);
        raw_high.push(h);
        raw_low.push(l);
        raw_close.push(c);
        raw_vol.push(v);
    }

    if raw_time_local.is_empty() {
        return Err("File CSV tidak bisa dibaca: file kosong.".to_string());
    }

    // Localize naive timestamps to UTC ms (matching `importer._to_utc_ms`)
    let raw_times: Vec<i64> = if all_already_utc || is_utc {
        raw_time_local
    } else {
        let mut seen: HashSet<i64> = HashSet::with_capacity(raw_time_local.len());
        raw_time_local
            .into_iter()
            .map(|t| {
                let shifted = t - tz_shift_ms;
                let first_time = seen.insert(shifted);
                local_ms_to_utc_ms(shifted, tz, first_time)
            })
            .collect()
    };

    // Clean: out_of_order, invalid OHLC, stable sort, dedup keep="last"
    let n = raw_times.len();
    let out_of_order = raw_times.windows(2).filter(|w| w[1] < w[0]).count();
    let mut valid_indices = Vec::with_capacity(n);
    let mut invalid_ohlc = 0_usize;
    for i in 0..n {
        let (o, h, l, c) = (raw_open[i], raw_high[i], raw_low[i], raw_close[i]);
        if h < o.max(c) || l > o.min(c) || l <= 0.0 {
            invalid_ohlc += 1;
        } else {
            valid_indices.push(i);
        }
    }
    if valid_indices.is_empty() {
        return Err("Tidak ada baris yang valid di file ini.".to_string());
    }
    valid_indices.sort_by_key(|&i| raw_times[i]);

    // Dedup keep="last": keep element iff it's last or next has a different timestamp
    let mut deduped = Vec::with_capacity(valid_indices.len());
    let mut duplicates = 0_usize;
    for pos in 0..valid_indices.len() {
        let idx = valid_indices[pos];
        if pos + 1 < valid_indices.len() && raw_times[valid_indices[pos + 1]] == raw_times[idx] {
            duplicates += 1;
        } else {
            deduped.push(idx);
        }
    }

    let m = deduped.len();
    let mut times = Vec::with_capacity(m);
    let mut open = Vec::with_capacity(m);
    let mut high = Vec::with_capacity(m);
    let mut low = Vec::with_capacity(m);
    let mut close = Vec::with_capacity(m);
    let mut volume = Vec::with_capacity(m);
    for idx in deduped {
        times.push(raw_times[idx]);
        open.push(raw_open[idx]);
        high.push(raw_high[idx]);
        low.push(raw_low[idx]);
        close.push(raw_close[idx]);
        volume.push(raw_vol[idx]);
    }

    let steps: Vec<i64> = times.windows(2).map(|w| w[1] - w[0]).collect();
    let base = base_step(&steps);
    let mut gap_records: Vec<(usize, i64)> = steps
        .iter()
        .enumerate()
        .filter(|&(_, &s)| s > base)
        .map(|(i, &s)| (i, s))
        .collect();
    let gaps = gap_records.len();
    gap_records.sort_by(|a, b| b.1.cmp(&a.1));
    let largest_gaps: Vec<GapRecord> = gap_records
        .into_iter()
        .take(10)
        .map(|(i, s)| GapRecord {
            from: times[i],
            to: times[i + 1],
            missing: s / base - 1,
        })
        .collect();

    let dense = dense_from(&times, &steps, base);
    let mgaps = market_gaps(&times, Some(base));

    let has_intraday = base <= HOUR_MS;
    let (fc, roll, ow) = if has_intraday {
        let f = friday_close(&times, Some(base));
        let r = rollover(&times, Some(base));
        let w = offset_warning(f.as_ref(), r.as_ref());
        (f, r, w)
    } else {
        (None, None, None)
    };

    let (bad_ticks_count, bad_ticks_listed) = if base == MINUTE_MS {
        let mut ticks = bad_ticks(&times, &open, &high, &low, &close, &volume);
        let cnt = ticks.len();
        ticks.truncate(LIMIT);
        (Some(cnt), ticks)
    } else {
        (None, Vec::new())
    };

    Ok((
        CleanBars {
            time: times,
            open,
            high,
            low,
            close,
            volume,
        },
        ImportReport {
            duplicates,
            out_of_order,
            invalid_ohlc,
            gaps,
            largest_gaps,
            base_seconds: base / 1000,
            dense_from: dense,
            market_gaps: mgaps,
            friday_close: fc,
            rollover: roll,
            has_intraday,
            bad_ticks_count,
            offset_warning: ow,
            bad_ticks_listed,
        },
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn imports_metatrader_no_header_and_ny_plus_7() {
        let mt = b"2004.06.11,05:18,384.00,384.10,384.00,384.00,3\r\n2004.06.11,05:19,384.10,384.20,384.00,384.10,2\r\n";
        let (bars, rep) = read_csv_bytes(mt, None, "UTC").unwrap();
        assert_eq!(bars.time.len(), 2);
        assert_eq!(rep.base_seconds, 60);

        let ny7 = b"time,open,high,low,close,volume\n2024-03-08 09:00,1,1,1,1,1\n2024-03-11 09:00,1,1,1,1,1\n";
        let (bars2, _) = read_csv_bytes(ny7, None, "NY+7").unwrap();
        // 2024-03-08 09:00 NY+7 -> 07:00 UTC; 2024-03-11 09:00 NY+7 -> 06:00 UTC
        assert_eq!(bars2.time[0], 1709881200000);
        assert_eq!(bars2.time[1], 1710136800000);
    }
}
