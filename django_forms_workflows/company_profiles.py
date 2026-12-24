import os
import re
import datetime
import base64
from pathlib import Path
from typing import Any, Optional
from django.conf import settings

ROMAN_MONTHS = ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]

CABANG_CODES = {
    "bali": "DPS",
    "bandung": "BDG",
    "banyumas": "BMS",
    "cirebon": "CRB",
    "jakarta": "JKT",
    "kediri": "KDR",
    "lampung": "LMP",
    "makassar": "MKS",
    "manado": "MND",
    "medan": "MDN",
    "palembang": "PLB",
    "pekanbaru": "PKU",
    "pusat": "PST",
    "r1": "R1",
    "r2": "R2",
    "semarang": "SMG",
    "surabaya": "SBY",
    "tangerang": "TGR",
}

DEFAULT_COURT_JURISDICTION = "Kantor Panitera Pengadilan Negeri Bale Bandung"

BRANCH_COURT_JURISDICTIONS = {
    "bali": DEFAULT_COURT_JURISDICTION,
    "denpasar": DEFAULT_COURT_JURISDICTION,
    "bandung": DEFAULT_COURT_JURISDICTION,
    "banyumas": DEFAULT_COURT_JURISDICTION,
    "cirebon": DEFAULT_COURT_JURISDICTION,
    "jakarta": DEFAULT_COURT_JURISDICTION,
    "kediri": DEFAULT_COURT_JURISDICTION,
    "lampung": DEFAULT_COURT_JURISDICTION,
    "makassar": DEFAULT_COURT_JURISDICTION,
    "manado": DEFAULT_COURT_JURISDICTION,
    "medan": DEFAULT_COURT_JURISDICTION,
    "palembang": DEFAULT_COURT_JURISDICTION,
    "pekanbaru": DEFAULT_COURT_JURISDICTION,
    "pusat": DEFAULT_COURT_JURISDICTION,
    "r1": DEFAULT_COURT_JURISDICTION,
    "r2": DEFAULT_COURT_JURISDICTION,
    "semarang": DEFAULT_COURT_JURISDICTION,
    "surabaya": DEFAULT_COURT_JURISDICTION,
    "tangerang": DEFAULT_COURT_JURISDICTION,
}


def resolve_court_jurisdiction(cabang=None, kota=None, default=None) -> str:
    """
    Resolve legal court jurisdiction (Pengadilan Negeri).
    Berdasarkan standardisasi domisili hukum resmi Royal Group, seluruh SPK (tanpa kecuali)
    menggunakan domisili hukum baku: Kantor Panitera Pengadilan Negeri Bale Bandung.
    Nilai ini independen dari cabang, unit kerja, lokasi customer, maupun alamat toko.
    """
    return DEFAULT_COURT_JURISDICTION


OFFICIAL_BRANDS = {
    "LADY": "Lady Americana",
    "ELITE": "Elite Springbed",
    "SERENITY": "Serenity",
    "ROYAL": "Royal Foam",
    "CLASSIC": "Classic",
}


def parse_brand_list(brand_val: Any) -> list[str]:
    """
    Parse single-brand, comma-separated multi-brand, JSON array string, or Python list
    into a deduplicated list of non-empty brand strings preserving order.
    """
    import json as _json

    if not brand_val:
        return []
    items: list[Any] = []
    if isinstance(brand_val, (list, tuple, set)):
        items = list(brand_val)
    else:
        s = str(brand_val).strip()
        if not s or s in ("-- Select --", "—", "-"):
            return []
        if s.startswith("["):
            try:
                parsed = _json.loads(s)
                if isinstance(parsed, list):
                    items = parsed
                else:
                    items = [s]
            except Exception:
                items = s.split(",")
        else:
            items = s.split(",")

    seen = set()
    result: list[str] = []
    for raw in items:
        clean = str(raw or "").strip()
        if not clean or clean in ("-- Select --", "—", "-"):
            continue
        key = clean.upper()
        if key not in seen:
            seen.add(key)
            result.append(clean)
    return result


def get_primary_brand(brand_val: Any) -> str:
    """Return the first selected brand (or empty string) for single-brand fallbacks."""
    brands = parse_brand_list(brand_val)
    return brands[0] if brands else ""


def _canonicalize_single_brand(single_brand: str, uppercase: bool = True) -> str:
    b = str(single_brand or "").strip().upper()
    if "LADY" in b:
        res = "LADY AMERICANA"
    elif "ELITE" in b:
        res = "ELITE SPRINGBED"
    elif "SERENITY" in b:
        res = "SERENITY"
    elif "ROYAL" in b or "FOAM" in b:
        res = "ROYAL FOAM"
    elif "CLASSIC" in b:
        res = "CLASSIC"
    else:
        res = str(single_brand or "").strip().upper()
    return res if uppercase else res.title()


def format_brand_display(brand_val: Any, uppercase: bool = False, separator: str = ", ") -> str:
    """Format single or multi-brand value into separated display string."""
    brands = parse_brand_list(brand_val)
    if not brands:
        return ""
    if uppercase:
        return separator.join(_canonicalize_single_brand(b, uppercase=True) for b in brands)
    return separator.join(brands)


def format_canonical_brand_name(brand_val: Any) -> str:
    """Format single or multi-brand input into canonical official uppercase display names:
    - LADY AMERICANA
    - ELITE SPRINGBED
    - SERENITY
    - ROYAL FOAM
    - CLASSIC
    Multiple brands are joined with ' & ' (e.g. 'LADY AMERICANA & ELITE SPRINGBED').
    """
    return format_brand_display(brand_val, uppercase=True, separator=" & ")


def calculate_contract_duration(start_val, end_val) -> str:
    """Calculate inclusive contract duration between two dates:
    - 01/01/2025 to 31/12/2025 -> '1 Tahun'
    - 01/01/2025 to 31/01/2026 -> '1 Tahun 1 Bulan'
    - 01/01/2025 to 28/02/2026 -> '1 Tahun 2 Bulan'
    - 01/01/2025 to 31/01/2025 -> '1 Bulan'
    """
    import datetime
    if not start_val or not end_val:
        return ""

    d1 = None
    d2 = None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        if not d1:
            try:
                d1 = datetime.datetime.strptime(str(start_val).strip(), fmt).date()
            except ValueError:
                pass
        if not d2:
            try:
                d2 = datetime.datetime.strptime(str(end_val).strip(), fmt).date()
            except ValueError:
                pass

    if not d1 or not d2 or d2 < d1:
        return ""

    # Inclusive end date: add 1 day
    d2_next = d2 + datetime.timedelta(days=1)

    years = d2_next.year - d1.year
    months = d2_next.month - d1.month
    days = d2_next.day - d1.day

    if days < 0:
        months -= 1
    if months < 0:
        years -= 1
        months += 12

    if years > 0 and months > 0:
        return f"{years} Tahun {months} Bulan"
    elif years > 0:
        return f"{years} Tahun"
    elif months > 0:
        return f"{months} Bulan"
    else:
        return "1 Bulan"


def normalize_contract_duration(durasi_val: str, start_val=None, end_val=None) -> str:
    """Format and normalize contract duration into standard Indonesian legal text:
    - '1 Tahun'
    - '1 Tahun 1 Bulan'
    - '1 Tahun 2 Bulan'
    - '1 Bulan', '6 Bulan', etc.
    """
    if start_val and end_val:
        calc = calculate_contract_duration(start_val, end_val)
        if calc:
            return calc

    d_str = str(durasi_val or "").strip()
    if not d_str or d_str in ("—", "-", "None", "null"):
        return "1 Tahun"

    import re

    # Check for 'X Tahun Y Bulan' or 'X Tahun'
    m_yt_bl = re.match(r"^(\d+)\s*Tahun(?:\s*(\d+)\s*Bulan)?$", d_str, re.IGNORECASE)
    if m_yt_bl:
        y = int(m_yt_bl.group(1))
        b = int(m_yt_bl.group(2)) if m_yt_bl.group(2) else 0
        if y > 0 and b > 0:
            return f"{y} Tahun {b} Bulan"
        elif y > 0:
            return f"{y} Tahun"
        elif b > 0:
            return f"{b} Bulan"

    # Check for pure month 'X Bulan'
    m_bl = re.match(r"^(\d+)\s*Bulan$", d_str, re.IGNORECASE)
    if m_bl:
        total_m = int(m_bl.group(1))
        y = total_m // 12
        rem_m = total_m % 12
        if y > 0 and rem_m > 0:
            return f"{y} Tahun {rem_m} Bulan"
        elif y > 0:
            return f"{y} Tahun"
        else:
            return f"{rem_m} Bulan"

    # Numeric only
    if d_str.isdigit():
        total_m = int(d_str)
        y = total_m // 12
        rem_m = total_m % 12
        if y > 0 and rem_m > 0:
            return f"{y} Tahun {rem_m} Bulan"
        elif y > 0:
            return f"{y} Tahun"
        else:
            return f"{rem_m} Bulan"

    return d_str

OFFICIAL_SUPPORT_COMPONENTS = ["Sewa", "Listrik", "Instore", "Pameran", "Asuransi"]


def parse_komponen_biaya_list(komponen_val) -> list:
    """Parse raw form value (JSON list, Python list, or comma-separated string)
    into a clean list of official support components.
    Only allows 5 official components: Sewa, Listrik, Instore, Pameran, Asuransi.
    """
    if not komponen_val:
        return []

    import json
    raw_items = []
    if isinstance(komponen_val, list):
        raw_items = komponen_val
    elif isinstance(komponen_val, str):
        trimmed = komponen_val.strip()
        if trimmed.startswith("[") and trimmed.endswith("]"):
            try:
                parsed = json.loads(trimmed)
                if isinstance(parsed, list):
                    raw_items = parsed
            except Exception:
                raw_items = [s.strip().strip("'\"") for s in trimmed.strip("[]").split(",") if s.strip()]
        else:
            raw_items = [s.strip().strip("'\"") for s in trimmed.split(",") if s.strip()]

    OFFICIAL_MAP = {
        "sewa": "Sewa",
        "listrik": "Listrik",
        "instore": "Instore",
        "pameran": "Pameran",
        "pajak billboard": "Pajak Billboard",
        "pajak_billboard": "Pajak Billboard",
        "asuransi": "Asuransi",
    }

    clean_items = []
    for item in raw_items:
        key = str(item).strip().lower()
        if key in OFFICIAL_MAP and OFFICIAL_MAP[key] not in clean_items:
            clean_items.append(OFFICIAL_MAP[key])

    return clean_items


def format_komponen_biaya_legal_text(komponen_val) -> str:
    """Format array/string komponen biaya into natural Indonesian legal prose for Pasal 4:
    - 1 item: "sewa"
    - 2 items: "sewa dan listrik"
    - 3+ items: "sewa, listrik, dan instore"
    - All 5 / default: "sewa, listrik, instore, pameran, dan asuransi"
    """
    clean_items = parse_komponen_biaya_list(komponen_val)
    if not clean_items:
        clean_items = ["Sewa", "Listrik", "Instore", "Pameran", "Asuransi"]

    lower_items = [item.lower() for item in clean_items]
    if len(lower_items) == 1:
        return lower_items[0]
    elif len(lower_items) == 2:
        return f"{lower_items[0]} dan {lower_items[1]}"
    else:
        return f"{', '.join(lower_items[:-1])}, dan {lower_items[-1]}"


def calculate_spk_incentive_breakdown(form_data: dict, is_support: bool = False) -> dict:
    """
    Calculate dynamic sales target, reward percentages, PPh 23 deductions, and
    construct the official Indonesian narrative text for SPK Pasal 6 / Pasal 7.
    """
    import json

    if not isinstance(form_data, dict):
        form_data = {}

    # 1. Parse duration & frequency
    durasi_str = str(form_data.get("durasi") or "1 Tahun")
    durasi_num = 12
    m_yt = re.search(r"(\d+)\s*Tahun", durasi_str, re.IGNORECASE)
    m_bl = re.search(r"(\d+)\s*Bulan", durasi_str, re.IGNORECASE)
    if m_yt or m_bl:
        years = int(m_yt.group(1)) if m_yt else 0
        months = int(m_bl.group(1)) if m_bl else 0
        durasi_num = (years * 12) + months
    elif durasi_str.isdigit():
        durasi_num = int(durasi_str)
    elif re.search(r"(\d+)", durasi_str):
        durasi_num = int(re.search(r"(\d+)", durasi_str).group(1))

    freq_bulan = 3 if durasi_num >= 3 else 1

    # 2. Extract monthly target
    target_val = 0.0
    parsed_target = form_data.get("target_incentive")
    if isinstance(parsed_target, str) and parsed_target.strip().startswith("["):
        try:
            parsed_target = json.loads(parsed_target.strip())
        except Exception:
            parsed_target = []

    if isinstance(parsed_target, list) and parsed_target and isinstance(parsed_target[0], dict):
        raw_t = parsed_target[0].get("target_bulanan")
        if raw_t:
            try:
                target_val = float(re.sub(r"[^\d.-]", "", str(raw_t)))
            except Exception:
                pass

    if not target_val and form_data.get("nilai_target"):
        try:
            target_val = float(re.sub(r"[^\d.-]", "", str(form_data.get("nilai_target"))))
        except Exception:
            pass

    target_per_periode = target_val * freq_bulan if target_val else 100000000.0

    # 3. Check tier_support if support promosi
    parsed_tier = form_data.get("tier_support")
    if isinstance(parsed_tier, str) and parsed_tier.strip().startswith("["):
        try:
            parsed_tier = json.loads(parsed_tier.strip())
        except Exception:
            parsed_tier = []

    if is_support:
        # PPh 23 rate for Support Promosi is 2%
        pph_rate_num = 2.0
        pph_rate_str = "2%"

        # Determine reward rate
        pct_num = 5.0
        pct_raw = form_data.get("pct_support_promo")
        if pct_raw is not None and str(pct_raw).strip() != "":
            try:
                pct_num = float(re.sub(r"[^\d.-]", "", str(pct_raw)))
            except Exception:
                pct_num = 5.0
        elif isinstance(parsed_tier, list) and parsed_tier and isinstance(parsed_tier[0], dict):
            raw_sp = parsed_tier[0].get("support_pct")
            if raw_sp is not None:
                try:
                    pct_num = float(re.sub(r"[^\d.-]", "", str(raw_sp)))
                except Exception:
                    pct_num = 5.0

        reward_rate_str = f"{pct_num:g}%"
        reward_nominal = target_per_periode * (pct_num / 100.0)
        pph_nominal = reward_nominal * (pph_rate_num / 100.0)
        netto_nominal = reward_nominal - pph_nominal
    else:
        # PPh 23 rate for Standard is 15%
        pph_rate_num = 15.0
        pph_rate_str = "15%"

        pct_num = 2.5
        if isinstance(parsed_target, list) and parsed_target and isinstance(parsed_target[0], dict) and parsed_target[0].get("incentive_pct"):
            try:
                pct_num = float(re.sub(r"[^\d.-]", "", str(parsed_target[0].get("incentive_pct"))))
            except Exception:
                pass

        reward_rate_str = f"{pct_num:g}%"
        reward_nominal = target_per_periode * (pct_num / 100.0)
        pph_nominal = reward_nominal * (pph_rate_num / 100.0)
        netto_nominal = reward_nominal - pph_nominal

    t_periode_fmt = f"{int(round(target_per_periode)):,}".replace(",", ".")
    rew_nom_fmt = f"{int(round(reward_nominal)):,}".replace(",", ".")
    pph_nom_fmt = f"{int(round(pph_nominal)):,}".replace(",", ".")
    net_nom_fmt = f"{int(round(netto_nominal)):,}".replace(",", ".")

    narasi_paragraf = (
        f"Target penjualan sebesar Rp. {t_periode_fmt} per {freq_bulan} Bulan mendapatkan insentif reward {reward_rate_str} "
        f"dengan estimasi reward sebesar Rp. {rew_nom_fmt} dipotong PPh 23 sebesar {pph_rate_str} (Rp. {pph_nom_fmt}) "
        f"sehingga total netto reward yang diterima sebesar Rp. {net_nom_fmt}."
    )

    return {
        "frekuensi_bulan": str(freq_bulan),
        "target_per_periode": t_periode_fmt,
        "reward_rate": reward_rate_str,
        "reward_rate_num": pct_num,
        "pph_rate": pph_rate_str,
        "pph_rate_num": pph_rate_num,
        "reward_nominal": rew_nom_fmt,
        "pph_nominal": pph_nom_fmt,
        "netto_nominal": net_nom_fmt,
        "narasi_perhitungan_paragraf": narasi_paragraf,
    }


def build_spk_incentive_matrix_data(form_data: dict) -> list:
    """
    Build multi-tier incentive calculation matrix for SPK Pasal 6.
    Extracts tiers from target_incentive grid (or fallback to nilai_target).
    Returns list of dicts with 6 columns data:
    [
        {
            "target_tahunan_fmt": "Rp 3.000.000.000",
            "target_tahunan_num": 3000000000.0,
            "incentive_pct_str": "7%",
            "incentive_pct_num": 7.0,
            "incentive_val_fmt": "210.000.000",
            "incentive_val_num": 210000000.0,
            "pph_pct_str": "15%",
            "pph_pct_num": 15.0,
            "pph_val_fmt": "31.500.000",
            "pph_val_num": 31500000.0,
            "netto_val_fmt": "178.500.000",
            "netto_val_num": 178500000.0,
        },
        ...
    ]
    """
    import json
    if not isinstance(form_data, dict):
        form_data = {}

    parsed_target = form_data.get("target_incentive")
    if isinstance(parsed_target, str) and parsed_target.strip().startswith("["):
        try:
            parsed_target = json.loads(parsed_target.strip())
        except Exception:
            parsed_target = []

    rows_data = []
    if isinstance(parsed_target, list) and parsed_target:
        for r in parsed_target:
            if not isinstance(r, dict):
                continue
            raw_tb = r.get("target_bulanan", 0)
            try:
                t_bln = float(re.sub(r"[^\d.-]", "", str(raw_tb)) or 0)
            except Exception:
                t_bln = 0.0

            raw_inc = r.get("incentive_pct", 0)
            try:
                inc_pct = float(re.sub(r"[^\d.-]", "", str(raw_inc)) or 0)
            except Exception:
                inc_pct = 0.0

            # Annual target = monthly * 12
            target_tahunan = t_bln * 12.0
            inc_val = target_tahunan * (inc_pct / 100.0)
            pph_pct = 15.0
            pph_val = inc_val * (pph_pct / 100.0)
            netto_val = inc_val - pph_val

            rows_data.append({
                "target_tahunan_fmt": f"Rp {int(round(target_tahunan)):,}".replace(",", "."),
                "target_tahunan_num": target_tahunan,
                "incentive_pct_str": f"{inc_pct:g}%",
                "incentive_pct_num": inc_pct,
                "incentive_val_fmt": f"{int(round(inc_val)):,}".replace(",", "."),
                "incentive_val_num": inc_val,
                "pph_pct_str": f"{pph_pct:g}%",
                "pph_pct_num": pph_pct,
                "pph_val_fmt": f"{int(round(pph_val)):,}".replace(",", "."),
                "pph_val_num": pph_val,
                "netto_val_fmt": f"{int(round(netto_val)):,}".replace(",", "."),
                "netto_val_num": netto_val,
            })

    # Fallback if no target rows available
    if not rows_data:
        raw_nt = form_data.get("nilai_target", 250000000.0)
        try:
            t_bln = float(re.sub(r"[^\d.-]", "", str(raw_nt)) or 250000000.0)
        except Exception:
            t_bln = 250000000.0
        target_tahunan = t_bln * 12.0
        inc_pct = 7.0
        inc_val = target_tahunan * (inc_pct / 100.0)
        pph_pct = 15.0
        pph_val = inc_val * (pph_pct / 100.0)
        netto_val = inc_val - pph_val

        rows_data.append({
            "target_tahunan_fmt": f"Rp {int(round(target_tahunan)):,}".replace(",", "."),
            "target_tahunan_num": target_tahunan,
            "incentive_pct_str": f"{inc_pct:g}%",
            "incentive_pct_num": inc_pct,
            "incentive_val_fmt": f"{int(round(inc_val)):,}".replace(",", "."),
            "incentive_val_num": inc_val,
            "pph_pct_str": f"{pph_pct:g}%",
            "pph_pct_num": pph_pct,
            "pph_val_fmt": f"{int(round(pph_val)):,}".replace(",", "."),
            "pph_val_num": pph_val,
            "netto_val_fmt": f"{int(round(netto_val)):,}".replace(",", "."),
            "netto_val_num": netto_val,
        })

    return rows_data



COMPANY_PROFILES = {
    "PT ANUGRAH CEMERLANG ABADI": {
        "short_code": "ACA",
        "display_name": "PT. ANUGRAH CEMERLANG ABADI",
        "director_name": "Alvin Steven",
        "director_title": "Direktur",
        "factory_address": "Jl. Industri Raya No. 8 RT 003 RW 004 Budi Mulya Cikupa Kab Tangerang Banten 15710",
        "bank_name": "BCA Cimahi – Bandung",
        "bank_account_no": "139 9183 888 (IDR)",
        "bank_account_name": "PT. ANUGRAH CEMERLANG ABADI",
        "court_jurisdiction": DEFAULT_COURT_JURISDICTION,
        "logo_filename": "aca.png",
    },
    "PT BANGUN CIPTA PRIMATARA": {
        "short_code": "BCP",
        "display_name": "PT. BANGUN CIPTA PRIMATARA",
        "director_name": "Alvin Steven",
        "director_title": "Direktur",
        "factory_address": "Kawasan Industri Gandasari, Jl. Raya Industri No. 12, Tangerang",
        "bank_name": "BCA Cimahi – Bandung",
        "bank_account_no": "139.9888.777 (IDR)",
        "bank_account_name": "PT. BANGUN CIPTA PRIMATARA",
        "court_jurisdiction": DEFAULT_COURT_JURISDICTION,
        "logo_filename": "bcp.png",
    },
    "PT BESTARI MULIA": {
        "short_code": "BM",
        "display_name": "PT. BESTARI MULIA",
        "director_name": "Alvin Steven",
        "director_title": "Direktur",
        "factory_address": "Jl. Industri Raya Keboharan KM 25 Keboharan Krian, Kab Sidoarjo Jawa Timur 61262",
        "bank_name": "BCA Cimahi – Bandung",
        "bank_account_no": "139 8075 888 (IDR)",
        "bank_account_name": "PT. BESTARI MULIA",
        "court_jurisdiction": DEFAULT_COURT_JURISDICTION,
        "logo_filename": "bm.png",
    },
    "PT CEMERLANG ABADI MULIA": {
        "short_code": "CAM",
        "display_name": "PT. CEMERLANG ABADI MULIA",
        "director_name": "Alvin Steven",
        "director_title": "Direktur",
        "factory_address": "Jl. Industri Raya No. 8 RT 003 RW 004 Budi Mulya Cikupa Kab Tangerang Banten 15710",
        "bank_name": "BCA Cimahi – Bandung",
        "bank_account_no": "139 9183 888 (IDR)",
        "bank_account_name": "PT. CEMERLANG ABADI MULIA",
        "court_jurisdiction": DEFAULT_COURT_JURISDICTION,
        "logo_filename": "cam.png",
    },
    "PT ROYAL ABADI SEJAHTERA": {
        "short_code": "RAS",
        "display_name": "PT. ROYAL ABADI SEJAHTERA",
        "director_name": "Alvin Steven",
        "director_title": "Direktur",
        "factory_address": "Jl. Raya Cimareme No. 275 Cimareme, Ngamprah Kabupaten Bandung Barat, Jawa Barat 40552",
        "bank_name": "BCA Cimahi – Bandung",
        "bank_account_no": "139 8826 999 (IDR)",
        "bank_account_name": "PT. ROYAL ABADI SEJAHTERA",
        "court_jurisdiction": DEFAULT_COURT_JURISDICTION,
        "logo_filename": "ras.png",
    },
}

BRAND_DISCOUNT_RULES = {
    "LADY": {"md1": "40%", "md2": "10%", "mtop": "5%", "mtop_ket": "TOP"},
    "ELITE": {"md1": "40%", "md2": "10%", "mtop": "5%", "mtop_ket": "TOP"},
    "SERENITY": {"md1": "40%", "md2": "5.5%", "mtop": "5%", "mtop_ket": "TOP"},
    "CLASSIC": {"md1": "40%", "md2": "5.5%", "mtop": "5%", "mtop_ket": "TOP"},
    "ROYAL": {"md1": "30%", "md2": "4%", "mtop": "—", "mtop_ket": "—"},
}


def get_brand_default_discount_rows(brand_name: str) -> list:
    """Return default 3 fixed discount rows (MD1, MD2, MTOP) for a given brand."""
    b = str(brand_name or "").strip().upper()
    rule = BRAND_DISCOUNT_RULES["LADY"]
    if "ROYAL" in b or "FOAM" in b:
        rule = BRAND_DISCOUNT_RULES["ROYAL"]
    elif "SERENITY" in b:
        rule = BRAND_DISCOUNT_RULES["SERENITY"]
    elif "CLASSIC" in b:
        rule = BRAND_DISCOUNT_RULES["CLASSIC"]
    elif "ELITE" in b:
        rule = BRAND_DISCOUNT_RULES["ELITE"]
    elif "LADY" in b:
        rule = BRAND_DISCOUNT_RULES["LADY"]

    mtop_tipe = "—" if str(rule["mtop"] or "").strip() in ("", "—", "-") else "Persentase"
    return [
        {"komponen": "MD1", "nilai": rule["md1"], "tipe": "Persentase", "keterangan": "—"},
        {"komponen": "MD2", "nilai": rule["md2"], "tipe": "Persentase", "keterangan": "—"},
        {"komponen": "MTOP", "nilai": rule["mtop"], "tipe": mtop_tipe, "keterangan": rule["mtop_ket"]},
    ]


DISCOUNT_TOP_NOTE = (
    "Catatan: Discount TOP berlaku jika pembayaran dilakukan sesuai jangka waktu "
    "yang ditentukan pada Bab Tata Cara Pembayaran. Jika melebihi maka diskon TOP tidak berlaku."
)


def is_tier_exclude_ppn(value: Any, default: bool = True) -> bool:
    """
    Normalize a target_incentive tier's exclude_ppn flag.
    - Missing / None / empty string (legacy rows) safely defaults to `default` (True -> Exclude PPN).
    - Explicit False / 'false' / 0 / '0' / 'off' / 'no' returns False (Include PPN).
    """
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s in ("false", "0", "off", "no", "include", "include ppn"):
        return False
    if s in ("true", "1", "on", "yes", "exclude", "exclude ppn"):
        return True
    return default


def summarize_target_pajak_label(target_rows: Any) -> str:
    """Summarize tax policy across target_incentive tiers for display headers/metadata."""
    if not isinstance(target_rows, list) or not target_rows:
        return "Exclude PPN"
    flags = {
        is_tier_exclude_ppn(r.get("exclude_ppn"), default=True)
        for r in target_rows
        if isinstance(r, dict)
    }
    if not flags or flags == {True}:
        return "Exclude PPN"
    if flags == {False}:
        return "Include PPN"
    return "Exclude PPN / Include PPN (per tier)"


def _normalize_inline_discount_value(raw_val: Any, tipe: str = "Persentase") -> str:
    """
    Format a discount row value for inline Pasal 5 display.
    Returns "" when the value is empty, '—', '-', or numerically <= 0.
    Preserves decimals such as '5.5%' without truncation or rounding.
    """
    if raw_val is None:
        return ""
    s = str(raw_val).strip()
    if not s or s in ("—", "-"):
        return ""

    tipe_low = str(tipe or "").strip().lower()
    is_nominal = ("nominal" in tipe_low) or ("rp" in s.lower() and "%" not in s)
    if is_nominal:
        cleaned = re.sub(r"[^\d.,-]", "", s)
        # Indonesian thousands separator handling (e.g. 50.000 or 1.250.000,00)
        if "," in cleaned and "." in cleaned:
            cleaned = cleaned.replace(".", "").replace(",", ".")
        elif cleaned.count(".") >= 1 and "," not in cleaned:
            parts = cleaned.split(".")
            if all(len(p) == 3 for p in parts[1:]):
                cleaned = "".join(parts)
        elif "," in cleaned:
            cleaned = cleaned.replace(",", ".")
        try:
            num = float(cleaned)
        except (ValueError, TypeError):
            return s
        if num <= 0:
            return ""
        return f"Rp {int(round(num)):,}".replace(",", ".")

    # Percentage value
    pct_str = s.replace("%", "").replace(" ", "").replace(",", ".")
    pct_str = re.sub(r"[^\d.-]", "", pct_str)
    if not pct_str:
        return ""
    try:
        num = float(pct_str)
    except (ValueError, TypeError):
        return f"{pct_str}%"
    if num <= 0:
        return ""
    # Strip trailing ".0" only for whole-number strings like "5.0" while preserving "5.5"
    if pct_str.endswith(".0"):
        pct_str = pct_str[:-2]
    return f"{pct_str}%"


def format_discount_scheme_inline(discount_data: Any, brand: str = "") -> str:
    """
    Format discount_scheme JSON/list into the single-line inline Pasal 5 text (Option B):
      - Mandatory (always rendered, in order): MD1, MD2, MTOP (TOP), MD4 (Special Price), MTHMT (thematic)
      - Optional (only rendered if present in discount_data): MPRTO (Pareto), MLCD (tambahan)
      - Any legacy/custom extra component outside the 7 canonical keys is preserved at the end.
    Separator: ' + ' (no space before '%', no '—', no double '+', no trailing '+').
    """
    import json

    parsed = discount_data
    if isinstance(parsed, str):
        stripped = parsed.strip()
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except Exception:
                parsed = []
        else:
            parsed = []
    if not isinstance(parsed, list):
        parsed = []

    brand_defaults = {
        r["komponen"].upper(): r for r in get_brand_default_discount_rows(brand)
    }

    rows_by_key: dict[str, dict] = {}
    extras: list[tuple[str, str]] = []
    canonical_keys = {"MD1", "MD2", "MTOP", "MD4", "MTHMT", "MPRTO", "MLCD"}

    for item in parsed:
        if not isinstance(item, dict):
            continue
        raw_k = str(item.get("komponen") or "").strip()
        k_up = raw_k.upper()
        if k_up == "MD3":
            k_up = "MTOP"
        elif k_up in ("THEMATIC", "MTHT"):
            k_up = "MTHMT"

        if k_up in canonical_keys:
            rows_by_key[k_up] = item
        elif raw_k:
            val_fmt = _normalize_inline_discount_value(item.get("nilai"), item.get("tipe") or "Persentase")
            extras.append((raw_k, val_fmt))

    parts: list[str] = []

    # 1. MD1 & MD2: value only (fallback to brand default if absent)
    for k in ("MD1", "MD2"):
        row = rows_by_key.get(k) or brand_defaults.get(k) or {}
        val_fmt = _normalize_inline_discount_value(row.get("nilai"), row.get("tipe") or "Persentase")
        if val_fmt:
            parts.append(val_fmt)

    # 2. Mandatory labeled components (always shown)
    mandatory_labeled = [
        ("MTOP", "TOP", True),            # fallback to brand default when absent
        ("MD4", "Special Price", False),
        ("MTHMT", "Program Tematik yang berlaku", False),
    ]
    for k, label, use_brand_default in mandatory_labeled:
        row = rows_by_key.get(k)
        if row is None and use_brand_default:
            row = brand_defaults.get(k)
        val_fmt = _normalize_inline_discount_value(
            (row or {}).get("nilai"),
            (row or {}).get("tipe") or "Persentase",
        )
        parts.append(f"{val_fmt} ({label})" if val_fmt else label)

    # 3. Optional checkbox components (Option B: render ONLY if key exists in parsed JSON)
    optional_labeled = [
        ("MPRTO", "Pareto"),
        ("MLCD", "tambahan"),
    ]
    for k, label in optional_labeled:
        if k in rows_by_key:
            row = rows_by_key[k]
            val_fmt = _normalize_inline_discount_value(row.get("nilai"), row.get("tipe") or "Persentase")
            parts.append(f"{val_fmt} ({label})" if val_fmt else label)

    # 4. Preserve any custom/unknown legacy rows at the end
    for raw_label, val_fmt in extras:
        parts.append(f"{val_fmt} ({raw_label})" if val_fmt else raw_label)

    return " + ".join(p for p in parts if p)



def normalize_company_key(company_name: str, brand: str = "", user=None) -> str:
    """Normalize user, form input, brand, or user profile to canonical company key."""
    # 1. Direct company name check if provided
    if company_name and str(company_name).strip() not in ("", "-- Select --", "—"):
        c_upper = str(company_name).strip().upper()
        if any(k in c_upper for k in ["PRIMATARA", "BANGUN CIPTA", "BCP"]):
            return "PT BANGUN CIPTA PRIMATARA"
        if any(k in c_upper for k in ["BESTARI", "BESTARI MULIA", "BM"]):
            return "PT BESTARI MULIA"
        if any(k in c_upper for k in ["ABADI MULIA", "CEMERLANG ABADI MULIA", "CAM"]):
            return "PT CEMERLANG ABADI MULIA"
        if any(k in c_upper for k in ["SEJAHTERA", "RAS", "ROYAL", "FOAM", "CLASSIC"]):
            return "PT ROYAL ABADI SEJAHTERA"
        if any(k in c_upper for k in ["ANUGRAH", "ANUGERAH", "ACA", "CEMERLAH"]):
            return "PT ANUGRAH CEMERLANG ABADI"

    # 2. User or submitter profile & groups check if user provided (prioritize actual user affiliation)
    candidates = []
    if user:
        ep = getattr(user, "employee_profile", None)
        if ep and getattr(ep, "company", None):
            candidates.append(str(ep.company))
        if hasattr(user, "groups"):
            try:
                for g in user.groups.all():
                    candidates.append(str(g.name))
            except Exception:
                pass

    joined = " ".join(candidates).strip().upper()
    if any(k in joined for k in ["PRIMATARA", "BANGUN CIPTA", "BCP"]):
        return "PT BANGUN CIPTA PRIMATARA"
    if any(k in joined for k in ["BESTARI", "BESTARI MULIA", "BM"]):
        return "PT BESTARI MULIA"
    if any(k in joined for k in ["ABADI MULIA", "CEMERLANG ABADI MULIA", "CAM"]):
        return "PT CEMERLANG ABADI MULIA"
    if any(k in joined for k in ["SEJAHTERA", "RAS", "ROYAL", "FOAM", "CLASSIC"]):
        return "PT ROYAL ABADI SEJAHTERA"
    if any(k in joined for k in ["ANUGRAH", "ANUGERAH", "ACA", "CEMERLAH"]):
        return "PT ANUGRAH CEMERLANG ABADI"

    # 3. Brand check fallback if company not determined by input or user profile (use primary/first brand)
    primary_brand = get_primary_brand(brand)
    if primary_brand:
        b_upper = primary_brand.strip().upper()
        if any(k in b_upper for k in ["LADY", "ELITE", "SERENITY", "ACA", "ANUGRAH"]):
            return "PT ANUGRAH CEMERLANG ABADI"
        if any(k in b_upper for k in ["BESTARI", "BM"]):
            return "PT BESTARI MULIA"
        if any(k in b_upper for k in ["ROYAL", "FOAM", "CLASSIC", "RAS", "SEJAHTERA"]):
            return "PT ROYAL ABADI SEJAHTERA"
        if any(k in b_upper for k in ["PRIMATARA", "BCP"]):
            return "PT BANGUN CIPTA PRIMATARA"
        if any(k in b_upper for k in ["CAM", "ABADI MULIA"]):
            return "PT CEMERLANG ABADI MULIA"

    return "PT ROYAL ABADI SEJAHTERA"


COMPANY_BANK_CACHE_KEY = "rw:company_bank_accounts:v1"
COMPANY_BANK_CACHE_TTL = 3600


def invalidate_company_bank_cache() -> None:
    """Clear cached company bank account master data."""
    try:
        from django.core.cache import cache
        cache.delete(COMPANY_BANK_CACHE_KEY)
    except Exception:
        pass


def _fallback_company_bank_accounts_map() -> dict:
    """Build bank account map from hardcoded COMPANY_PROFILES fallback constant."""
    result = {}
    for comp_name, prof in COMPANY_PROFILES.items():
        canon_name = str(comp_name).strip().upper()
        code = str(prof.get("short_code") or "").strip().upper()
        bank_name = prof.get("bank_name", "")
        bank_account_no = prof.get("bank_account_no", "")
        bank_account_name = prof.get("bank_account_name", "")
        result[canon_name] = {
            "code": code,
            "company_name": canon_name,
            "bank_name": bank_name,
            "bank_account_no": bank_account_no,
            "bank_account_name": bank_account_name,
            "full_text": f"{bank_name} {bank_account_no} a/n {bank_account_name}",
            "is_default": code == "RAS",
        }
    return result


def get_company_bank_accounts_map() -> dict:
    """
    Return active CompanyBankAccount rows keyed by canonical uppercase company_name.
    Cached via Django cache and invalidated by signals on save/delete.
    Safely falls back to COMPANY_PROFILES if table is empty or unavailable.
    """
    try:
        from django.core.cache import cache
        cached = cache.get(COMPANY_BANK_CACHE_KEY)
        if isinstance(cached, dict) and cached:
            return cached
    except Exception:
        cache = None

    bank_map = {}
    try:
        from .models import CompanyBankAccount
        rows = list(
            CompanyBankAccount.objects.filter(is_active=True).order_by(
                "-is_default", "company_name"
            )
        )
        for row in rows:
            canon_name = str(row.company_name).strip().upper()
            bank_map[canon_name] = {
                "code": str(row.code).strip().upper(),
                "company_name": canon_name,
                "bank_name": row.bank_name,
                "bank_account_no": row.bank_account_no,
                "bank_account_name": row.bank_account_name,
                "full_text": f"{row.bank_name} {row.bank_account_no} a/n {row.bank_account_name}",
                "is_default": bool(row.is_default),
            }
    except Exception:
        bank_map = {}

    if not bank_map:
        return _fallback_company_bank_accounts_map()

    try:
        from django.core.cache import cache
        cache.set(COMPANY_BANK_CACHE_KEY, bank_map, COMPANY_BANK_CACHE_TTL)
    except Exception:
        pass
    return bank_map


def _apply_bank_master_overlay(key: str, base_prof: dict) -> dict:
    """Overlay bank account fields from master DB (or fallback) onto company profile dict."""
    prof = dict(base_prof)
    bank_map = get_company_bank_accounts_map()
    bank_row = bank_map.get(str(key).strip().upper())
    if bank_row:
        prof["bank_name"] = bank_row["bank_name"]
        prof["bank_account_no"] = bank_row["bank_account_no"]
        prof["bank_account_name"] = bank_row["bank_account_name"]
    return prof


def get_company_bank_accounts_frontend_payload() -> dict:
    """Return JSON-serializable payload of active company bank accounts for form_submit."""
    bank_map = get_company_bank_accounts_map()
    accounts = sorted(
        bank_map.values(),
        key=lambda item: (not item.get("is_default", False), item.get("company_name", "")),
    )
    default_code = "RAS"
    for item in accounts:
        if item.get("is_default"):
            default_code = item.get("code") or "RAS"
            break
    return {
        "accounts": accounts,
        "default_code": default_code,
    }


def resolve_company_profile(form_data=None, submission=None, user=None) -> dict:
    """
    Resolve corporate profile comprehensively:
    1. Check submission.form_data['perusahaan']
    2. Check submission.form_data['brand']
    3. Check submission.submitter or user employee_profile & groups
    """
    fd = form_data or (submission.form_data if submission else {}) or {}
    company_val = fd.get("perusahaan", "")
    brand_val = fd.get("brand", "")
    active_user = user or (submission.submitter if submission else None)

    key = normalize_company_key(company_val, brand=brand_val, user=active_user)
    base_prof = COMPANY_PROFILES.get(key, COMPANY_PROFILES["PT ANUGRAH CEMERLANG ABADI"])
    prof = _apply_bank_master_overlay(key, base_prof)
    cabang_val = fd.get("cabang")
    kota_val = fd.get("kota") or fd.get("kota_penandatanganan")
    prof["court_jurisdiction"] = resolve_court_jurisdiction(
        cabang=cabang_val,
        kota=kota_val,
        default=prof.get("court_jurisdiction")
    )
    return prof


def get_company_profile(company_name: str = "", submission=None, user=None) -> dict:
    """Get company profile dictionary with fallback to ACA."""
    if submission or user:
        fd = {"perusahaan": company_name} if company_name else None
        return resolve_company_profile(form_data=fd, submission=submission, user=user)
    key = normalize_company_key(company_name)
    base_prof = COMPANY_PROFILES.get(key, COMPANY_PROFILES["PT ANUGRAH CEMERLANG ABADI"])
    return _apply_bank_master_overlay(key, base_prof)


def get_company_logo_abs_path(company_name: str = "", submission=None, user=None) -> str:
    """Get absolute file path of company logo PNG."""
    profile = get_company_profile(company_name, submission=submission, user=user)
    fname = profile.get("logo_filename", "aca.png")
    
    # Try static dirs
    candidates = [
        os.path.join(settings.BASE_DIR, "static", "images", "logos", fname),
        os.path.join(settings.BASE_DIR, "django_forms_workflows", "static", "django_forms_workflows", "img", "logos", fname),
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return candidates[0]


def get_company_logo_data_uri(company_name: str = "", submission=None, user=None) -> str:
    """Get base64 data URI of company logo for robust HTML/WeasyPrint/preview embedding."""
    abs_path = get_company_logo_abs_path(company_name, submission=submission, user=user)
    if os.path.exists(abs_path):
        try:
            with open(abs_path, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("utf-8")
                return f"data:image/png;base64,{b64}"
        except Exception:
            pass
    return ""


def get_company_logo_html(company_name: str = "", max_height: int = 50, submission=None, user=None) -> str:
    """Generate high-resolution <img> tag for Kop Surat logo."""
    data_uri = get_company_logo_data_uri(company_name, submission=submission, user=user)
    profile = get_company_profile(company_name, submission=submission, user=user)
    short_code = profile.get("short_code", "Logo")
    if data_uri:
        return (
            f'<img src="{data_uri}" alt="{short_code} Logo" '
            f'style="max-height: {max_height}px; width: auto; object-fit: contain; display: inline-block; margin: 0 auto 6px auto;" />'
        )
    return ""


def format_official_spk_number(
    nomor,
    brand=None,
    cabang=None,
    date_val=None,
    company_profile=None,
    perusahaan=None,
    submission_id=None,
    doc_prefix: str = "SK",
    **kwargs,
) -> str:
    """
    Format official SPK number (without brand segment):
    {SEQ:3}/SK-{KODE_PT}/{CABANG}/{BULAN_ROMAWI}/{TAHUN}
    Examples:
      005/SK-RAS/TANGERANG/X/2026
      005/SK-RAS/PUSAT/XII/2026
    """
    import datetime

    # Support dictionary passed as first argument
    if isinstance(nomor, dict):
        f_data = nomor
        nomor = f_data.get("nomor_spk") or f_data.get("sequence") or submission_id or 1
        brand = brand or f_data.get("brand")
        cabang = cabang or f_data.get("cabang")
        perusahaan = perusahaan or f_data.get("perusahaan")
    if not date_val:
        date_val = datetime.date.today()
    elif isinstance(date_val, datetime.datetime):
        date_val = date_val.date()

    # Nomor SPK 3 digit (001, 002, 010)
    try:
        n_int = int(nomor)
        nomor_str = f"{n_int:03d}"
    except (ValueError, TypeError):
        nomor_str = str(nomor or "001").replace("No.", "").strip()
        if not nomor_str or nomor_str == "____":
            nomor_str = "001"
        elif nomor_str.isdigit():
            nomor_str = f"{int(nomor_str):03d}"

    # Resolve company profile / short_code
    prof = company_profile
    if not prof:
        f_data = {}
        if perusahaan:
            f_data["perusahaan"] = perusahaan
        if brand:
            f_data["brand"] = get_primary_brand(brand) or brand
        if cabang:
            f_data["cabang"] = cabang
        prof = resolve_company_profile(form_data=f_data)

    pt_code = prof.get("short_code", "RAS") if isinstance(prof, dict) else "RAS"

    # Cabang in UPPERCASE (e.g. TANGERANG, BANDUNG, PUSAT)
    cabang_str = str(cabang or "PUSAT").strip().upper().replace(" ", "")
    if not cabang_str or cabang_str == "—" or cabang_str == "-":
        cabang_str = "PUSAT"

    # Month in Roman Numerals (I..XII)
    m_int = date_val.month if 1 <= date_val.month <= 12 else 1
    m_roman = ROMAN_MONTHS[m_int] if m_int < len(ROMAN_MONTHS) else "X"
    y_str = str(date_val.year)

    prefix = str(doc_prefix or "SK").strip().upper()
    return f"{nomor_str}/{prefix}-{pt_code}/{cabang_str}/{m_roman}/{y_str}"


def format_official_cl_number(
    nomor,
    brand=None,
    cabang=None,
    date_val=None,
    company_profile=None,
    perusahaan=None,
    submission_id=None,
    address_number=None,
    **kwargs,
) -> str:
    """
    Format official Release Credit Limit number:
    {SEQ:3}/CL-{KODE_PT}/{CABANG}/{ADDRESS_NUMBER_JDE}/{BULAN_ROMAWI}/{TAHUN}
    Example: 013/CL-ACA/PUSAT/12345678/XII/2026
    """
    import datetime as _dt
    import re as _re

    if address_number is not None and str(address_number).strip():
        if date_val is None:
            date_val = _dt.date.today()
        elif isinstance(date_val, _dt.datetime):
            date_val = date_val.date()

        try:
            nomor_int = int(nomor)
        except (ValueError, TypeError):
            nomor_int = 1
        nomor_str = f"{nomor_int:03d}"

        prof = company_profile
        if not prof:
            f_data = {}
            if perusahaan:
                f_data["perusahaan"] = perusahaan
            if cabang:
                f_data["cabang"] = cabang
            prof = resolve_company_profile(form_data=f_data)

        pt_code = prof.get("short_code", "ACA") if isinstance(prof, dict) else "ACA"

        cabang_str = str(cabang or "PUSAT").strip().upper().replace(" ", "")
        if not cabang_str or cabang_str in ("—", "-"):
            cabang_str = "PUSAT"

        addr_clean = _re.sub(r"[^A-Za-z0-9_-]", "", str(address_number).strip()).upper()
        if not addr_clean:
            addr_clean = "0"

        m_int = date_val.month if 1 <= date_val.month <= 12 else 1
        m_roman = ROMAN_MONTHS[m_int] if m_int < len(ROMAN_MONTHS) else "X"
        y_str = str(date_val.year)
        return f"{nomor_str}/CL-{pt_code}/{cabang_str}/{addr_clean}/{m_roman}/{y_str}"

    return format_official_spk_number(
        nomor=nomor,
        brand=brand,
        cabang=cabang,
        date_val=date_val,
        company_profile=company_profile,
        perusahaan=perusahaan,
        submission_id=submission_id,
        doc_prefix="CL",
        **kwargs,
    )


def get_next_spk_sequence(
    cabang: str,
    brand: Optional[str] = None,
    perusahaan: Optional[str] = None,
    year: Optional[int] = None,
    form_slug: str = "permohonan-kontrak",
    exclude_submission_id: Optional[int] = None,
    company_profile: Optional[dict] = None,
) -> int:
    """
    Menghitung nomor urut sequence SPK berikutnya terisolasi berbasis kombinasi:
    Cabang + Entitas Perusahaan + Tahun Kalender SPK (tanpa segmen Brand untuk
    permohonan-kontrak agar nomor SPK multi-brand tetap unik).
    Format SPK: {SEQ:3}/SK-{PT}/{CABANG}/{ROMAN_MONTH}/{YEAR}

    Nomor urut = MAX(sequence) + 1 untuk kombinasi tersebut (membaca baik
    nomor format lama ber-brand maupun format baru tanpa brand).
    """
    import datetime
    import re
    from django.apps import apps

    if not year:
        year = datetime.date.today().year

    if not cabang:
        cabang = "PUSAT"

    cabang_clean = str(cabang).strip().upper().replace(" ", "")

    # For permohonan-kontrak, brand is no longer part of SPK number so sequence
    # MUST be scoped strictly by Cabang + PT + Tahun to prevent duplicate SPK numbers.
    brand_clean = None
    if brand and form_slug != "permohonan-kontrak":
        b_str = get_primary_brand(brand).upper()
        if "LADY" in b_str:
            brand_clean = "LADY"
        elif "ROYAL" in b_str or "FOAM" in b_str:
            brand_clean = "ROYAL"
        elif "SERENITY" in b_str:
            brand_clean = "SERENITY"
        elif "ELITE" in b_str:
            brand_clean = "ELITE"
        elif "CLASSIC" in b_str:
            brand_clean = "CLASSIC"
        else:
            brand_clean = b_str.split()[0] if b_str else None

    # Resolve PT code
    pt_code = None
    if company_profile and isinstance(company_profile, dict):
        pt_code = company_profile.get("short_code")
    elif perusahaan or brand or cabang:
        prof = resolve_company_profile(form_data={"cabang": cabang, "brand": brand, "perusahaan": perusahaan})
        if prof and isinstance(prof, dict):
            pt_code = prof.get("short_code")

    try:
        FormSubmission = apps.get_model("django_forms_workflows", "FormSubmission")
        FormDefinition = apps.get_model("django_forms_workflows", "FormDefinition")
    except Exception:
        return 1

    try:
        form_def = FormDefinition.objects.filter(slug=form_slug).first()
        if not form_def:
            return 1
    except Exception:
        return 1

    submissions = FormSubmission.objects.filter(form_definition=form_def).exclude(status__in=["draft", "withdrawn"])
    if exclude_submission_id:
        submissions = submissions.exclude(id=exclude_submission_id)

    max_seq = 0
    for sub in submissions:
        data = sub.form_data or {}
        spk_str = str(
            data.get("nomor_spk")
            or data.get("no_pengajuan")
            or data.get("nomor_pengajuan")
            or ""
        ).strip()
        if not spk_str or "OTOMATIS" in spk_str.upper() or "____" in spk_str:
            continue

        created_year = sub.created_at.year if sub.created_at else year
        # Pastikan dokumen bertanggal tahun yang sama
        if str(year) not in spk_str and created_year != year:
            continue

        # Cocokkan cabang
        sub_cabang = str(data.get("cabang") or "").strip().upper().replace(" ", "")
        cabang_matches = (sub_cabang == cabang_clean) or (f"/{cabang_clean}/" in spk_str.upper())
        if not cabang_matches:
            continue

        # Cocokkan brand (jika brand_clean ditentukan)
        if brand_clean:
            sub_brand = str(data.get("brand") or "").strip().upper()
            brand_matches = (brand_clean in sub_brand) or (f"/{brand_clean}/" in spk_str.upper())
            if not brand_matches:
                continue

        # Cocokkan entitas perusahaan (jika pt_code ditentukan)
        if pt_code:
            pt_matches = (
                (f"/SK-{pt_code}/" in spk_str.upper())
                or (f"/CL-{pt_code}/" in spk_str.upper())
                or (f"-{pt_code}-" in spk_str.upper())
            )
            if not pt_matches:
                continue

        m = re.match(r"^(?:No\.\s*)?(\d+)/", spk_str)
        if m:
            try:
                seq_num = int(m.group(1))
                if seq_num > max_seq:
                    max_seq = seq_num
            except (ValueError, TypeError):
                pass

    return max_seq + 1


def get_next_branch_spk_sequence(
    cabang: str,
    year: Optional[int] = None,
    form_slug: str = "permohonan-kontrak",
    brand: Optional[str] = None,
    perusahaan: Optional[str] = None,
    exclude_submission_id: Optional[int] = None,
) -> int:
    """
    Backward-compatible wrapper untuk get_next_spk_sequence.
    """
    return get_next_spk_sequence(
        cabang=cabang,
        brand=brand,
        perusahaan=perusahaan,
        year=year,
        form_slug=form_slug,
        exclude_submission_id=exclude_submission_id,
    )


def resolve_spk_document_template(form_def, submission=None, form_data=None):
    """
    Select appropriate DocumentTemplate:
    Defaults to 'Surat Perjanjian Kerjasama (Standard)' (11 Pasal) since support
    promosi facility is eliminated. If historical submission has is_support_provided,
    maintains fallback compatibility.
    """
    data = form_data or (submission.form_data if submission else {}) or {}
    val = data.get("is_support_provided")
    is_support = val in (True, "True", "true", "1", 1, "on")
    
    if is_support:
        tpl_supp = form_def.document_templates.filter(name="Surat Perjanjian Kerjasama (Support Promosi)", is_active=True).first()
        if tpl_supp:
            return tpl_supp

    tpl = form_def.document_templates.filter(name="Surat Perjanjian Kerjasama (Standard)", is_active=True).first()
    if not tpl:
        tpl = form_def.document_templates.filter(is_default=True, is_active=True).first()
    return tpl


# -----------------------------------------------------------------------------
# Standarisasi Format Tanggal Dokumen Legal SPK ("DD MMMM YYYY")
# -----------------------------------------------------------------------------
MONTH_NAMES_ID = {
    1: "Januari",
    2: "Februari",
    3: "Maret",
    4: "April",
    5: "Mei",
    6: "Juni",
    7: "Juli",
    8: "Agustus",
    9: "September",
    10: "Oktober",
    11: "November",
    12: "Desember",
}

MONTH_MAP_LOWER = {
    "januari": 1, "january": 1, "jan": 1,
    "februari": 2, "february": 2, "feb": 2,
    "maret": 3, "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "mei": 5, "may": 5,
    "juni": 6, "june": 6, "jun": 6,
    "juli": 7, "july": 7, "jul": 7,
    "agustus": 8, "august": 8, "agu": 8, "aug": 8,
    "september": 9, "sep": 9,
    "oktober": 10, "october": 10, "okt": 10, "oct": 10,
    "november": 11, "nov": 11,
    "desember": 12, "december": 12, "des": 12, "dec": 12,
}


def format_date_indonesia(val: Any) -> str:
    """
    Standardize various date representations into official Indonesian format:
    'DD MMMM YYYY' (e.g. '01 November 2026', '31 Oktober 2027').
    """
    if val is None:
        return ""

    if isinstance(val, (datetime.date, datetime.datetime)):
        return f"{val.day:02d} {MONTH_NAMES_ID.get(val.month, '')} {val.year}"

    s = str(val).strip()
    if not s or s in ("—", "-", "None", "null", "undefined"):
        return ""

    # Check ISO format YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS
    m_iso = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m_iso:
        y = int(m_iso.group(1))
        m = int(m_iso.group(2))
        d = int(m_iso.group(3))
        if 1 <= m <= 12:
            return f"{d:02d} {MONTH_NAMES_ID.get(m, '')} {y}"

    # Check Slash format DD/MM/YYYY or D/M/YYYY
    m_slash = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m_slash:
        d = int(m_slash.group(1))
        m = int(m_slash.group(2))
        y = int(m_slash.group(3))
        if 1 <= m <= 12:
            return f"{d:02d} {MONTH_NAMES_ID.get(m, '')} {y}"

    # Check Dash format DD-MM-YYYY
    m_dash = re.match(r"^(\d{1,2})-(\d{1,2})-(\d{4})", s)
    if m_dash:
        d = int(m_dash.group(1))
        m = int(m_dash.group(2))
        y = int(m_dash.group(3))
        if 1 <= m <= 12:
            return f"{d:02d} {MONTH_NAMES_ID.get(m, '')} {y}"

    # Check Text format: e.g. "1 November 2026" or "01 November 2026" or "1 Nov 2026"
    m_text = re.match(r"^(\d{1,2})\s+([a-zA-Z]+)\s+(\d{4})$", s)
    if m_text:
        d = int(m_text.group(1))
        m_name = m_text.group(2).lower()
        y = int(m_text.group(3))
        m_num = MONTH_MAP_LOWER.get(m_name)
        if m_num:
            return f"{d:02d} {MONTH_NAMES_ID.get(m_num, '')} {y}"

    return s

