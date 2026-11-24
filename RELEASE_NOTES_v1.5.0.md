# Release v1.5.0 — Sinkronisasi Penuh Android v1.0.13, Dual-Theme Solid UI, Goals, & Asisten Bot AI Web

**Tag:** `v1.5.0`
**Judul release:** `v1.5.0 — Dual-Theme Solid UI, Dashboard 12-Kolom, Target Tabungan, & Asisten Bot AI Web (Sinkron Android v1.0.13)`

Salin bagian di bawah garis ini ke kolom body release GitHub.

---

## Highlights

- **Dual-Theme Solid UI (`DESIGN.md`)**: Mengganti tema glassmorphism lama dengan palet solid *Organic Beige & Deep Forest Green* (Light Mode default) dan *Solid Slate Matte* (Dark Mode) — bebas `backdrop-filter: blur`, bebas gradien latar, dan bebas putih/hitam murni. Dilengkapi pengalih 3 mode (`Ikuti Sistem`, `Terang`, `Gelap`), skrip anti-FOUC, adaptasi kontras HSL otomatis (`adaptAccentForTheme`), serta font offline `Inter` & `JetBrains Mono` di `app/static/fonts/`.
- **Dashboard Power BI 12-Kolom**:
  - Baris atas **3 KPI**: `TOTAL SALDO` (+ net & rata-rata bulanan 6 bulan), `KELUAR BULAN INI`, dan `MASUK & TABUNGAN`.
  - **8:4 Main Grid**: Grafik kurva kubik monoton zero-CDN `SmoothAreaChart` 3 mode (`Harian 14h`, `Kumulatif`, `6 Bulan`) lengkap dengan scrub pointer + **Alerts Panel** dengan tepat 6 aturan pemicu (*Budget terlampaui*, *Budget mendekati batas*, *Lonjakan belanja*, *Puncak harian*, *Bocor halus*, dan *Keuangan terkendali*).
  - **Lower Grid**: Donut pengeluaran, teaser *Tabungan & Target*, budget bulan berjalan, statistik bulan (2×3), ringkasan dompet, dan transaksi terakhir ber-badge sumber.
- **Target Tabungan (`/goals`) & Keselarasan Halaman Web**: Halaman CRUD target tabungan terintegrasi dompet target (Spec B.0) di mana progres dihitung langsung dari saldo dompet, ditambah badge sumber (`AI`/`Web`/`Bot`/`Import`) di transaksi, banner `TOTAL SALDO` lebar penuh & badge `Dompet Target Tabungan` di `/accounts`, serta pemilih warna earthy di `/categories`.
- **Asisten Bot AI Custom Router (`/chats` + FAB Popup)**: Asisten AI web yang terhubung ke custom endpoint milik user sendiri (OmniRoute, OpenRouter, OpenAI, Groq, Ollama), impor JSON snippet OmniRoute, fetch `/v1/models`, proxy SSE streaming terautentikasi (`/api/ai-proxy/*`), akordeon proses berpikir (`reasoning`), renderer Markdown aman tanpa `innerHTML`, serta `ProposalCard` dengan edit inline & konfirmasi (`source: "ai"`). Konfigurasi & API key tetap **100% lokal di browser** dan tidak pernah disimpan di server.
- **Sinkronisasi Penuh Android v1.0.12 / v1.0.13**: Penambahan tabel `chat_messages` (migrasi `b6_chat_messages`), hook tombstone `"chats"`, penerimaan `TxChange.source` (`"ai"` / `"app"`), validasi `extra="ignore"`, serta jaminan key `"chats"` selalu dikirim pada `GET /api/v1/sync`.

## Perbedaan dengan v1.4.0

| Aspek | v1.4.0 | v1.5.0 |
| --- | --- | --- |
| Tema & Tipografi | Glassmorphism light-only, font sistem | Dual-Theme Solid (Light + Dark), anti-FOUC, self-hosted `Inter` & `JetBrains Mono` |
| Layout Dashboard | Masonry 4 kartu KPI + bar chart 6 bulan | Grid 12-kolom (3 KPI + `SmoothAreaChart` 3-mode + `Alerts Panel` 6 aturan) |
| Target Tabungan | Hanya API sync `/api/v1/goals` | Halaman penuh `/goals` + dompet tertambat (Spec B.0) + teaser dashboard |
| Bot AI Web | Tidak ada | FAB + popup solid, custom router, proxy SSE, Markdown aman, `ProposalCard`, `/chats` |
| Protokol Sync | 4 entitas inti + `/goals` | + entitas ke-5 `chats` (`chat_messages`), `TxChange.source`, `extra="ignore"` |

## Added

- Model `ChatMessage` (`app/models.py`) dan migrasi `alembic/versions/b6_chat_messages.py`.
- Hook sinkronisasi `"chats"` di `app/sync_hooks.py` dan dukungan `chats` + `TxChange.source` di `app/routers/sync.py`.
- Layanan `app/services/goals.py` dan router halaman `/goals` (`app/routers/goals.py`, `app/templates/goals.html`).
- Router & API AI web (`app/routers/ai_chat.py`, `app/templates/chats.html`, `app/static/ai_chat.js`) termasuk `/api/web-chat/*` dan proxy `/api/ai-proxy/*`.
- Suite tes `tests/test_v15_upgrade.py` mencakup kontrak sync `chats`, `source: "ai"`, goals Spec B.0, `Alerts Panel`, proxy security, serta audit CSS/font/template.

## Changed

- `app/services/dashboard.py` & `app/templates/dashboard.html`: struktur analitik 12-kolom, agregasi tanggal lokal (WIB) untuk grafik harian & puncak harian, 6 aturan peringatan, dan teaser target.
- `app/static/app.css` & seluruh template HTML: migrasi menyeluruh ke token dual-theme solid dan komponen baru.
- `app/static/app.js` & `app/static/loading.js`: kontroler tema, `adaptAccentForTheme`, `SmoothAreaChart`, cek status live, dan pencegahan lock pada form AJAX.
- `app/routers/settings_page.py`: ikut membersihkan `goals`, `goal_deposits`, `chat_messages`, dan `sync_tombstones` saat hapus akun.
- `requirements.txt`: menambahkan `httpx>=0.27`.

## Fixed

- Urutan `ensure_default_account` di `POST /api/v1/sync` sehingga push transaksi tanpa `account_local_id` pada database baru tidak gagal constraint `NOT NULL`.
- Bentrok `dict.items` Jinja2 pada teaser target di `dashboard.html`.

## Verification

- **69 unit & integration tests passed** (`python -m pytest tests -q` dalam container terisolasi).
- **23 rute smoke test ALL OK** (`scripts/smoke_pages.py` pada database SQLite baru dengan migrasi `70b1450876be` → `b6_chat_messages`).
- Validasi sintaks JS (`node --check`) lolos untuk `app.js`, `ai_chat.js`, dan `loading.js`.
- Build Docker & upgrade live diverifikasi: migrasi `b5_sync -> b6_chat_messages` sukses, `/health` 200 OK, container status `healthy`, dan sinkronisasi live dengan aplikasi Android terpantau 200 OK di log server.

## Upgrade notes

1. Tarik perubahan terbaru dan bangun ulang container Docker:
   ```bash
   docker compose build && docker compose up -d
   ```
2. Migrasi Alembic `b6_chat_messages` berjalan otomatis saat container start — data lama tetap aman.
3. Buka `/settings#ai-bot` di website bila ingin menghubungkan Asisten Bot AI Web ke custom router (OmniRoute/OpenRouter/OpenAI/Groq/Ollama) pilihan kamu.
