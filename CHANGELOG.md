# Changelog

Semua perubahan penting pada Catat didokumentasikan di file ini.
Format mengikuti Keep a Changelog dan project mengikuti Semantic Versioning.

## [2.2.0] - 2026-11-27

### Added
- **Multi-Bahasa (`ID` & `EN`)**: Sistem lokalisasi dwibahasa (`app/i18n.py`) berbasis cookie `catat_lang`, `app_settings['language']`, dan deteksi `Accept-Language` awal, dilengkapi switcher `ID | EN` di halaman Login/Daftar dan Pengaturan.
- **Multi-Mata Uang (8 Mata Uang)**: Dukungan penuh format tampilan untuk `IDR`, `USD`, `SGD`, `MYR`, `EUR`, `GBP`, `JPY`, dan `AUD` beserta format ringkas dan masker Privacy Blur di Web & JS.
- **Preferensi Terpadu (`/api/v1/preferences` & `/settings/appearance`)**: Sinkronisasi `cycle_start_day`, `language`, dan `currency_code`.
- **Migrasi `b10_v2_2_0_public_release`**: Seed preferensi default dan 4 composite index performa pada tabel `transactions`.

### Changed
- **Standardisasi Istilah**: Istilah *Piutang Talangan* diseragamkan menjadi **Hutang / Talangan** (`Debts / Loans`) di seluruh UI web, alert, dan laporan ekspor (tetap kompatibel mundur dengan tabel `receivables` dan rute `/receivables`).
- **Restrukturisasi `/settings` menjadi 6 Grup Kartu**: *Umum & Tampilan*, *Keuangan*, *Privasi & Keamanan*, *Data & Cadangan*, *Fitur Lanjutan*, dan *Bantuan & Tentang*.
- **De-branding & Generalisasi**: Menghapus referensi personal/router spesifik dan menambahkan empty-state CTA di Beranda, Transaksi, Dompet, dan Budget.
- **Performa & Micro-Interactions**: Paginasi `/transactions` 50 per halaman, debounce pencarian 250ms, serta transisi CSS ringan yang menghormati `prefers-reduced-motion`.

## [1.5.0] - 2026-11-24

### Added

- **Dual-Theme Solid UI**: Palet *Organic Beige & Deep Forest Green* (Light default) dan *Solid Slate Matte* (Dark Mode) tanpa glassmorphism, blur, maupun gradien latar; preferensi 3 mode (`Ikuti Sistem`, `Terang`, `Gelap`) dengan skrip anti-FOUC dan adaptasi kontras warna kategori/target otomatis (`adaptAccentForTheme`).
- **Font Self-Hosted**: Bundling statis `Inter` (400/500/600/700) dan `JetBrains Mono` (500/600/700) di `app/static/fonts/` untuk akses LAN/Tailscale tanpa ketergantungan CDN.
- **Dashboard 12-Kolom & Analitik v1.0.13**: Strip 3 KPI utama (`TOTAL SALDO` dengan `avg_monthly_net`, `KELUAR BULAN INI`, `MASUK & TABUNGAN`), grafik interaktif zero-CDN SVG `SmoothAreaChart` 3 mode (`Harian 14h`, `Kumulatif`, `6 Bulan`), `Alerts Panel` dengan 6 aturan persis (`Budget terlampaui`, `Budget mendekati batas`, `Lonjakan belanja`, `Puncak harian`, `Bocor halus`, `Keuangan terkendali`), dan pill status `Live`.
- **Halaman Target Tabungan (`/goals`)**: Manajemen target lengkap dengan dompet tertambat otomatis (Spec B.0), progres dihitung dari saldo dompet aktif, serta pencatatan & hapus log setoran.
- **Asisten Bot AI Custom Router & `/chats`**: FAB + popup solid 100%, preset router (OmniRoute/OpenRouter/OpenAI/Groq/Ollama), impor JSON konfigurasi provider OmniRoute, proxy SSE streaming terautentikasi (`/api/ai-proxy/models`, `/api/ai-proxy/chat`), akordeon proses berpikir (`reasoning`), renderer Markdown aman tanpa `innerHTML`, `ProposalCard` 4 tipe aksi (`transaction`, `budget`, `goal_deposit`, `edit_transaction`) dengan editor inline & penanda `source: "ai"`, serta halaman `/chats`.
- **Sinkronisasi `chats` & `source` (Android v1.0.12/v1.0.13)**: Tabel `chat_messages` (`alembic/versions/b6_chat_messages.py`), listener tombstone `"chats"` di `app/sync_hooks.py`, penerimaan `TxChange.source` & `SyncPushRequest.chats` (`extra="ignore"`), serta key `"chats"` selalu hadir di respons `GET /api/v1/sync`.

### Changed

- Badge sumber transaksi (`AI`, `Web`, `Bot`, `Import`) ditampilkan di ringkasan dashboard dan daftar transaksi; halaman Dompet menampilkan banner `TOTAL SALDO` selebar penuh serta penanda `Dompet Target Tabungan`; halaman Kategori dilengkapi pemilih warna palet earthy.
- Data tanggal pada grafik tren & alert harian dihitung menggunakan tanggal lokal (`Asia/Jakarta`) untuk menghindari pergeseran hari UTC antara 00.00–07.00 WIB.
- `httpx>=0.27` ditambahkan ke `requirements.txt` untuk kebutuhan streaming AI proxy; `app/routers/settings_page.py` menghapus `goals`, `goal_deposits`, `chat_messages`, dan `sync_tombstones` saat penghapusan akun.

### Fixed

- Memperbaiki urutan resolusi `ensure_default_account` pada `POST /api/v1/sync` agar transaksi tanpa `account_local_id` pada database baru tidak gagal `NOT NULL` saat `flush`.
- Memperbaiki bentrok properti `dict.items` pada Jinja2 untuk teaser target di `dashboard.html` dan mencegah `loading.js` mengunci form AJAX (`#ai-composer`, `#importForm`, modal kategori).

## [1.4.0] - 2026-11-23

### Added

- Sinkronisasi dua-arah dengan aplikasi Android: `POST/GET /api/v1/sync` (push idempoten via `client_id`, pull inkremental via cursor timestamp UTC detik) untuk dompet, kategori, transaksi, dan budget.
- Stempel metadata sync otomatis dari semua jalur tulis (web, bot, API) lewat listener `app/sync_hooks.py`; hard-delete dompet/kategori/budget dirambatkan sebagai tombstone (`sync_tombstones`).
- Target nabungan: model `Goal`/`GoalDeposit` + endpoint `/api/v1/goals` (full-list pull tanpa cursor, `updated_at` verbatim dari ponsel untuk LWW string, dokumen deposit utuh).
- Migrasi `b5_sync`: kolom `client_id`/`updated_at` + backfill UUID, indeks, tabel tombstone dan goals; penambal `schema_patch` mengikuti.

## [1.3.0] - 2026-11-20

### Changed

- Redesign UI: tema glassmorphism beige × hijau (light only), font sistem tanpa Google Fonts, favicon dan brand mark "C" baru.
- Dashboard: kartu "Informasi Keuangan Lainnya" diganti "Ringkasan Periode" (savings rate, aman dibelanjakan per hari, rata-rata harian + proyeksi, transaksi terbesar, total transaksi, hari aktif).
- Refactor: `app/bot.py` (2.667 baris) dipecah menjadi package `app/bot/` (15 modul); urutan registrasi handler dipertahankan persis.
- OCR: RapidOCR (ONNX) menjadi satu-satunya engine; strategi dua pass (raw → preprocess) dipertahankan.
- Dockerfile: library apt dipangkas ke kebutuhan runtime OCR saja.
- Warna kategori: palet earthy terkurasi, konsisten antara donut, legend, dan daftar kategori; kategori baru dari bot/import/API otomatis mendapat warna.
- Style inline di template base & categories dipindah ke `app.css` dengan design token.

### Removed

- Dependensi EasyOCR dan PyTorch (image Docker turun drastis).
- Dead code: `services/llm.py`, `services/analytics.py`, `routers/dashboard_new.py`, parameter `use_llm`, dan skor kesehatan keuangan.
- Header brand duplikat di layout mobile.

### Fixed

- Modal alert & kategori sebelumnya memakai variabel CSS yang tidak terdefinisi sehingga tampil tanpa style.
- Halaman login/register/setup masih memakai meta dark theme dan brand mark lama.
- Label baris Ringkasan Periode terpotong ellipsis di layar sempit; kini wrap rapi.

## [1.2.0] - 2026-11-07

### Added

- REST API `/api/v1` untuk Hermes/agent eksternal.
- CRUD transaksi, dompet, kategori, budget, import CSV, dan summary via API.
- Dokumentasi API lengkap di [`docs/API_HERMES.md`](docs/API_HERMES.md).
- Saldo dompet dinamis dari transaksi dengan sinkronisasi otomatis.
- Import CSV round-trip dengan auto-create dompet dan kategori.
- Kolom `Jenis Dompet` dan `Waktu` pada CSV.
- Test regresi untuk delete flow, API, import/export, dan loading state.

### Changed

- Export difokuskan ke transaksi: `/export/transaksi.csv` dan Excel.
- Export format bank, export dompet, dan backup CSV terpisah dihapus.
- Dependency OCR dibuat eksplisit di `requirements.txt`.
- README diperbarui untuk Windows, Linux Docker, konfigurasi, API, dan upgrade.
- Loading form memakai `is-submitting` agar teks tombol tidak ikut berputar.

### Fixed

- Hapus akun sekarang menghapus seluruh data dan kembali ke register.
- Hapus dompet/kategori aman terhadap foreign key dan soft-deleted transaction.
- Jam transaksi tidak berubah menjadi `00:00` setelah import CSV.
- Transfer tetap memiliki dompet tujuan saat round-trip CSV.
- Import tidak salah membedakan `Jenis` dan `Jenis Dompet`.

### Removed

- Script diagnostic/eksperimen lama yang tidak digunakan.
- Database kosong/sisa test dari repository.
- Dokumentasi release lama yang duplikat.

## [1.1.0] - 2026-11-02

- Peningkatan UI grid dan format response bot.
- CRUD transaksi via bot.
- Filter periode dan peningkatan dashboard.
- CRUD kategori dan pengelolaan dompet.
- Budget tracking dan alert.

## [1.0.0]

- Release awal web dashboard dan Telegram bot.
- SQLite, OCR struk, parsing transaksi, budget, dan export laporan.

[1.2.0]: https://github.com/<your-username>/expenses-tracker/releases/tag/v1.2.0
[1.1.0]: https://github.com/<your-username>/expenses-tracker/releases/tag/v1.1.0
