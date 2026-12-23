# Kalibrasi inferensi v2: praregistrasi (ditulis dan di-commit sebelum simulasi v2)

Audit pascamerge `2e87d14`: `batch-t-v1` membentuk batch per fold, padahal
[praregistrasi v1](kalibrasi-praregistrasi.md) menetapkan per domain. Praregistrasi dan hasil v1 tidak diubah.
Berkas ini untuk metode `batch-t-v2`; hasilnya ditulis di [kalibrasi.md](kalibrasi.md) bagian v2.

## Metode `batch-t-v2`

| Hal | Aturan |
|---|---|
| Rentang | Irisan satu domain (tanpa gap) dengan satu fold. Batch tidak pernah menyeberanginya |
| Batch | Rentang n ≥ 20 hari dipotong jadi floor(n/20) batch berurutan hampir sama panjang (tiap batch ≥ 20) |
| Domain pendek (n < 20) | Nol batch. Harinya tidak masuk estimasi, SE, maupun gerbang autokorelasi; jumlahnya dilaporkan (`excluded_days`) |
| Pembobotan | Tiap hari yang masuk batch berbobot sama: estimasi = jumlah / hari terpakai; SE dari jumlah batch dikurangi ukuran × estimasi; df = jumlah batch − 1 |
| Tanpa batch sama sekali | Estimasi ditampilkan sebagai rerata semua hari, tanpa CI, p = 1 |

## Gerbang (salah satu kena: tanpa CI, p = 1)

- Ada fold dengan kurang dari 4 batch.
- Hari di dalam batch kurang dari 50% seluruh hari.
- Hari di domain ≥ blok primer kurang dari 50% (tambahan atas v1, dipertahankan).
- Autokorelasi lag-1 pada rentang yang dipakai > 0,6 (tambahan atas v1, dipertahankan).
- Tidak ada variasi antar batch.

## Simulasi

Satu kandidat, `batch-t-v2` dengan L = 20. Panjang batch tidak ditala. 5000 keluarga × 5 hipotesis, Holm, H0 satu sisi 5%,
CI dua sisi 95%. Skenario wajib sama dengan v1: `iid`, `ar`, `hetero`, `gap`, `short`.

Toleransi sama dengan v1: FWER + 1,96 SE ≤ 6,0% dan cakupan − 1,96 SE ≥ 93,5%. Cakupan dihitung atas kasus yang tidak
ditahan. **Skenario yang tidak menghasilkan satu CI pun dianggap gagal** (cakupan tidak bisa ditunjukkan).

Dua tahap dengan seed baru: seleksi 31001, konfirmasi 31002. Lolos hanya bila semua skenario wajib lolos di kedua tahap.
Kedua tahap dijalankan penuh apa pun hasilnya.

Dugaan sebelum dijalankan: `gap` (4 pemutus per fold, rerata domain 20 hari) akan hampir selalu ditahan.

Diagnosis (tidak menentukan): `gaplong` (AR 0,3 dengan 1 pemutus per fold di hari 30–70), `ar08`, `sparse`.

## Akibat hasil

Gagal: `stats.CALIBRATED` tetap `False`. Lolos: tetap tidak diubah di perbaikan ini; menyalakan review butuh keputusan
terpisah beserta uji versi metode, hasil lama, bukti lemah, segel baru, dan rencana parsial.

Ulangi: `cd server && ../.venv/bin/python calibrate_inference_v2.py 31001` lalu `31002`.
