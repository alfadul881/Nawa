"""Saudi entity dictionary: how customers actually write provider and city names (phonetic Latin spellings,
Arabic forms, typos). Seed knowledge only - names, no URLs, prices or schedules. Resolution is fuzzy first;
the planner asks only when two different entities are equally plausible."""
from __future__ import annotations

import difflib
import re

# canonical name, kind, aliases (lower-case; Arabic as written), context words that must appear for short or
# ambiguous aliases (e.g. "seen" is an English word: it means Scene Cinemas only in a cinema context).
CINEMA_CTX = ("cinema", "cinemas", "movie", "movies", "film", "ticket", "tickets", "showtime", "سينما", "سينمات", "فيلم",
              "افلام", "أفلام", "تذكرة", "تذاكر", "تذكره", "عرض")
ENTITIES: list[tuple[str, str, tuple[str, ...], tuple[str, ...]]] = [
    ("Scene Cinemas", "cinema_chain", ("scene", "scene cinema", "scene cinemas", "seen cinema", "seen cinemas",
                                       "at seen", "in seen", "rather seen", "prefer seen", "sene", "scean", "سين", "سين سينما", "سينما سين", "سين سينماز"), CINEMA_CTX),
    ("VOX Cinemas", "cinema_chain", ("vox", "vox cinema", "vox cinemas", "vocs", "voks", "فوكس", "ڤوكس", "فوكس سينما",
                                     "سينما فوكس", "فوكس سينماز"), ()),
    ("Muvi Cinemas", "cinema_chain", ("muvi", "muvi cinema", "muvi cinemas", "movie cinemas", "moovy", "موفي", "موڤي",
                                      "موفي سينما", "سينما موفي"), ()),
    ("Empire Cinemas", "cinema_chain", ("empire", "empire cinema", "empire cinemas", "emp", "امباير", "إمباير", "إمبير",
                                        "امبير", "امباير سينما", "سينما امباير"), CINEMA_CTX),
    ("Grand Cinemas", "cinema_chain", ("grand", "grand cinema", "grand cinemas", "جراند", "قراند", "غراند",
                                       "جراند سينما", "سينما قراند", "قراند سينما"), CINEMA_CTX),
    ("AMC Cinemas", "cinema_chain", ("amc", "a m c", "اي ام سي", "إي إم سي"), ()),
    ("Reel Cinemas", "cinema_chain", ("reel", "reel cinemas", "ريل", "ريل سينما"), CINEMA_CTX),
    ("Jeddah", "city", ("jeddah", "jedda", "jidda", "jiddah", "jedah", "جدة", "جده"), ()),
    ("Riyadh", "city", ("riyadh", "riyad", "ryadh", "الرياض", "رياض"), ()),
    ("Dammam", "city", ("dammam", "damam", "الدمام", "دمام"), ()),
    ("Khobar", "city", ("khobar", "al khobar", "alkhobar", "الخبر", "خبر"), ()),
    ("Makkah", "city", ("makkah", "mecca", "makka", "مكة", "مكه"), ()),
    ("Madinah", "city", ("madinah", "medina", "madina", "المدينة", "المدينه"), ()),
    ("Taif", "city", ("taif", "al taif", "الطائف", "الطايف"), ()),
    ("Abha", "city", ("abha", "أبها", "ابها"), ()),
    ("Tabuk", "city", ("tabuk", "tabouk", "تبوك"), ()),
]

# Everyday words that look like provider names: never fuzzy-matched.
COMMON = {"seen", "seem", "scene", "movie", "movies", "grand", "great", "real", "reel", "empire", "rather", "voice"}
# Official sites that loaded in real Nawa runs (start points only; content is always re-verified).
OFFICIAL_SITES = {
    "Scene Cinemas": "https://www.scenecinemas.sa",
    "VOX Cinemas": "https://ksa.voxcinemas.com",
    "Muvi Cinemas": "https://www.muvicinemas.com",
    "Empire Cinemas": "https://ksa.empirecinemas.com",
}

_AR = re.compile(r"[؀-ۿ]")


def _norm(t: str) -> str:
    t = t.lower()
    t = re.sub(r"[إأآا]", "ا", t)
    t = t.replace("ة", "ه").replace("ى", "ي")
    t = re.sub(r"[\u0640\u064B-\u0652]", "", t)  # tatweel, diacritics
    t = re.sub(r"[\u061F\u060C\u061B]", " ", t)  # ؟ ، ؛
    t = re.sub(r"[^\w\s؀-ۿ]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def resolve_entities(text: str) -> list[dict]:
    """Return [{'said', 'canonical', 'kind'}] for provider/city mentions, including phonetic and fuzzy spellings."""
    norm = _norm(text)
    # Arabic attached prefixes: بالرياض -> الرياض, وجده -> جده
    norm = norm + " | " + " ".join(re.sub(r"^[وبلف](?=ال|[\u0600-\u06FF]{3,})", "", w) for w in norm.split())
    words = norm.split()
    found: dict[str, dict] = {}
    for canonical, kind, aliases, ctx in ENTITIES:
        if ctx and not any(_norm(c) in norm for c in ctx):
            continue
        best = None
        for a in sorted(aliases, key=len, reverse=True):
            na = _norm(a)
            if re.search(rf"(?<![\w؀-ۿ]){re.escape(na)}(?![\w؀-ۿ])", norm):
                best = a
                break
        if not best:  # fuzzy, Latin words of 4+ letters only (Arabic aliases are matched exactly after normalization)
            for w in words:
                if len(w) >= 4 and not _AR.search(w) and w not in COMMON:
                    for a in aliases:
                        if " " not in a and len(a) >= 4 and not _AR.search(a) and \
                                difflib.SequenceMatcher(None, w, a).ratio() >= 0.75:
                            best = w
                            break
                if best:
                    break
        if best:
            found[canonical] = {"said": best, "canonical": canonical, "kind": kind}
    return list(found.values())


def dictionary_text() -> str:
    return "\n".join(f"- {c} ({k}): " + ", ".join(a[:8]) + (f" | official site: {OFFICIAL_SITES[c]}" if c in OFFICIAL_SITES else "")
                     for c, k, a, _ in ENTITIES)


def city_names(city: str) -> list[str]:
    """All spellings of a city (for matching location-picker cards), canonical first."""
    for c, k, a, _ in ENTITIES:
        if k == "city" and (c.lower() == city.lower() or city.lower() in a):
            return [c] + [x for x in a if x.lower() != c.lower()]
    return [city]
