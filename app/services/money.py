"""Parsing dan format nominal multi-mata uang (8 mata uang, identik AppCurrency.kt).

Aturan desain:
- Seluruh nominal disimpan sebagai INTEGER di database (display-only, tanpa konversi kurs API).
- Semua uang yang masuk dari input teks harus lewat `parse_amount()` agar tidak ada
  perbedaan tafsir "47.500" vs "47,500".
"""

from __future__ import annotations

from dataclasses import dataclass
import re

from app.i18n import current_currency, current_lang, normalize_lang


@dataclass(frozen=True)
class CurrencySpec:
    code: str
    symbol: str
    name_id: str
    name_en: str
    decimals: int
    thousands_sep: str
    decimal_sep: str
    space_after_symbol: bool

    def display_name(self, lang: str | None = None) -> str:
        active = (normalize_lang(lang) or current_lang()).lower()
        return self.name_en if active == "en" else self.name_id


CURRENCIES: dict[str, CurrencySpec] = {
    "IDR": CurrencySpec("IDR", "Rp", "Rupiah Indonesia", "Indonesian Rupiah", 0, ".", ",", True),
    "USD": CurrencySpec("USD", "$", "Dolar AS", "US Dollar", 2, ",", ".", False),
    "SGD": CurrencySpec("SGD", "S$", "Dolar Singapura", "Singapore Dollar", 2, ",", ".", False),
    "MYR": CurrencySpec("MYR", "RM", "Ringgit Malaysia", "Malaysian Ringgit", 2, ",", ".", True),
    "EUR": CurrencySpec("EUR", "€", "Euro", "Euro", 2, ".", ",", False),
    "GBP": CurrencySpec("GBP", "£", "Pound Inggris", "British Pound", 2, ",", ".", False),
    "JPY": CurrencySpec("JPY", "¥", "Yen Jepang", "Japanese Yen", 0, ",", ".", False),
    "AUD": CurrencySpec("AUD", "A$", "Dolar Australia", "Australian Dollar", 2, ",", ".", False),
}

SUPPORTED_CURRENCY_CODES: tuple[str, ...] = tuple(CURRENCIES.keys())


def normalize_currency_code(code: str | None) -> str | None:
    if code is None:
        return None
    clean = str(code).strip().upper()
    return clean if clean in CURRENCIES else None


def get_currency_spec(code: str | None = None) -> CurrencySpec:
    active = normalize_currency_code(code) or normalize_currency_code(current_currency()) or "IDR"
    return CURRENCIES[active]


# Pengali untuk singkatan yang sering dipakai orang Indonesia.
SUFFIX_MULTIPLIER = {
    "rb": 1_000,
    "ribu": 1_000,
    "k": 1_000,
    "jt": 1_000_000,
    "juta": 1_000_000,
    "m": 1_000_000_000,
}

_SUFFIX_RE = re.compile(r"(ribu|rb|juta|jt|k)$")
_NUMBER_RE = re.compile(r"-?\d[\d.,]*")
_CURRENCY_TOKENS_RE = re.compile(r"(?:idr|usd|sgd|myr|eur|gbp|jpy|aud|rp|s\$|a\$|rm|\$|€|£|¥)")


def _to_number(text: str) -> float:
    """Ubah string angka dengan pemisah ribuan/desimal.

    Aturannya: pemisah yang muncul lebih dari sekali selalu pemisah ribuan,
    dan pemisah dengan tepat 3 digit di belakangnya juga dianggap ribuan.
    """
    s = text
    has_dot = "." in s
    has_comma = "," in s

    if has_dot and has_comma:
        if s.rfind(",") > s.rfind("."):  # 1.500,50 -> desimal koma
            s = s.replace(".", "").replace(",", ".")
        else:  # 1,500.50 -> desimal titik
            s = s.replace(",", "")
    elif has_comma:
        parts = s.split(",")
        if len(parts) > 2 or len(parts[-1]) == 3:
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif has_dot:
        parts = s.split(".")
        if len(parts) > 2 or len(parts[-1]) == 3:
            s = s.replace(".", "")

    return float(s)


def parse_amount(raw: str | int | float | None) -> int | None:
    """Ambil nominal dari teks bebas (dukung Rp/IDR maupun 7 mata uang lain)."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return int(raw)

    text = str(raw).lower().strip()
    text = _CURRENCY_TOKENS_RE.sub("", text)
    text = re.sub(r"\s+", "", text)
    if not text:
        return None

    multiplier = 1
    suffix = _SUFFIX_RE.search(text)
    if suffix:
        head = text[: suffix.start()]
        if re.fullmatch(r"-?\d[\d.,]*", head):
            multiplier = SUFFIX_MULTIPLIER[suffix.group(1)]
            text = head

    match = _NUMBER_RE.search(text)
    if not match:
        return None

    try:
        value = _to_number(match.group(0)) * multiplier
    except ValueError:
        return None
    return int(round(value))


def extract_amount(text: str) -> int | None:
    """Cari nominal paling masuk akal di sebuah kalimat."""
    if not text:
        return None

    with_suffix = re.search(r"\d[\d.,]*\s*(?:ribu|rb|juta|jt|k)\b", text, re.IGNORECASE)
    if with_suffix:
        return parse_amount(with_suffix.group(0))

    candidates = [parse_amount(token) for token in re.findall(r"-?\d[\d.,]*", text)]
    candidates = [c for c in candidates if c]
    if not candidates:
        return None

    big = [c for c in candidates if c >= 100]
    return max(big) if big else candidates[-1]


def format_currency(
    amount: int | float | None,
    currency_code: str | None = None,
    *,
    is_hidden: bool = False,
) -> str:
    """Format nominal sesuai spesifikasi 8 mata uang (identik dengan AppCurrency.kt)."""
    spec = get_currency_spec(currency_code)
    if is_hidden:
        return f"{spec.symbol} ••••••"

    value = int(round(float(amount or 0)))
    sign = "-" if value < 0 else ""
    abs_val = abs(value)

    int_str = f"{abs_val:,}"
    if spec.thousands_sep != ",":
        int_str = int_str.replace(",", spec.thousands_sep)

    if spec.decimals > 0:
        num_str = f"{int_str}{spec.decimal_sep}{'0' * spec.decimals}"
    else:
        num_str = int_str

    spacer = " " if spec.space_after_symbol else ""
    return f"{sign}{spec.symbol}{spacer}{num_str}"


def format_currency_compact(
    amount: int | float | None,
    currency_code: str | None = None,
    *,
    lang: str | None = None,
    is_hidden: bool = False,
) -> str:
    """Format ringkas mata uang: IDR+ID memakai M/jt/rb, lainnya B/M/K."""
    spec = get_currency_spec(currency_code)
    if is_hidden:
        return f"{spec.symbol} •••"

    raw = int(round(float(amount or 0)))
    sign = "-" if raw < 0 else ""
    a = abs(raw)
    active_lang = (normalize_lang(lang) or current_lang()).lower()

    if active_lang == "id" and spec.code == "IDR":
        def _trim3(val: float) -> str:
            s = f"{val:.3f}".replace(".", ",")
            return s.rstrip("0").rstrip(",") if "," in s else s

        if a >= 1_000_000_000:
            body = f"{_trim3(a / 1_000_000_000)} M"
        elif a >= 1_000_000:
            body = f"{_trim3(a / 1_000_000)} jt"
        elif a >= 1_000:
            body = f"{round(a / 1_000)} rb"
        else:
            body = str(a)
        return "0" if body == "0" else f"{sign}{body}"

    def _trim_en(val: float, max_dec: int) -> str:
        s = f"{val:.{max_dec}f}"
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return s

    if a >= 1_000_000_000:
        body = f"{_trim_en(a / 1_000_000_000, 2)}B"
    elif a >= 1_000_000:
        body = f"{_trim_en(a / 1_000_000, 2)}M"
    elif a >= 1_000:
        body = f"{_trim_en(a / 1_000, 1)}K"
    else:
        body = str(a)
    return "0" if body == "0" else f"{sign}{body}"


def format_idr(amount: int | float | None) -> str:
    """Wrapper kompatibel-mundur yang mengikuti mata uang aktif (default IDR)."""
    return format_currency(amount)


def format_idr_compact(amount: int | float | None) -> str:
    """Wrapper ringkas yang mengikuti bahasa & mata uang aktif (default ID/IDR)."""
    return format_currency_compact(amount)
