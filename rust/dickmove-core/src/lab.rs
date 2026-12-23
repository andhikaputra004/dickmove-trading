//! Quant Lab kernels: the H1 sweep detector and the paired stationary bootstrap.
//!
//! Both mirror a Python reference (`server/app/lab/detector.py`, `stats.py`) line for line; parity is tested
//! from Python. Indices are `i64` so that -1 can mean "none".

use rayon::prelude::*;

pub const ACCEPTED: i64 = 0;
pub const TWO_SIDED: i64 = 1;
pub const H4_UNKNOWN: i64 = 2;
pub const H4_NEUTRAL: i64 = 3;
pub const AGAINST_H4: i64 = 4;
pub const NO_PIVOT: i64 = 5;
pub const LOCKED_OUT: i64 = 6;
pub const UNAVAILABLE: i64 = 7;

pub const BOS_NONE: i64 = 0;
pub const BOS: i64 = 1;
pub const NO_BOS: i64 = 2;
pub const INVALIDATED: i64 = 3;
pub const CENSORED: i64 = 4;
pub const GAP: i64 = 5;

/// Closed candles of one timeframe.
pub struct Series<'a> {
    pub time: &'a [i64],
    pub end: &'a [i64],
    pub high: &'a [f64],
    pub low: &'a [f64],
}

#[derive(Debug, Clone, Copy)]
pub struct Params {
    pub lookback_h1: usize,
    pub pivot_wing: usize,
    pub pivot_window: usize,
    pub wait_bars: usize,
    pub lockout_bars: i64,
}

#[derive(Debug, Clone, Copy)]
pub struct Opportunity {
    pub h1_index: i64,
    pub i0: i64,
    pub direction: i64,
    pub status: i64,
    pub level: f64,
    pub wick: f64,
    pub htf_end: i64,
    pub htf_high: f64,
    pub htf_low: f64,
    pub pivot_index: i64,
    pub pivot_price: f64,
    pub bos: i64,
    pub bos_index: i64,
}

/// Every H1 sweep whose decision bar lies in `[first, last)`, oldest first.
#[allow(clippy::too_many_arguments)]
pub fn detect(
    m15: &Series,
    m15_close: &[f64],
    h1: &Series,
    h1_close: &[f64],
    h4: &Series,
    segment: &[i64],
    params: Params,
    first: i64,
    last: i64,
) -> Vec<Opportunity> {
    let count = m15.time.len();
    let mut out = Vec::new();
    if count == 0 || h1.time.is_empty() || h4.time.is_empty() {
        return out;
    }
    let seg_at = |time: i64| segment[m15.time.partition_point(|&t| t < time).min(count - 1)];
    let h1_seg: Vec<i64> = h1.time.iter().map(|&t| seg_at(t)).collect();
    let h4_seg: Vec<i64> = h4.time.iter().map(|&t| seg_at(t)).collect();
    let (look, wing) = (params.lookback_h1, params.pivot_wing);
    let mut accepted: Option<i64> = None;
    for k in look..h1.time.len() {
        let i0 = m15.end.partition_point(|&e| e <= h1.end[k]) as i64 - 1;
        if i0 < 0 || i0 < first || i0 >= last || h1_seg[k - look] != h1_seg[k] {
            continue;
        }
        let at = i0 as usize;
        let floor = h1.low[k - look..k]
            .iter()
            .copied()
            .fold(f64::INFINITY, f64::min);
        let ceiling = h1.high[k - look..k]
            .iter()
            .copied()
            .fold(f64::NEG_INFINITY, f64::max);
        let long = h1.low[k] < floor && h1_close[k] > floor;
        let short = h1.high[k] > ceiling && h1_close[k] < ceiling;
        if !long && !short {
            continue;
        }
        let direction: i64 = match (long, short) {
            (true, true) => 0,
            (true, false) => 1,
            _ => -1,
        };
        let pick = |up: f64, down: f64| match direction {
            1 => up,
            -1 => down,
            _ => f64::NAN,
        };
        let level = pick(floor, ceiling);
        let wick = pick(h1.low[k], h1.high[k]);
        let j = h4.end.partition_point(|&e| e <= h1.end[k]) as i64 - 1;
        let (htf_end, htf_high, htf_low) = if j >= 0 {
            (h4.end[j as usize], h4.high[j as usize], h4.low[j as usize])
        } else {
            (-1, f64::NAN, f64::NAN)
        };
        let (mut pivot_index, mut pivot_price) = (-1i64, f64::NAN);
        let (mut bos, mut bos_index) = (BOS_NONE, -1i64);
        let status = if direction == 0 {
            TWO_SIDED
        } else if m15.end[at] != h1.end[k] || segment[at] != h1_seg[k] {
            UNAVAILABLE
        } else if j < 1 || h4_seg[j as usize - 1] != h1_seg[k] || h4_seg[j as usize] != h1_seg[k] {
            H4_UNKNOWN
        } else {
            let j = j as usize;
            let up = h4.high[j] > h4.high[j - 1] && h4.low[j] > h4.low[j - 1];
            let down = h4.high[j] < h4.high[j - 1] && h4.low[j] < h4.low[j - 1];
            if !up && !down {
                H4_NEUTRAL
            } else if (if up { 1 } else { -1 }) != direction {
                AGAINST_H4
            } else if accepted.is_some_and(|a| i0 - a <= params.lockout_bars) {
                LOCKED_OUT
            } else {
                let mut status = NO_PIVOT;
                let start = m15.time.partition_point(|&t| t < h1.time[k]);
                let series = if direction == 1 { m15.high } else { m15.low };
                let sign = direction as f64;
                let lowest = start.saturating_sub(params.pivot_window).max(wing);
                if start > wing {
                    let mut p = start - wing - 1;
                    while p >= lowest {
                        if segment[p - wing] != h1_seg[k] {
                            break;
                        }
                        let value = series[p] * sign;
                        if (p - wing..=p + wing).all(|q| q == p || value > series[q] * sign) {
                            status = ACCEPTED;
                            pivot_index = p as i64;
                            pivot_price = series[p];
                            break;
                        }
                        if p == 0 {
                            break;
                        }
                        p -= 1;
                    }
                }
                status
            }
        };
        if status == ACCEPTED {
            accepted = Some(i0);
            bos = NO_BOS;
            let sign = direction as f64;
            for i in at + 1..=at + params.wait_bars {
                if i >= count {
                    bos = CENSORED;
                } else if segment[i] != segment[at] {
                    bos = GAP;
                } else if (m15_close[i] - wick) * sign < 0.0 {
                    bos = INVALIDATED;
                } else if (m15_close[i] - pivot_price) * sign > 0.0 {
                    bos = BOS;
                    bos_index = i as i64;
                } else {
                    continue;
                }
                break;
            }
        }
        out.push(Opportunity {
            h1_index: k as i64,
            i0,
            direction,
            status,
            level,
            wick,
            htf_end,
            htf_high,
            htf_low,
            pivot_index,
            pivot_price,
            bos,
            bos_index,
        });
    }
    out
}

pub(crate) fn mix(value: u64) -> u64 {
    let mut z = value.wrapping_add(0x9E37_79B9_7F4A_7C15);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

/// Means of `replicates` stationary bootstrap samples of `values` (Politis-Romano, circular).
///
/// `domains` are the lengths of consecutive independent stretches (a fold, or a part of it between data gaps):
/// blocks never cross them and each keeps its length. Draws are a pure function of (seed, replicate, position),
/// so the result does not depend on threads.
pub fn stationary_means(
    values: &[f64],
    domains: &[usize],
    block: f64,
    replicates: usize,
    seed: u64,
) -> Vec<f64> {
    let total = values.len();
    let restart = 1.0 / block;
    let root = mix(seed);
    (0..replicates as u64)
        .into_par_iter()
        .map(|replicate| {
            let key = mix(root ^ replicate);
            let (mut sum, mut position, mut start) = (0.0f64, 0u64, 0usize);
            for &length in domains {
                let mut index = 0usize;
                for t in 0..length {
                    let draw = mix(key ^ (2 * position));
                    if t == 0 || ((draw >> 11) as f64) * (1.0 / (1u64 << 53) as f64) < restart {
                        index = (mix(key ^ (2 * position + 1)) % length as u64) as usize;
                    } else {
                        index = (index + 1) % length;
                    }
                    sum += values[start + index];
                    position += 1;
                }
                start += length;
            }
            sum / total as f64
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn constant_series_has_constant_means_and_draws_are_repeatable() {
        let values = vec![3.0; 50];
        assert!(stationary_means(&values, &[20, 30], 5.0, 100, 1729)
            .iter()
            .all(|m| *m == 3.0));
        let ramp: Vec<f64> = (0..50).map(f64::from).collect();
        let a = stationary_means(&ramp, &[50], 5.0, 200, 7);
        assert_eq!(a, stationary_means(&ramp, &[50], 5.0, 200, 7));
        assert_ne!(a, stationary_means(&ramp, &[50], 5.0, 200, 8));
    }

    #[test]
    fn mix_matches_the_splitmix64_reference_value() {
        assert_eq!(mix(0), 0xE220_A839_7B1D_CDAF);
    }
}
