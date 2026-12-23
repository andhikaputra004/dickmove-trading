# Laporan akhir Quant Lab Q6–Q10

**Status:** selesai di branch `Andhika/quant-lab-q6-q10`, base `origin/main` `da78ecd`. **PR belum dibuat: `gh` belum
login.** Buka: <https://github.com/andhikaputra004/dickmove-trading/pull/new/Andhika/quant-lab-q6-q10> (teks:
`pr-q6-q10.md`). Repo tidak punya CI; semua angka dari run lokal.

## Hasil per Q
| Q | Hasil |
|---|---|
| 0 | Kontrak Q1–Q5 cocok dengan main dan dipatok tes (`kontrak.md`); isolasi dev/holdout diuji dengan sentinel sintetis |
| Q6 | Factor Explorer: IC peringkat per fold/horizon, CI blok hari, bucket net, alasan buang; IC bukan syarat promosi |
| Q7 | Ketahanan: Monte Carlo berpasangan, sensitivitas blok dan biaya, Holm, drawdown, rezim volatilitas `filtered` |
| Q10 | Satu rekening untuk 2–4 simbol, 1/N atau minimum variance, leave-one-out, rekonsiliasi harian |
| Q9 | Antrean daftar tetap: manifest disetujui lewat digest, budget, satu retry infrastruktur, batal |
| Q8 | Asisten: aturan tetap (default) atau model lokal loopback; validator ketat; abstain; simpan manual |

## Benchmark (median detik, 20 ukur; paritas LULUS, beda 0)
| Kernel | Ukuran | Python | Rust release |
|---|---|---|---|
| Q6 IC blok, B=2000 | 20 ribu baris, 750 hari | 3,425 | 0,101 (34x) |
| Q7 Monte Carlo, R=10000 | 1000 hari x 3 | 0,444 | 0,0106 (42x) |
| Q10 rekening | 2 simbol x 1 juta M1 | 0,226 | 0,098 (2,3x) |
| Q10 rekening | 10 simbol x 1 juta M1 | 1,385 | 0,295 (4,7x) |

Tabel lengkap dan kalibrasi Q7: `benchmark.md`.

## Tes
pytest 887 (Rust) dan 822 + 30 skip (tanpa Rust), cargo 28, vitest 137, typecheck dan build hijau.
Playwright 27 lulus, 2 gagal: `app.spec.ts:458` (sudah tercatat gagal di Q1–Q5) dan `diagnosis.spec.ts:30`
(gagal juga pada salinan bersih `origin/main`, 2 dari 2). Keduanya tidak diperbaiki di branch ini.

## Review
Agent segar per gelombang (Q6; Q7 dan Q10; Q9 dan Q8; layar). Temuan diperbaiki. Perbaikan review gelombang layar
hanya diverifikasi tes, tidak direview ulang.

## Keputusan utama
`keputusan.md` D16–D27 dan "Penyesuaian saat implementasi". Semua gate disetujui di muka.

## Batasan
- **Protokol yang dibekukan sebelum merge ini harus diduplikasi satu kali** (hash mesin berubah).
- Belum dibangun: model Markov laten, cross section, pencarian adaptif, rebalance mingguan, kurs triangulasi,
  netting margin; antrean tidak paralel.
- CI terlalu sempit saat autokorelasi positif (AR 0,5: cakupan 0,88–0,90).
- Perbandingan portofolio di luar keluarga Holm; drawdown Q7 dari penutupan harian.
- Holdout asli tidak pernah dibuka; semua uji sintetis.
