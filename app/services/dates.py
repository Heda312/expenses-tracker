"""Bantuan tanggal dan zona waktu.

Database selalu menyimpan UTC (naive). Tampilan dan input pengguna
selalu memakai zona waktu dari .env (default Asia/Jakarta).
"""

import calendar
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.config import settings
from app.i18n import current_lang

TZ = ZoneInfo(settings.timezone)

MONTH_NAMES = {
    "jan": 1, "januari": 1,
    "feb": 2, "februari": 2, "peb": 2,
    "mar": 3, "maret": 3,
    "apr": 4, "april": 4,
    "mei": 5, "may": 5,
    "jun": 6, "juni": 6,
    "jul": 7, "juli": 7,
    "agu": 8, "agt": 8, "ags": 8, "aug": 8, "agustus": 8,
    "sep": 9, "sept": 9, "september": 9,
    "okt": 10, "oktober": 10, "oct": 10,
    "nov": 11, "november": 11,
    "des": 12, "desember": 12, "dec": 12,
}

MONTH_LABELS = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]
MONTH_LABELS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

DATE_FORMAT = "%d %b %Y"


def month_labels_active() -> list[str]:
    return MONTH_LABELS_EN if current_lang() == "en" else MONTH_LABELS


def now_local() -> datetime:
    return datetime.now(TZ)


def today_local() -> date:
    return now_local().date()


def to_local(dt_utc: datetime) -> datetime:
    """UTC naive dari database -> datetime lokal (dengan tzinfo)."""
    return dt_utc.replace(tzinfo=timezone.utc).astimezone(TZ)


def to_utc(local_dt: datetime) -> datetime:
    """Datetime lokal -> UTC naive untuk disimpan."""
    if local_dt.tzinfo is None:
        local_dt = local_dt.replace(tzinfo=TZ)
    return local_dt.astimezone(timezone.utc).replace(tzinfo=None)


def now_utc() -> datetime:
    return to_utc(now_local())


def iso_wib(dt: datetime | None) -> str | None:
    """Konversi datetime DB (UTC naive / aware) ke string ISO +07:00 presisi detik."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local = dt.astimezone(TZ).replace(microsecond=0)
    raw = local.strftime("%Y-%m-%dT%H:%M:%S%z")
    if len(raw) >= 5 and raw[-5] in ("+", "-"):
        return f"{raw[:-2]}:{raw[-2:]}"
    return raw


def parse_instant(raw: str | None) -> datetime | None:
    """Terima '...Z' maupun '...+07:00' lalu kembalikan UTC-aware untuk perbandingan LWW."""
    if not raw or not str(raw).strip():
        return None
    norm = str(raw).strip()
    if norm.endswith("Z"):
        norm = norm[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(timezone.utc)


def parse_to_utc_naive(raw: str | None) -> datetime:
    """Parse ISO string (Z atau +07:00 atau naive) menjadi UTC naive."""
    parsed = parse_instant(raw)
    if parsed is None:
        return datetime.now(timezone.utc).replace(tzinfo=None)
    return parsed.replace(tzinfo=None)


def format_dt(dt_utc: datetime | None) -> str:
    if dt_utc is None:
        return "-"
    local = to_local(dt_utc)
    months = month_labels_active()
    return f"{local.day} {months[local.month - 1]} {local.year}, {local:%H.%M}"


def format_date(dt_utc: datetime | None) -> str:
    if dt_utc is None:
        return "-"
    local = to_local(dt_utc)
    months = month_labels_active()
    return f"{local.day} {months[local.month - 1]} {local.year}"


def current_period() -> str:
    """Periode bulan berjalan, format YYYY-MM."""
    return today_local().strftime("%Y-%m")


def valid_period(value: str | None) -> str:
    """Pastikan periode berformat YYYY-MM, kalau tidak pakai bulan ini."""
    if value and len(value) == 7 and value[4] == "-":
        try:
            year, month = int(value[:4]), int(value[5:])
            if 2000 <= year <= 2100 and 1 <= month <= 12:
                return value
        except ValueError:
            pass
    return current_period()


def month_bounds(period: str) -> tuple[datetime, datetime]:
    """Batas awal dan akhir bulan dalam UTC naive."""
    year, month = int(period[:4]), int(period[5:])
    start_local = datetime(year, month, 1, tzinfo=TZ)
    if month == 12:
        end_local = datetime(year + 1, 1, 1, tzinfo=TZ)
    else:
        end_local = datetime(year, month + 1, 1, tzinfo=TZ)
    return to_utc(start_local), to_utc(end_local)


def shift_period(period: str, months: int) -> str:
    """Geser periode beberapa bulan, contoh shift_period("2026-01", -1) -> "2025-12"."""
    year, month = int(period[:4]), int(period[5:])
    total = (year * 12 + (month - 1)) + months
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def period_label(period: str) -> str:
    year, month = int(period[:4]), int(period[5:])
    months = month_labels_active()
    return f"{months[month - 1]} {year}"


def parse_date(raw: str | None, base: date | None = None) -> date | None:
    """Cari tanggal di dalam teks.

    Mendukung: 14/10/2026, 14-10-26, 14 Okt 2026, 2026-10-14,
    serta kata "tadi" dan "kemarin".
    """
    if not raw:
        return None
    text = raw.lower()
    base = base or today_local()

    if "kemarin" in text:
        return base - timedelta(days=1)
    if "tadi" in text or "hari ini" in text:
        return base

    # ISO: 2026-10-14, termasuk timestamp ISO.
    import re

    iso = re.search(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b", text)
    if iso:
        return _safe_date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))

    # Angka dengan pemisah: 14/10/2026, 14-10-26, 14.10.2026
    numeric = re.search(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})\b", text)
    if numeric:
        day, month, year = (int(g) for g in numeric.groups())
        if year < 100:
            year += 2000
        result = _safe_date(year, month, day)
        if result:
            return result

    # Nama bulan: 14 Okt 2026 / 14 Oktober 2026
    named = re.search(r"\b(\d{1,2})\s+([a-z]+)\s+(\d{2,4})\b", text)
    if named:
        month = MONTH_NAMES.get(named.group(2))
        year = int(named.group(3))
        if year < 100:
            year += 2000
        if month:
            return _safe_date(year, month, int(named.group(1)))

    return None


def parse_time(raw: str | None) -> time | None:
    """Normalisasi berbagai format jam OCR menjadi ``datetime.time``.

    Mendukung 18:20, 18:20:15, 18.20, 182015, 1820,
    06:20 PM, 06.20.15pm, serta label seperti ``Time 18:20``.
    """
    if not raw:
        return None
    import re
    text = raw.lower().strip()
    # Separator titik/koma sering terbaca dari receipt sebagai jam.
    match = re.search(
        r"(?<!\d)(\d{1,2})\s*[:.]\s*(\d{2})"
        r"(?:\s*[:.]\s*(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?(?!\d)",
        text,
        re.I,
    )
    if not match:
        # Compact time: 1820 atau 182015. Hindari angka tanggal/nominal.
        match = re.search(r"(?<!\d)(\d{4}|\d{6})\s*(a\.?m\.?|p\.?m\.?)?(?!\d)", text, re.I)
        if not match:
            return None
        digits = match.group(1)
        hour = int(digits[:2])
        minute = int(digits[2:4])
        second = int(digits[4:6]) if len(digits) == 6 else 0
        suffix = match.group(2)
    else:
        hour, minute = int(match.group(1)), int(match.group(2))
        second = int(match.group(3) or 0)
        suffix = match.group(4)
    suffix = suffix.replace(".", "") if suffix else None
    if suffix == "pm" and hour < 12:
        hour += 12
    elif suffix == "am" and hour == 12:
        hour = 0
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return time(hour, minute)
    return None


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def to_local_datetime(day: date, at: time | None = None) -> datetime:
    """Gabungkan tanggal + jam lokal menjadi datetime UTC naive."""
    local = datetime.combine(day, at or now_local().time().replace(microsecond=0), tzinfo=TZ)
    return to_utc(local)


def clamped_day_of_month(year: int, month: int, day: int) -> int:
    """Batasi tanggal ke jumlah hari maksimum di bulan/tahun tersebut."""
    max_day = calendar.monthrange(year, month)[1]
    return max(1, min(int(day), max_day))


def add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    """Geser (year, month) sebesar delta bulan."""
    total = (year * 12 + (month - 1)) + delta
    return total // 12, (total % 12) + 1


def get_cycle_range(reference_date: date, cycle_start_day: int = 1) -> tuple[date, date]:
    """Hitung rentang tanggal (start, end) inklusif untuk siklus gajian aktif."""
    d = max(1, min(31, int(cycle_start_day or 1)))
    y, m = reference_date.year, reference_date.month
    if d == 1:
        return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])

    cur_start_day = clamped_day_of_month(y, m, d)
    cur_start = date(y, m, cur_start_day)
    if reference_date >= cur_start:
        ny, nm = add_months(y, m, 1)
        next_start = date(ny, nm, clamped_day_of_month(ny, nm, d))
        return cur_start, next_start - timedelta(days=1)

    py, pm = add_months(y, m, -1)
    prev_start = date(py, pm, clamped_day_of_month(py, pm, d))
    return prev_start, cur_start - timedelta(days=1)


def cycle_period_key(reference_date: date, cycle_start_day: int = 1) -> str:
    """Kunci YYYY-MM milik tanggal mulai siklus aktif (kompatibel dengan budgets.period)."""
    start, _ = get_cycle_range(reference_date, cycle_start_day)
    return start.strftime("%Y-%m")


def cycle_bounds_for_period(period: str, cycle_start_day: int = 1) -> tuple[date, date]:
    """Konversi kunci YYYY-MM menjadi rentang tanggal siklus (start, end) inklusif."""
    y, m = int(period[:4]), int(period[5:])
    d = max(1, min(31, int(cycle_start_day or 1)))
    if d == 1:
        return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
    start = date(y, m, clamped_day_of_month(y, m, d))
    ny, nm = add_months(y, m, 1)
    next_start = date(ny, nm, clamped_day_of_month(ny, nm, d))
    return start, next_start - timedelta(days=1)


def cycle_utc_bounds(period: str, cycle_start_day: int = 1) -> tuple[datetime, datetime]:
    """Batas UTC naive [start, end) untuk satu siklus gajian YYYY-MM."""
    start_date, end_date = cycle_bounds_for_period(period, cycle_start_day)
    start_utc = to_utc(datetime.combine(start_date, time.min, tzinfo=TZ))
    end_utc = to_utc(datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=TZ))
    return start_utc, end_utc
