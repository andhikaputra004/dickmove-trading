# Erratum praregistrasi v3: toleransi "SE nol" (2026-12-23)

Praregistrasi [v3](kalibrasi-praregistrasi-v3.md) dan tabel resmi di [kalibrasi.md](kalibrasi.md) tidak diubah.

Praregistrasi menulis gerbang "SE nol". `server/calibrate_inference_v3.py` menerapkannya dengan toleransi:

    tahan bila TIDAK omega > 1e-24 · max(1, max|x|²)

`omega` adalah varians residual (satuan bp²), sebelum recoloring. Akibatnya:

- Untuk |x| ≤ 1 bp ambangnya mutlak, omega ≤ 1e-24 bp². Deret yang variasinya nyata tetapi berskala di bawah kira-kira
  1e-12 bp ditahan (p = 1, tanpa CI). Contoh auditor: 500 hari normal seed 3 memberi p 0,1123; dikali 1e-14 memberi
  p 1.
- Untuk deret berskala besar ambangnya relatif terhadap max|x|².
- Arahnya hanya menahan. Toleransi tidak bisa membuat hasil menjadi signifikan.
- Tabel resmi tidak terpengaruh: deret simulasi berskala sekitar 1, jauh di atas ambang, dan kolom "ditahan" hanya
  berisi gerbang autokorelasi (`short`, `ar`, `ar08`, `ma5`, dan kasus `gapindep`).

Bila v3 kelak dipakai di produksi, ambang ini harus ditulis di praregistrasi baru.

## Catatan: 18 `RuntimeWarning` matmul

`divide by zero`, `overflow`, dan `invalid value encountered in matmul` berasal dari BLAS Accelerate pada NumPy 2.0.2
di Apple silicon (diuji di Apple M6, macOS 27.3). Masukan berhingga, hasilnya cocok dengan penjumlahan eksak
(`math.fsum`), dan flag hanya muncul pada vektor besar. Positif palsu, jadi kode tidak diubah: `stats.py` masuk hash
mesin, sehingga mengubahnya akan memblokir semua protokol beku. Tes: `server/tests/test_calibrate_v3.py`.
