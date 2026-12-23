# Kalibrasi inferensi v3: praregistrasi (ditulis dan di-commit sebelum simulasi v3)

Praregistrasi dan hasil [v1](kalibrasi-praregistrasi.md) dan [v2](kalibrasi-praregistrasi-v2.md) tidak diubah.

## Akar kegagalan v2 (dasar rancangan)

| Gagal | Sebab |
|---|---|
| `ar` (31001), `short` (31002) | Varians batch-means berbias negatif orde 1/b. AR(1) ρ = 0,5, b = 20: bias 2ρ/(1−ρ)²/b = 0,2 terhadap varians jangka panjang 3, yaitu −6,7%. Ramalannya galat marginal ±5,6% dan FWER ±6,0%; teramati 5,5% dan 5,5–5,9% |
| `gap` (keduanya) | Domain rerata 20 hari, batch 20 hari di dalam satu domain: hampir semua deret ditahan, jadi tidak ada CI |

## Metode `prewhite-hac-v3`

Prewhitening AR(1) lalu Bartlett HAC (Andrews–Monahan 1992). Semua konstanta di bawah ditetapkan dari teori.

| Hal | Aturan |
|---|---|
| Estimasi | Rerata **semua** hari; e = x − rerata |
| ρ | OLS e[t] atas e[t−1], pasangan hanya di dalam satu irisan domain × fold. Koreksi bias Kendall ρ + (1+3ρ)/n, lalu dibatasi ke [−0,9; 0,9] |
| Residual | u[t] = e[t] − ρ·e[t−1], hanya pasangan di dalam irisan. m = jumlah residual |
| Lag | L = floor(4·(m/100)^(2/9)), aturan Newey–West |
| Ω | γ0 + 2·Σ(1 − k/(L+1))·γk atas u, jumlah hanya di dalam irisan, dibagi m |
| SE | sqrt( Ω/(1−ρ)² / n · m/(m−L−1) ) (faktor terakhir: koreksi derajat bebas karena rerata ditaksir) |
| df | 2 / ( 4(L+1)/(3m) + 4(1+ρ)/((1−ρ)·n) ), pendekatan Satterthwaite; dibulatkan ke bawah, minimal 1, maksimal m−1 |
| Uji | t Student: CI dua sisi 95%, p satu sisi |

## Gerbang (salah satu kena: tanpa CI, p = 1)

- Ada fold < 80 hari (setara "4 batch per fold" di v2).
- Hari di domain ≥ blok primer (5) kurang dari 50%.
- Autokorelasi lag-1 (fungsi produksi `stats.autocorrelation`, per domain) > 0,6.
- m − L − 1 < 20, atau SE nol.

## Simulasi

Sama dengan v2: 5000 keluarga × 5 hipotesis, Holm, deret dari generator v2 yang sama persis (`series(nama, rng, ...)`,
`rng = default_rng([seed, indeks])`), jadi v2 dan v3 membaca data yang sama. Skenario wajib: `iid`, `ar`, `hetero`, `gap`,
`short`. Diagnosis: `gaplong`, `ar08`, `sparse`.

Tambahan diagnosis di luar keluarga AR(1) (tidak menentukan, supaya terlihat bila metode hanya cocok dengan AR(1)):
`ma5` (MA(5) bobot sama), `ar2` (φ = 0,3 dan 0,2), `gapindep` (AR 0,5, tiap domain mulai baru dari sebaran stasioner,
4 pemutus per fold).

## Kriteria (tidak dilonggarkan)

FWER + 1,96 SE ≤ 6,0% **dan** cakupan − 1,96 SE ≥ 93,5%. Skenario tanpa satu CI pun gagal. Lolos hanya bila semua
skenario wajib lolos di seed **31001 dan 31002**. Seed 31003 dijalankan sebagai pemeriksaan tambahan dan dilaporkan.

Catatan daya uji, dicatat di muka: SE MC untuk FWER ±0,31%, jadi metode yang FWER-nya tepat 5,0% pun gagal pada satu
baris dengan peluang sekitar 11%. Kriteria tetap dipakai apa adanya.

## Batas kejujuran

Data seed 31001/31002 sudah pernah dilihat saat mendiagnosis v2; seed 31003 belum. Skenario dibangun dari AR(1) dan
GARCH, dan metode ini memakai AR(1) untuk prewhitening. Lolos hanya berarti terkalibrasi pada skenario ini. Tidak ada
simulasi v3 pada seed 31001–31003 sebelum berkas ini di-commit; uji unit memakai seed lain.

## Akibat hasil

Metode ini hidup di skrip kalibrasi saja (`server/calibrate_inference_v3.py`). `app/lab/stats.py` **tidak** diubah:
metode produksi tetap `batch-t-v2` dan `CALIBRATED = False`, apa pun hasilnya. Bila lolos, memakai v3 di produksi (dan
membuat protokol beku perlu dimigrasi) serta menyalakan `review` adalah keputusan Andhika. Tidak ada promosi otomatis.

Ulangi: `cd server && ../.venv/bin/python calibrate_inference_v3.py 31001` (lalu `31002`, `31003`).
