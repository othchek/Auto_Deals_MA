"""Parsing utilities for car listings.

Pure functions (ported from the old scraper/utils/parsing.py): raw scraped
strings (title, price text, mileage text, ...) in, normalized values out.
"""
from __future__ import annotations

import re
from datetime import datetime

# ---------- Price ----------

def parse_price(text: str | None) -> float | None:
    """`'85 000 DH'`, `'85,000 MAD'`, `'85.000 DH'` → `85000.0`. Returns None
    when the listing says "Prix à débattre" or otherwise has no number."""
    if not text:
        return None
    cleaned = re.sub(r"[^\d]", "", text)
    if not cleaned:
        return None
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if value <= 0:
        return None
    return value


# ---------- Year ----------

# A car ad almost always mentions its year somewhere in the title or specs.
# Cap at next year (mfg dates leak ahead of the calendar year on Avito).
_YEAR_RE = re.compile(r"\b(19[7-9]\d|20[0-4]\d)\b")


def parse_year(text: str | None) -> int | None:
    if not text:
        return None
    matches = _YEAR_RE.findall(text)
    if not matches:
        return None
    # If multiple years appear (e.g. "2018 modèle 2019"), take the most recent
    # plausible one. Cap at next calendar year to drop typos.
    next_year = datetime.now().year + 1
    candidates = [int(m) for m in matches if int(m) <= next_year]
    return max(candidates) if candidates else None


# ---------- Mileage ----------

# Avito users write mileage in many forms:
#   "150 000 km", "150000 km", "150K km", "150.000 km", "150,000 KM", "150tkm"
_MILEAGE_RES = [
    # one number, optionally with thousands separators ("180 000", "95.000"), so a preceding year
    # ("2013, 180 000 km") is not glued onto it
    re.compile(r"(?<!\d)(\d{1,3}(?:[\s.,\u00a0\u202f]\d{3})+|\d+)\s*k\s*m\b", re.IGNORECASE),
    re.compile(r"(\d{2,3})\s*[Kk]\s*km\b"),
]


def parse_mileage(text: str | None) -> int | None:
    if not text:
        return None
    for rx in _MILEAGE_RES:
        m = rx.search(text)
        if not m:
            continue
        raw = m.group(1)
        # "150K" → 150000; otherwise strip non-digits
        if re.fullmatch(r"\d{2,3}", raw) and "k" in m.group(0).lower():
            try:
                return int(raw) * 1000
            except ValueError:
                continue
        digits = re.sub(r"[^\d]", "", raw)
        if not digits:
            continue
        try:
            value = int(digits)
        except ValueError:
            continue
        # Sanity bounds: 0 < km <= 1.5M.
        # Reject "1 000" without 'km' attached, and absurd entries.
        if 0 < value <= 1_500_000:
            return value
    return None


# ---------- Brand / model ----------

# Brands ranked by Moroccan market presence, with normalization aliases.
# Order matters — multi-word brands first so "Land Rover" doesn't get split
# into the "Rover" branch.
BRANDS: list[tuple[str, list[str]]] = [
    ("Land Rover", ["land rover", "landrover"]),
    ("Range Rover", ["range rover", "rangerover"]),
    ("Mercedes-Benz", ["mercedes-benz", "mercedes benz", "mercedes", "mercedez", "merco"]),
    ("Alfa Romeo", ["alfa romeo", "alfa-romeo", "alfa"]),
    ("Aston Martin", ["aston martin", "astonmartin"]),
    ("Mini", ["mini cooper", "mini"]),
    ("Dacia", ["dacia"]),
    ("Renault", ["renault"]),
    ("Peugeot", ["peugeot"]),
    ("Citroën", ["citroen", "citroën"]),
    ("Volkswagen", ["volkswagen", "vw"]),
    ("Audi", ["audi"]),
    ("BMW", ["bmw"]),
    ("Ford", ["ford"]),
    ("Hyundai", ["hyundai"]),
    ("Kia", ["kia"]),
    ("Toyota", ["toyota"]),
    ("Nissan", ["nissan"]),
    ("Fiat", ["fiat"]),
    ("Opel", ["opel"]),
    ("Skoda", ["skoda", "škoda"]),
    ("Seat", ["seat"]),
    ("Honda", ["honda"]),
    ("Mazda", ["mazda"]),
    ("Suzuki", ["suzuki"]),
    ("Mitsubishi", ["mitsubishi"]),
    ("Chevrolet", ["chevrolet", "chevy"]),
    ("Jeep", ["jeep"]),
    ("Volvo", ["volvo"]),
    ("DS", ["ds automobile", "ds auto", " ds "]),
    ("Lexus", ["lexus"]),
    ("Infiniti", ["infiniti"]),
    ("Jaguar", ["jaguar"]),
    ("Porsche", ["porsche"]),
    ("Tesla", ["tesla"]),
    ("Subaru", ["subaru"]),
    ("Smart", ["smart fortwo", "smart"]),
    ("Iveco", ["iveco"]),
    ("Isuzu", ["isuzu"]),
    ("Ssangyong", ["ssangyong", "ssang yong"]),
    ("Chery", ["chery"]),
    ("Geely", ["geely"]),
    ("BYD", ["byd"]),
    ("Cupra", ["cupra"]),
]


# Bare model names that uniquely identify a brand on the Moroccan market.
# Many Avito sellers write only the model ("Clio 4 diesel", "Logan 2018").
# This map lets us recover the brand when the title omits it.
BARE_MODEL_TO_BRAND: dict[str, str] = {
    # Renault
    "clio": "Renault", "megane": "Renault", "mégane": "Renault",
    "kangoo": "Renault", "captur": "Renault", "scenic": "Renault",
    "scénic": "Renault", "trafic": "Renault", "kadjar": "Renault",
    "talisman": "Renault", "fluence": "Renault", "twingo": "Renault",
    "modus": "Renault", "laguna": "Renault",
    # Dacia
    "logan": "Dacia", "sandero": "Dacia", "duster": "Dacia",
    "dokker": "Dacia", "lodgy": "Dacia", "stepway": "Dacia",
    # Peugeot
    "208": "Peugeot", "308": "Peugeot", "508": "Peugeot",
    "207": "Peugeot", "307": "Peugeot", "407": "Peugeot",
    "206": "Peugeot", "2008": "Peugeot", "3008": "Peugeot",
    "5008": "Peugeot", "partner": "Peugeot", "expert": "Peugeot",
    "boxer": "Peugeot", "rifter": "Peugeot",
    # Citroën
    "c3": "Citroën", "c4": "Citroën", "c5": "Citroën",
    "c-elysée": "Citroën", "c-elysee": "Citroën", "c1": "Citroën",
    "berlingo": "Citroën", "jumpy": "Citroën", "jumper": "Citroën",
    "picasso": "Citroën",
    # Volkswagen
    "polo": "Volkswagen", "golf": "Volkswagen", "passat": "Volkswagen",
    "jetta": "Volkswagen", "tiguan": "Volkswagen", "touareg": "Volkswagen",
    "touran": "Volkswagen", "caddy": "Volkswagen",
    # Hyundai
    "i10": "Hyundai", "i20": "Hyundai", "i30": "Hyundai",
    "tucson": "Hyundai", "santa fe": "Hyundai", "accent": "Hyundai",
    "creta": "Hyundai", "elantra": "Hyundai", "sonata": "Hyundai",
    # Kia
    "picanto": "Kia", "rio": "Kia", "ceed": "Kia",
    "sportage": "Kia", "sorento": "Kia", "stonic": "Kia",
    # Toyota
    "yaris": "Toyota", "corolla": "Toyota", "auris": "Toyota",
    "rav4": "Toyota", "land cruiser": "Toyota", "hilux": "Toyota",
    "prius": "Toyota", "camry": "Toyota",
    # Ford
    "fiesta": "Ford", "focus": "Ford", "kuga": "Ford",
    "ecosport": "Ford", "ranger": "Ford", "mondeo": "Ford",
    # Fiat
    "punto": "Fiat", "panda": "Fiat", "tipo": "Fiat",
    "500": "Fiat", "doblo": "Fiat", "ducato": "Fiat",
    # Other common
    "swift": "Suzuki", "vitara": "Suzuki", "jimny": "Suzuki",
    "civic": "Honda", "accord": "Honda",
    "qashqai": "Nissan", "juke": "Nissan", "micra": "Nissan",
    "navara": "Nissan", "x-trail": "Nissan",
    "octavia": "Skoda", "fabia": "Skoda", "superb": "Skoda",
    "corsa": "Opel", "astra": "Opel", "insignia": "Opel",
    "ibiza": "Seat", "leon": "Seat", "ateca": "Seat",
}


def parse_brand_and_model(title: str | None) -> tuple[str | None, str | None]:
    """Identify brand from the title, then keep the next 1-3 tokens as the model.

    Strategy:
    1. First pass — look for an explicit brand name (Renault, Dacia, …) and
       snip what follows as the model. Most well-formed titles match here.
    2. Fallback — search the title for a bare model name we recognize
       (Clio, Logan, Polo, …) and infer the brand from the model. Many
       Avito titles omit the brand entirely, e.g. "Clio 4 diesel".

    In either path we trim trailing year/mileage/fuel mentions so the model
    string stays clean for grouping.
    """
    if not title:
        return None, None
    lower = title.lower()

    def _clean(after: str) -> str | None:
        after = re.split(r"\b(19[7-9]\d|20[0-4]\d)\b", after, maxsplit=1)[0]
        after = re.split(r"\d[\d\s.,]*\s*km", after, maxsplit=1, flags=re.IGNORECASE)[0]
        after = re.split(
            r"\b(diesel|essence|hybride|hybrid|électrique|electrique|electric|gpl|lpg)\b",
            after, maxsplit=1, flags=re.IGNORECASE,
        )[0]
        tokens = [t for t in re.split(r"\s+", after) if t]
        m = " ".join(tokens[:3]).strip(" -—|,/").title() if tokens else None
        if m and len(m) > 60:
            m = m[:60].rstrip()
        return m or None

    for canonical, aliases in BRANDS:
        for alias in aliases:
            idx = lower.find(alias)
            if idx == -1:
                continue
            after = title[idx + len(alias):].strip(" -—|,/")
            return canonical, _clean(after)

    # Bare-model fallback — match longest model name first to avoid
    # "ducato" partial-matching "duca" etc.
    for bare in sorted(BARE_MODEL_TO_BRAND.keys(), key=len, reverse=True):
        # Numeric-only models (208, 308, …) need word boundaries so they
        # don't match year tokens or mileage digits.
        pattern = rf"\b{re.escape(bare)}\b"
        m = re.search(pattern, lower)
        if not m:
            continue
        brand = BARE_MODEL_TO_BRAND[bare]
        # Take the bare model + up to 2 trailing tokens (e.g. "Clio 4")
        after = title[m.end():].strip(" -—|,/")
        suffix = _clean(after) or ""
        model_str = (bare.title() + " " + suffix).strip()
        if len(model_str) > 60:
            model_str = model_str[:60].rstrip()
        return brand, model_str or bare.title()

    return None, None


# ---------- Fuel ----------

_FUEL_PATTERNS = [
    ("diesel", [r"\bdiesel\b", r"\bgazole\b", r"\bdci\b", r"\bhdi\b", r"\btdi\b", r"\bcdi\b"]),
    ("hybrid", [r"\bhybride\b", r"\bhybrid\b"]),
    ("electric", [r"\bélectrique\b", r"\belectrique\b", r"\belectric\b", r"\bev\b"]),
    ("lpg", [r"\bgpl\b", r"\blpg\b"]),
    ("gasoline", [r"\bessence\b", r"\bgasoline\b", r"\bpetrol\b", r"\bbenzine\b"]),
]


def parse_fuel(text: str | None) -> str | None:
    if not text:
        return None
    lower = text.lower()
    for fuel, patterns in _FUEL_PATTERNS:
        for pat in patterns:
            if re.search(pat, lower):
                return fuel
    return None


# ---------- Transmission ----------

def parse_transmission(text: str | None) -> str | None:
    if not text:
        return None
    lower = text.lower()
    if re.search(r"\bautomatique\b|\bautomatic\b|\bauto\b|\bbva\b|\bdsg\b|\bcvt\b", lower):
        return "automatic"
    if re.search(r"\bmanuelle\b|\bmanual\b|\bbvm\b", lower):
        return "manual"
    return None


# ---------- Body type ----------

_BODY_PATTERNS = [
    ("suv", [r"\bsuv\b", r"\b4x4\b", r"\bcrossover\b", r"\btout terrain\b"]),
    ("sedan", [r"\bberline\b", r"\bsedan\b"]),
    ("hatchback", [r"\bcompacte\b", r"\bhatchback\b", r"\bcitadine\b"]),
    ("coupe", [r"\bcoupé\b", r"\bcoupe\b"]),
    ("convertible", [r"\bcabriolet\b", r"\bconvertible\b", r"\broadster\b"]),
    ("wagon", [r"\bbreak\b", r"\bsw\b", r"\bestate\b", r"\bwagon\b", r"\btouring\b"]),
    ("pickup", [r"\bpick\s?up\b", r"\bpickup\b"]),
    ("van", [r"\bmonospace\b", r"\bvan\b", r"\bminivan\b", r"\bfourgonnette\b",
                    r"\bfourgon\b", r"\butilitaire\b"]),
]


def parse_body_type(text: str | None) -> str | None:
    if not text:
        return None
    lower = text.lower()
    for body, patterns in _BODY_PATTERNS:
        for pat in patterns:
            if re.search(pat, lower):
                return body
    return None


# ---------- Condition ----------

# Wrecks, parts cars and broken-down cars are hidden by default.
DAMAGED_RE = re.compile(
    r"(accidenté|accidente|accident\b|carte\s*grise\s*pour|pour\s*pi[èe]ces|"
    r"non\s*roulant|\bhs\b|epave|épave|en\s*panne)",
    re.IGNORECASE,
)
# Sellers often deny damage ("jamais accidentée", "ne présente pas d'accident", "aucun accident").
# A match is a denial when its clause, up to ~40 chars back, holds one of these words.
_NEGATION_RE = re.compile(r"\b(jamais|aucune?|sans|ni|pas|non|zéro|zero)\b", re.IGNORECASE)
_CLAUSE_BREAK_RE = re.compile(r"[.!?;\n✅✔•▪]")


def _is_denied(text: str, start: int) -> bool:
    before = text[max(0, start - 40):start]
    before = _CLAUSE_BREAK_RE.split(before)[-1]
    return bool(_NEGATION_RE.search(before))


def parse_condition(text: str | None) -> str:
    if not text:
        return "used"
    if any(not _is_denied(text, m.start()) for m in DAMAGED_RE.finditer(text)):
        return "damaged"
    if re.search(r"\bneuve?\b|\bnew\b|(?<!\d)(?<!\d[\s.,])0\s*km", text, re.IGNORECASE):
        return "new"
    return "used"


# ---------- City ----------

_CITY_MAP = {
    "casa": "Casablanca", "casablanca": "Casablanca",
    "rabat": "Rabat",
    "marrakech": "Marrakech", "marrakesh": "Marrakech",
    "tanger": "Tanger", "tangier": "Tanger",
    "fes": "Fès", "fès": "Fès", "fez": "Fès",
    "agadir": "Agadir",
    "meknes": "Meknès", "meknès": "Meknès",
    "oujda": "Oujda",
    "kenitra": "Kénitra", "kénitra": "Kénitra",
    "tetouan": "Tétouan", "tétouan": "Tétouan",
    "mohammedia": "Mohammedia",
    "sale": "Salé", "salé": "Salé",
    "temara": "Témara", "témara": "Témara",
    "el_jadida": "El Jadida", "el jadida": "El Jadida",
    "berrechid": "Berrechid",
    "settat": "Settat",
    "nador": "Nador",
    "beni_mellal": "Béni Mellal", "beni mellal": "Béni Mellal",
    "khouribga": "Khouribga",
    "safi": "Safi",
    "essaouira": "Essaouira",
    "ouarzazate": "Ouarzazate",
    "errachidia": "Errachidia",
    "laayoune": "Laâyoune", "laâyoune": "Laâyoune",
    "dakhla": "Dakhla",
    "khemisset": "Khémisset",
    "taroudant": "Taroudant",
    "ait_melloul": "Aït Melloul", "ait melloul": "Aït Melloul",
    "inezgane": "Inezgane",
    "khenifra": "Khénifra",
    "larache": "Larache",
    "ouazzane": "Ouazzane",
    "taza": "Taza",
    "guelmim": "Guelmim",
    "tiznit": "Tiznit",
    "bouskoura": "Bouskoura",
}


def normalize_city(city: str | None) -> str | None:
    if not city:
        return None
    key = city.strip().lower().replace("-", " ").replace("_", " ")
    if key in _CITY_MAP:
        return _CITY_MAP[key]
    # Try the underscore form too (Avito slugs use underscores)
    key2 = city.strip().lower().replace(" ", "_")
    if key2 in _CITY_MAP:
        return _CITY_MAP[key2]
    return city.strip().title()


# ---------- Helpers ----------

def looks_like_rental_or_service(title: str | None) -> bool:
    """Some Avito posts in voitures-à_vendre are car-rental services or
    chauffeur ads slipped in. Filter them out before ingestion."""
    if not title:
        return False
    return bool(re.search(
        r"(à\s*louer|location\s+voiture|car\s*rental|rent\s*a\s*car|chauffeur)",
        title, re.IGNORECASE,
    ))
