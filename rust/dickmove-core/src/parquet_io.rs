//! Native Rust Parquet OHLCV reader with column projection, row-group pruning, and early slice.
//! Avoids loading the full DataFrame into pandas/PyArrow when `end_ms` cuts the range early.

use std::fs::File;
use std::path::Path;

use arrow_array::{Array, Float32Array, Float64Array, Int32Array, Int64Array};
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;
use parquet::arrow::ProjectionMask;
use parquet::file::statistics::Statistics;

use crate::importer::CleanBars;

const OHLCV_COLS: [&str; 6] = ["time", "open", "high", "low", "close", "volume"];

fn extract_i64_col(col: &dyn Array, take: usize, out: &mut Vec<i64>) -> Result<(), String> {
    if let Some(arr) = col.as_any().downcast_ref::<Int64Array>() {
        out.extend_from_slice(&arr.values()[..take]);
        Ok(())
    } else if let Some(arr) = col.as_any().downcast_ref::<Int32Array>() {
        out.extend(arr.values()[..take].iter().map(|&v| v as i64));
        Ok(())
    } else {
        Err(format!("Kolom time memiliki tipe tidak didukung: {:?}", col.data_type()))
    }
}

fn extract_f64_col(col: &dyn Array, take: usize, out: &mut Vec<f64>) -> Result<(), String> {
    if let Some(arr) = col.as_any().downcast_ref::<Float64Array>() {
        out.extend_from_slice(&arr.values()[..take]);
        Ok(())
    } else if let Some(arr) = col.as_any().downcast_ref::<Float32Array>() {
        out.extend(arr.values()[..take].iter().map(|&v| v as f64));
        Ok(())
    } else if let Some(arr) = col.as_any().downcast_ref::<Int64Array>() {
        out.extend(arr.values()[..take].iter().map(|&v| v as f64));
        Ok(())
    } else if let Some(arr) = col.as_any().downcast_ref::<Int32Array>() {
        out.extend(arr.values()[..take].iter().map(|&v| v as f64));
        Ok(())
    } else {
        Err(format!("Kolom numerik memiliki tipe tidak didukung: {:?}", col.data_type()))
    }
}

/// Read OHLCV columns from a Parquet file, pruning row groups past `end_ms` before decompression.
pub fn read_parquet_ohlcv(path: &Path, end_ms: Option<i64>) -> Result<CleanBars, String> {
    let file = File::open(path)
        .map_err(|e| format!("Gagal membuka Parquet {}: {e}", path.display()))?;
    let builder = ParquetRecordBatchReaderBuilder::try_new(file)
        .map_err(|e| format!("Parquet tidak valid {}: {e}", path.display()))?;

    let metadata = builder.metadata().clone();
    let parquet_schema = builder.parquet_schema().clone();
    let arrow_schema = builder.schema().clone();

    // Map required OHLCV column indices in Parquet leaf schema
    let mut root_indices = Vec::with_capacity(6);
    let mut time_parquet_col = None;
    for &name in &OHLCV_COLS {
        let idx = arrow_schema
            .index_of(name)
            .map_err(|_| format!("Kolom Parquet wajib tidak ditemukan: {name}"))?;
        root_indices.push(idx);
        if name == "time" {
            // Find matching leaf column index in parquet schema for row-group stats
            for (ci, col) in parquet_schema.columns().iter().enumerate() {
                if col.name() == "time" {
                    time_parquet_col = Some(ci);
                    break;
                }
            }
        }
    }

    // Row-group pruning when `end_ms` is specified
    let mut kept_row_groups = Vec::with_capacity(metadata.num_row_groups());
    let mut est_rows = 0_usize;
    for (rg_idx, rg) in metadata.row_groups().iter().enumerate() {
        let mut keep = true;
        if let (Some(cut), Some(tcol)) = (end_ms, time_parquet_col) {
            if let Some(Statistics::Int64(stats)) = rg.column(tcol).statistics() {
                if let Some(&min_val) = stats.min_opt() {
                    if min_val > cut {
                        keep = false;
                    }
                }
            }
        }
        if keep {
            kept_row_groups.push(rg_idx);
            est_rows += rg.num_rows() as usize;
        }
    }

    if kept_row_groups.is_empty() {
        return Ok(CleanBars {
            time: Vec::new(),
            open: Vec::new(),
            high: Vec::new(),
            low: Vec::new(),
            close: Vec::new(),
            volume: Vec::new(),
        });
    }

    let mask = ProjectionMask::roots(&parquet_schema, root_indices);
    let reader = builder
        .with_projection(mask)
        .with_row_groups(kept_row_groups)
        .with_batch_size(65_536)
        .build()
        .map_err(|e| format!("Gagal membangun reader Parquet: {e}"))?;

    let mut out = CleanBars {
        time: Vec::with_capacity(est_rows),
        open: Vec::with_capacity(est_rows),
        high: Vec::with_capacity(est_rows),
        low: Vec::with_capacity(est_rows),
        close: Vec::with_capacity(est_rows),
        volume: Vec::with_capacity(est_rows),
    };

    for batch_res in reader {
        let batch = batch_res.map_err(|e| format!("Gagal membaca batch Parquet: {e}"))?;
        let schema = batch.schema();
        let i_time = schema.index_of("time").map_err(|e| e.to_string())?;
        let i_open = schema.index_of("open").map_err(|e| e.to_string())?;
        let i_high = schema.index_of("high").map_err(|e| e.to_string())?;
        let i_low = schema.index_of("low").map_err(|e| e.to_string())?;
        let i_close = schema.index_of("close").map_err(|e| e.to_string())?;
        let i_vol = schema.index_of("volume").map_err(|e| e.to_string())?;

        let n = batch.num_rows();
        if n == 0 {
            continue;
        }
        let mut take = n;
        let mut done = false;
        if let Some(cut) = end_ms {
            if let Some(t_arr) = batch.column(i_time).as_any().downcast_ref::<Int64Array>() {
                let vals = t_arr.values();
                if vals[n - 1] > cut {
                    take = vals.partition_point(|&t| t <= cut);
                    done = true;
                }
            }
        }
        if take > 0 {
            extract_i64_col(batch.column(i_time).as_ref(), take, &mut out.time)?;
            extract_f64_col(batch.column(i_open).as_ref(), take, &mut out.open)?;
            extract_f64_col(batch.column(i_high).as_ref(), take, &mut out.high)?;
            extract_f64_col(batch.column(i_low).as_ref(), take, &mut out.low)?;
            extract_f64_col(batch.column(i_close).as_ref(), take, &mut out.close)?;
            extract_f64_col(batch.column(i_vol).as_ref(), take, &mut out.volume)?;
        }
        if done {
            break;
        }
    }

    Ok(out)
}

#[cfg(test)]
mod tests {
    use std::sync::Arc;

    use arrow_array::RecordBatch;
    use arrow_schema::{DataType, Field, Schema};
    use parquet::arrow::ArrowWriter;

    use super::*;

    #[test]
    fn reads_parquet_full_and_prunes_by_end_ms() {
        let dir = std::env::temp_dir();
        let path = dir.join(format!("dickmove_test_pq_{}.parquet", std::process::id()));
        let schema = Arc::new(Schema::new(vec![
            Field::new("time", DataType::Int64, false),
            Field::new("open", DataType::Float64, false),
            Field::new("high", DataType::Float64, false),
            Field::new("low", DataType::Float64, false),
            Field::new("close", DataType::Float64, false),
            Field::new("volume", DataType::Float64, false),
        ]));
        let file = File::create(&path).unwrap();
        let mut writer = ArrowWriter::try_new(file, schema.clone(), None).unwrap();
        let n = 350_usize;
        let times: Vec<i64> = (0..n).map(|i| 1_700_000_000_000 + (i as i64) * 60_000).collect();
        let prices: Vec<f64> = (0..n).map(|i| 100.0 + i as f64).collect();
        for start in (0..n).step_by(100) {
            let end = (start + 100).min(n);
            let batch = RecordBatch::try_new(
                schema.clone(),
                vec![
                    Arc::new(Int64Array::from(times[start..end].to_vec())),
                    Arc::new(Float64Array::from(prices[start..end].to_vec())),
                    Arc::new(Float64Array::from(prices[start..end].to_vec())),
                    Arc::new(Float64Array::from(prices[start..end].to_vec())),
                    Arc::new(Float64Array::from(prices[start..end].to_vec())),
                    Arc::new(Float64Array::from(vec![10.0; end - start])),
                ],
            )
            .unwrap();
            writer.write(&batch).unwrap();
            writer.flush().unwrap();
        }
        writer.close().unwrap();

        let full = read_parquet_ohlcv(&path, None).unwrap();
        assert_eq!(full.time.len(), 350);
        assert_eq!(full.open[349], 449.0);

        // Slice at bar 120 -> prunes later row groups and slices batch cleanly
        let cut = times[120];
        let sliced = read_parquet_ohlcv(&path, Some(cut)).unwrap();
        assert_eq!(sliced.time.len(), 121);
        assert_eq!(sliced.time[120], cut);
        assert_eq!(sliced.close[120], 220.0);

        let _ = std::fs::remove_file(&path);
    }
}
