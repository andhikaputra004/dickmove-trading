# Rencana Q6–Q10

Sumber: [brief-q6-q10.md](brief-q6-q10.md). Keputusan: D16 dan seterusnya di [keputusan.md](keputusan.md).
Andhika menyetujui di muka semua rekomendasi (Grill, Gate 1, Gate 2).

| Gelombang | Isi | Bukti |
|---|---|---|
| W0 | Peta kontrak Q1–Q5, spy pembaca holdout, hash mesin hanya atas berkas penentu hasil | `test_lab_contract.py` |
| W1 | Studi (ledger + bukti) dan Q6 Factor Explorer, kernel IC Rust | `test_lab_factors.py` |
| W2 | Q7 rezim + Monte Carlo berpasangan, kernel jalur Rust | `test_lab_robustness.py` |
| W3 | Q10 rekening bersama, alokasi 1/N dan min-variance, kernel rekening Rust | `test_lab_portfolio.py` |
| W4 | Q9 antrean tetap | `test_lab_plans.py` |
| W5 | Q8 asisten draf | `test_lab_assistant.py` |
| W6 | Layar, e2e headless, benchmark, dokumentasi | `lab-research.spec.ts`, `bench_lab.py` |

Tiap gelombang: tes merah dulu, hijau, commit, reviewer segar, perbaiki temuan.
