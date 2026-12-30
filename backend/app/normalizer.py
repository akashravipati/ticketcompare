from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Iterable
from zoneinfo import ZoneInfo

from rapidfuzz import fuzz

from .models import (
    CanonicalEvent,
    ComparisonResult,
    FeeInclusionStatus,
    GenderCategory,
    MarketplaceSearchResult,
    PriceVerificationStatus,
)

# ---------------------------------------------------------------------------
# Price arithmetic (integer cents ONLY; NEVER treat None fees as zero!)
# ---------------------------------------------------------------------------


def dollars_to_cents(value: int | float | str | Decimal | None) -> int | None:
    if value is None or value == "":
        return None
    try:
        d = Decimal(str(value).replace("$", "").replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or d < 0:
        return None
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def compute_fee_delta_cents(all_in_cents: int | None, base_cents: int | None) -> int | None:
    if all_in_cents is None or base_cents is None:
        return None
    delta = all_in_cents - base_cents
    return delta if delta >= 0 else None


COMPARABLE_VERIFICATION_STATUSES: set[PriceVerificationStatus] = {
    PriceVerificationStatus.VERIFIED_FINAL_PRICE,
    PriceVerificationStatus.VERIFIED_ALL_IN_TAXES_UNKNOWN,
    PriceVerificationStatus.ADVERTISED_STARTING_ALL_IN,
}

# Lower number = stronger comparability / reliability rank when prices tie
VERIFICATION_PRIORITY: dict[PriceVerificationStatus, int] = {
    PriceVerificationStatus.VERIFIED_FINAL_PRICE: 0,
    PriceVerificationStatus.VERIFIED_ALL_IN_TAXES_UNKNOWN: 1,
    PriceVerificationStatus.ADVERTISED_STARTING_ALL_IN: 2,
    PriceVerificationStatus.PRICE_BEFORE_MANDATORY_FEES: 3,
    PriceVerificationStatus.ESTIMATED_OR_UNVERIFIED: 4,
    PriceVerificationStatus.PRICE_UNAVAILABLE: 5,
}


def is_comparable_price(status: PriceVerificationStatus | str) -> bool:
    try:
        s = status if isinstance(status, PriceVerificationStatus) else PriceVerificationStatus(status)
    except ValueError:
        return False
    return s in COMPARABLE_VERIFICATION_STATUSES


# ---------------------------------------------------------------------------
# Non-ticket & restriction filtering
# ---------------------------------------------------------------------------

_NON_TICKET_PATTERNS = re.compile(
    r"\b("
    r"parking(?:\s+pass(?:es)?)?|"
    r"garage\s+pass|"
    r"valet\s+pass|"
    r"no\s+admission|"
    r"non[\s-]admission|"
    r"without\s+admission|"
    r"admission\s+not\s+included|"
    r"tailgate(?:\s+(?:pass|only|party|experience))?|"
    r"merchandise\s+only|"
    r"hotel\s+(?:package|only)|"
    r"shuttle\s+(?:pass|only)|"
    r"transportation\s+(?:pass|only)|"
    r"bus\s+(?:pass|ticket)|"
    r"season\s+tickets?|"
    r"mini[\s-]plan|"
    r"flex\s+pack|"
    r"multi[\s-]game|"
    r"hospitality\s+(?:upgrade|pass|only)|"
    r"club\s+(?:access|pass)(?:\s+only)?|"
    r"lounge\s+(?:access|pass)(?:\s+only)?|"
    r"vip\s+(?:upgrade|pass)(?:\s+only)?|"
    r"pass\s+only"
    r")\b",
    re.IGNORECASE,
)

_RESTRICTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Restricted view", re.compile(r"\b(restricted|obstructed|limited)\s+view\b", re.I)),
    ("Standing room only", re.compile(r"\b(standing\s+room(?:\s+only)?|sro)\b", re.I)),
    ("Student only", re.compile(r"\bstudent(?:\s+section|\s+id|\s+only)?\b", re.I)),
    ("Wheelchair / Accessible", re.compile(r"\b(wheelchair|ada|accessible)\b", re.I)),
    ("21+ / Age restricted", re.compile(r"\b(21\+|18\+|age\s+restrict)", re.I)),
    ("Membership required", re.compile(r"\bmembers?(?:\s+only|\s+required)\b", re.I)),
    ("Alcohol-free section", re.compile(r"\balcohol[\s-]free\b", re.I)),
    ("General admission", re.compile(r"\b(general\s+admission|\bga\b)\b", re.I)),
]


def is_non_ticket_item(text: str | None) -> bool:
    """Return True if title/description looks like parking, hospitality upgrade, season/multi-game pass, etc."""
    if not text:
        return False
    return bool(_NON_TICKET_PATTERNS.search(text))


def extract_restrictions(text: str | None) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    for label, pat in _RESTRICTION_PATTERNS:
        if pat.search(text):
            found.append(label)
    return found


# ---------------------------------------------------------------------------
# Gender detection (critical to never mix Men's and Women's sports!)
# ---------------------------------------------------------------------------

_WOMENS_RE = re.compile(r"\b(women'?s?|womens|wbb|wcbb|wnba|lady\s+)\b", re.IGNORECASE)
_MENS_RE = re.compile(r"\b(men'?s?|mens|mbb|mcbb)\b", re.IGNORECASE)


def detect_gender(text: str | None, league_slug: str | None = None) -> GenderCategory:
    slug = (league_slug or "").lower()
    if slug in {"wnba", "womens-college-basketball", "usa.ncaa.w.1"}:
        return GenderCategory.WOMENS
    if slug in {"nba", "nfl", "nhl", "mlb", "mls", "usa.1", "mens-college-basketball", "college-football", "usa.ncaa.m.1"}:
        return GenderCategory.MENS
    s = (text or "").lower()
    if _WOMENS_RE.search(s):
        return GenderCategory.WOMENS
    if _MENS_RE.search(s):
        return GenderCategory.MENS
    return GenderCategory.UNKNOWN


# ---------------------------------------------------------------------------
# Team & text normalization
# ---------------------------------------------------------------------------

# Strip common noise words from event/team strings when comparing team identity
_SPORT_NOISE_RE = re.compile(
    r"\b("
    r"men'?s?|womens?|women'?s?|lady|"
    r"basketball|football|baseball|hockey|soccer|"
    r"ncaa|nba|nfl|nhl|mlb|mls|wnba|ufc|"
    r"tickets?|game|match|bowl|playoffs?|tournament|championship|"
    r"presented\s+by\s+[\w\s]+"
    r")\b",
    re.IGNORECASE,
)

# Common aliases / abbreviations / nicknames for deterministic search & matching
TEAM_ALIASES: dict[str, list[str]] = {
    # NBA
    "los angeles lakers": ["lakers", "lal", "la lakers"],
    "boston celtics": ["celtics", "bos", "cs"],
    "indiana pacers": ["pacers", "ind"],
    "chicago bulls": ["bulls", "chi"],
    "cleveland cavaliers": ["cavs", "cavaliers", "cle"],
    "golden state warriors": ["warriors", "gsw", "dubs"],
    "new york knicks": ["knicks", "nyk"],
    "brooklyn nets": ["nets", "bkn"],
    "miami heat": ["heat", "mia"],
    "milwaukee bucks": ["bucks", "mil"],
    "denver nuggets": ["nuggets", "den"],
    "phoenix suns": ["suns", "phx"],
    "dallas mavericks": ["mavs", "mavericks", "dal"],
    "houston rockets": ["rockets", "hou"],
    "philadelphia 76ers": ["sixers", "76ers", "phi"],
    "detroit pistons": ["pistons", "det"],
    "atlanta hawks": ["hawks", "atl"],
    "charlotte hornets": ["hornets", "cha"],
    "oklahoma city thunder": ["thunder", "okc"],
    "san antonio spurs": ["spurs", "sas"],
    "minnesota timberwolves": ["timberwolves", "wolves", "twolves", "min"],
    "la clippers": ["clippers", "lac"],
    # NFL
    "indianapolis colts": ["colts", "indy", "ind"],
    "cincinnati bengals": ["bengals", "cincy", "cin"],
    "cleveland browns": ["browns", "cle"],
    "chicago bears": ["bears", "chi"],
    "green bay packers": ["packers", "gb", "pack"],
    "kansas city chiefs": ["chiefs", "kc"],
    "buffalo bills": ["bills", "buf"],
    "dallas cowboys": ["cowboys", "dal"],
    "philadelphia eagles": ["eagles", "phi", "birds"],
    "pittsburgh steelers": ["steelers", "pit"],
    "baltimore ravens": ["ravens", "bal"],
    "detroit lions": ["lions", "det"],
    "san francisco 49ers": ["49ers", "niners", "sf"],
    "new york giants": ["giants", "nyg"],
    "new york jets": ["jets", "nyj"],
    "miami dolphins": ["dolphins", "fins", "mia"],
    "new england patriots": ["patriots", "pats", "ne"],
    "new orleans saints": ["saints", "no"],
    "atlanta falcons": ["falcons", "atl"],
    "tennessee titans": ["titans", "ten"],
    "houston texans": ["texans", "hou"],
    "seattle seahawks": ["seahawks", "sea"],
    "los angeles rams": ["rams", "lar"],
    "los angeles chargers": ["chargers", "lac"],
    # NHL
    "columbus blue jackets": ["blue jackets", "cbj", "jackets"],
    "chicago blackhawks": ["blackhawks", "hawks", "chi"],
    "detroit red wings": ["red wings", "wings", "det"],
    "boston bruins": ["bruins", "bos"],
    "new york rangers": ["rangers", "nyr"],
    "toronto maple leafs": ["maple leafs", "leafs", "tor"],
    "montreal canadiens": ["canadiens", "habs", "mtl"],
    "edmonton oilers": ["oilers", "edm"],
    "florida panthers": ["panthers", "fla"],
    "tampa bay lightning": ["lightning", "bolts", "tbl"],
    "washington capitals": ["capitals", "caps", "wsh"],
    "pittsburgh penguins": ["penguins", "pens", "pit"],
    "carolina hurricanes": ["hurricanes", "canes", "car"],
    "nashville predators": ["predators", "preds", "nsh"],
    # MLB
    "chicago cubs": ["cubs", "chc"],
    "cincinnati reds": ["reds", "cin"],
    "new york yankees": ["yankees", "yanks", "nyy"],
    "boston red sox": ["red sox", "sox", "bos"],
    "los angeles dodgers": ["dodgers", "lad"],
    "cleveland guardians": ["guardians", "cle"],
    "chicago white sox": ["white sox", "chw", "cws"],
    "st louis cardinals": ["cardinals", "cards", "stl"],
    # MLS
    "columbus crew": ["crew", "clb"],
    "fc cincinnati": ["fcc", "fc cincy"],
    "inter miami cf": ["inter miami", "miami"],
    "chicago fire fc": ["chicago fire", "fire"],
    # NCAA
    "purdue boilermakers": ["purdue", "boilermakers", "boilers"],
    "indiana hoosiers": ["indiana", "hoosiers", "iu"],
    "ohio state buckeyes": ["ohio state", "buckeyes", "osu"],
    "michigan wolverines": ["michigan", "wolverines", "u of m", "umich"],
    "notre dame fighting irish": ["notre dame", "fighting irish", "irish", "nd"],
    "illinois fighting illini": ["illinois", "illini"],
    "michigan state spartans": ["michigan state", "spartans", "msu"],
    "usc trojans": ["usc", "trojans"],
    "rutgers scarlet knights": ["rutgers", "scarlet knights"],
    "kentucky wildcats": ["kentucky", "wildcats", "uk"],
    "duke blue devils": ["duke", "blue devils"],
    "north carolina tar heels": ["unc", "north carolina", "tar heels"],
    "kansas jayhawks": ["kansas", "jayhawks", "ku"],
    "uconn huskies": ["uconn", "connecticut", "huskies"],
    "alabama crimson tide": ["alabama", "bama", "crimson tide"],
    "georgia bulldogs": ["georgia", "uga", "bulldogs"],
    "texas longhorns": ["texas", "longhorns", "ut"],
    "oregon ducks": ["oregon", "ducks"],
    "penn state nittany lions": ["penn state", "nittany lions", "psu"],
    "wisconsin badgers": ["wisconsin", "badgers"],
    "iowa hawkeyes": ["iowa", "hawkeyes"],
    "maryland terrapins": ["maryland", "terps", "terrapins"],
    "ucla bruins": ["ucla", "bruins"],
    "purdue fort wayne mastodons": ["purdue fort wayne", "pfw", "mastodons"],
}

_REVERSE_ALIAS: dict[str, list[str]] = {}
for _canonical, _aliases in TEAM_ALIASES.items():
    for _a in [_canonical, *_aliases]:
        _REVERSE_ALIAS.setdefault(_a.lower(), []).append(_canonical)


def normalize_text(text: str | None) -> str:
    if not text:
        return ""
    s = text.lower()
    s = s.replace("&", " and ").replace(".", "").replace("'", "").replace("-", " ")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def normalize_team_name(name: str | None) -> str:
    base = normalize_text(name)
    base = _SPORT_NOISE_RE.sub(" ", base)
    base = re.sub(r"\s+", " ", base).strip()
    return base


def expand_team_tokens(name: str | None) -> set[str]:
    norm = normalize_team_name(name)
    tokens = {norm} if norm else set()
    for alias, canon_list in _REVERSE_ALIAS.items():
        if norm == alias or (len(alias) >= 4 and f" {alias} " in f" {norm} "):
            for c in canon_list:
                tokens.add(c)
                tokens.add(normalize_team_name(c))
    # Also include normalized significant words (length >= 3)
    stop = {"the", "and", "state", "city", "university", "college", "north", "south", "east", "west"}
    for w in norm.split():
        if len(w) >= 3 and w not in stop:
            tokens.add(w)
    return {t for t in tokens if t}


def split_matchup_title(title: str | None) -> tuple[str | None, str | None]:
    """Split 'Away at Home' or 'Team A vs Team B' into (side_a, side_b)."""
    if not title:
        return None, None
    # Remove leading 'City ST - ' prefix used by Vivid Seats / TicketSmarter JSON-LD
    cleaned = re.sub(r"^[A-Za-z\s.]+,\s*[A-Z]{2}\s*[-–]\s*", "", title.strip())
    cleaned = re.sub(r"^[A-Za-z\s.]+\s+[A-Z]{2}\s*[-–]\s*", "", cleaned)
    # Remove parenthetical notes / trailing 'Tickets'
    cleaned = re.sub(r"\s+tickets?\s*$", "", cleaned, flags=re.I).strip()
    m = re.split(r"\s+(?:at|vs\.?|v\.?|@)\s+", cleaned, maxsplit=1, flags=re.I)
    if len(m) == 2:
        return m[0].strip(), m[1].strip()
    return None, None


def team_similarity(team_a: str, team_b: str) -> float:
    """Compute similarity [0, 1] between two team names, guarding against Purdue vs Purdue Fort Wayne!"""
    na = normalize_team_name(team_a)
    nb = normalize_team_name(team_b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    # Guard against distinct campuses sharing prefix (e.g., Purdue vs Purdue Fort Wayne, Ohio vs Ohio State, Michigan vs Michigan State)
    guard_pairs = [
        ("fort wayne", "purdue"),
        ("state", "ohio"),
        ("state", "michigan"),
        ("state", "penn"),
        ("state", "florida"),
        ("state", "iowa"),
        ("state", "kansas"),
        ("state", "oregon"),
        ("state", "washington"),
        ("state", "indiana"),
        ("state", "arizona"),
        ("state", "north carolina"),
        ("state", "texas"),
        ("state", "mississippi"),
        ("am", "texas"),
        ("tech", "texas"),
        ("tech", "georgia"),
        ("tech", "virginia"),
        ("international", "florida"),
        ("atlantic", "florida"),
        ("central", "michigan"),
        ("western", "michigan"),
        ("eastern", "michigan"),
        ("northern", "illinois"),
        ("southern", "illinois"),
        ("northern", "iowa"),
        ("northwest", "purdue"),
    ]
    for modifier, school in guard_pairs:
        a_has = modifier in na and school in na
        b_has = modifier in nb and school in nb
        if a_has != b_has and (school in na and school in nb):
            return 0.25

    # Exact alias match check
    ea = expand_team_tokens(na)
    eb = expand_team_tokens(nb)
    if ea & eb:
        # Check if intersection contains a canonical multi-word name
        for tok in ea & eb:
            if " " in tok and len(tok) >= 8:
                return 0.98
        return 0.90

    ratio = fuzz.token_set_ratio(na, nb) / 100.0
    partial = fuzz.partial_ratio(na, nb) / 100.0
    # Penalize heavily when one string has extra distinct words (e.g., 'purdue' vs 'purdue fort wayne')
    length_ratio = min(len(na), len(nb)) / max(len(na), len(nb))
    score = 0.72 * ratio + 0.28 * (partial * (0.5 + 0.5 * length_ratio))
    return min(1.0, score)


# ---------------------------------------------------------------------------
# Natural-language query parser (deterministic, zero LLM API required!)
# ---------------------------------------------------------------------------

MONTHS: dict[str, int] = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

LEAGUE_KEYWORDS: list[tuple[str, list[str]]] = [
    ("nfl", ["nfl", "football"]),
    ("college-football", ["cfb", "ncaa football", "college football", "bowl"]),
    ("nba", ["nba"]),
    ("wnba", ["wnba"]),
    ("mens-college-basketball", ["cbb", "ncaam", "mcbb", "mens basketball", "men's basketball", "college basketball", "ncaa basketball"]),
    ("womens-college-basketball", ["wcbb", "ncaaw", "womens basketball", "women's basketball"]),
    ("nhl", ["nhl", "hockey"]),
    ("mlb", ["mlb", "baseball"]),
    ("usa.1", ["mls", "soccer"]),
    ("usa.ncaa.m.1", ["ncaa soccer", "college soccer"]),
    ("ufc", ["ufc", "mma"]),
]

CITY_KEYWORDS: list[str] = [
    "columbus", "indianapolis", "indy", "chicago", "los angeles", "new york",
    "boston", "cleveland", "cincinnati", "detroit", "milwaukee", "minneapolis",
    "denver", "phoenix", "dallas", "houston", "atlanta", "miami", "philadelphia",
    "pittsburgh", "baltimore", "seattle", "portland", "san francisco", "nashville",
    "west lafayette", "bloomington", "ann arbor", "charlotte", "tampa", "las vegas",
    "orlando", "st louis", "kansas city", "new orleans", "washington",
]


@dataclass
class ParsedQuery:
    raw: str
    normalized: str
    teams: list[str] = field(default_factory=list)
    leagues: list[str] = field(default_factory=list)
    gender: GenderCategory = GenderCategory.UNKNOWN
    city: str | None = None
    home_only: bool = False
    away_only: bool = False
    next_game: bool = False
    date_start: date | None = None
    date_end: date | None = None
    keywords: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "raw": self.raw,
            "teams": self.teams,
            "leagues": self.leagues,
            "gender": self.gender.value,
            "city": self.city,
            "homeOnly": self.home_only,
            "awayOnly": self.away_only,
            "nextGame": self.next_game,
            "dateStart": self.date_start.isoformat() if self.date_start else None,
            "dateEnd": self.date_end.isoformat() if self.date_end else None,
            "keywords": self.keywords,
        }


def parse_search_query(raw: str, today: date | None = None) -> ParsedQuery:
    ref_today = today or datetime.now(ZoneInfo("America/New_York")).date()
    norm = normalize_text(raw)
    pq = ParsedQuery(raw=raw.strip(), normalized=norm)

    # Gender detection
    if re.search(r"\b(women|womens|wcbb|ncaaw|wnba|lady)\b", norm):
        pq.gender = GenderCategory.WOMENS
    elif re.search(r"\b(men|mens|mcbb|ncaam)\b", norm):
        pq.gender = GenderCategory.MENS

    # Home / away / next
    if re.search(r"\bhome(?:\s+games?)?\b", norm):
        pq.home_only = True
    if re.search(r"\baway(?:\s+games?)?\b", norm):
        pq.away_only = True
    if re.search(r"\b(next|upcoming)\b", norm):
        pq.next_game = True

    # City detection (only if prefixed by "in"/"near" or exact city match)
    for city in CITY_KEYWORDS:
        if re.search(rf"\b(?:in|near|at)\s+{re.escape(city)}\b", norm):
            pq.city = "indianapolis" if city == "indy" else city
            break

    # Relative & month dates
    if re.search(r"\btoday\b", norm):
        pq.date_start = ref_today
        pq.date_end = ref_today
    elif re.search(r"\btomorrow\b", norm):
        t = ref_today + timedelta(days=1)
        pq.date_start = t
        pq.date_end = t
    elif re.search(r"\bthis\s+weekend\b", norm):
        days_to_fri = (4 - ref_today.weekday()) % 7
        fri = ref_today + timedelta(days=days_to_fri)
        pq.date_start = fri
        pq.date_end = fri + timedelta(days=2)
    else:
        # Check "jan 3" / "january 15" / "in january"
        m_day = re.search(r"\b(" + "|".join(MONTHS.keys()) + r")\s+(\d{1,2})\b", norm)
        if m_day:
            month_num = MONTHS[m_day.group(1)]
            day_num = int(m_day.group(2))
            year = ref_today.year + (1 if month_num < ref_today.month else 0)
            try:
                d = date(year, month_num, day_num)
                pq.date_start = d
                pq.date_end = d
            except ValueError:
                pass
        else:
            m_mon = re.search(r"\b(?:in\s+)?(" + "|".join(MONTHS.keys()) + r")\b", norm)
            if m_mon:
                month_num = MONTHS[m_mon.group(1)]
                year = ref_today.year + (1 if month_num < ref_today.month else 0)
                start = date(year, month_num, 1)
                if month_num == 12:
                    end = date(year, 12, 31)
                else:
                    end = date(year, month_num + 1, 1) - timedelta(days=1)
                pq.date_start = start
                pq.date_end = end

    # League detection
    if re.search(r"\bbasketball\b", norm):
        if pq.gender == GenderCategory.WOMENS:
            pq.leagues.extend(["womens-college-basketball", "wnba"])
        elif pq.gender == GenderCategory.MENS:
            pq.leagues.extend(["mens-college-basketball", "nba"])
        else:
            pq.leagues.extend(["mens-college-basketball", "nba", "womens-college-basketball", "wnba"])
    for slug, kws in LEAGUE_KEYWORDS:
        for kw in kws:
            if re.search(rf"\b{re.escape(normalize_text(kw))}\b", norm):
                if slug not in pq.leagues:
                    pq.leagues.append(slug)
                break
    # If college indicator + football, prioritize CFB
    if "football" in norm:
        if re.search(r"\b(ohio state|purdue|indiana|michigan|notre dame|alabama|georgia|texas|oregon|penn state|college|ncaa|cfb)\b", norm):
            if "college-football" in pq.leagues:
                pq.leagues.remove("college-football")
            pq.leagues.insert(0, "college-football")
        elif "nfl" not in pq.leagues:
            pq.leagues.insert(0, "nfl")

    # Split "A vs B" / "A at B" to extract team hints
    working = norm
    working = re.sub(r"\b(next|upcoming|home|away|games?|tickets?|in|near|events?|this|weekend|today|tomorrow)\b", " ", working)
    working = re.sub(r"\b(" + "|".join(MONTHS.keys()) + r")(\s+\d{1,2})?\b", " ", working)
    if pq.city:
        working = working.replace(pq.city, " ")
    working = _SPORT_NOISE_RE.sub(" ", working)
    working = re.sub(r"\s+", " ", working).strip()

    if re.search(r"\b(vs|at|v)\b", working):
        parts = [p.strip() for p in re.split(r"\b(?:vs|at|v)\b", working) if p.strip()]
        pq.teams = parts[:2]
    elif working:
        # Match known team aliases in order of length
        matched_spans: list[str] = []
        temp = f" {working} "
        alias_pairs = sorted(_REVERSE_ALIAS.keys(), key=len, reverse=True)
        for alias in alias_pairs:
            if len(alias) < 3 and alias not in {"iu", "uk", "ku", "ut", "nd", "gb", "kc", "sf", "ny", "la"}:
                continue
            token = f" {alias} "
            if token in temp:
                canon = _REVERSE_ALIAS[alias][0]
                if canon not in matched_spans:
                    matched_spans.append(canon)
                    temp = temp.replace(token, " ")
                if len(matched_spans) >= 2:
                    break
        if matched_spans:
            pq.teams = matched_spans
        else:
            pq.teams = [working]

    # If a known college-only team was matched and sport wasn't specified, keep college leagues first
    college_only = {"purdue boilermakers", "indiana hoosiers", "ohio state buckeyes", "michigan wolverines", "notre dame fighting irish", "illinois fighting illini", "duke blue devils", "kentucky wildcats", "kansas jayhawks", "uconn huskies"}
    if not pq.leagues and any(t in college_only for t in pq.teams):
        pq.leagues = ["mens-college-basketball", "college-football", "womens-college-basketball"]

    # Keywords for generic matching
    pq.keywords = [w for w in working.split() if w not in {"vs", "at", "v"} and len(w) >= 2]
    return pq


# ---------------------------------------------------------------------------
# Canonical Event Matching Engine
# ---------------------------------------------------------------------------


@dataclass
class MatchEvaluation:
    accepted: bool
    confidence: float
    reasons: list[str] = field(default_factory=list)


def match_candidate_event(
    canonical: CanonicalEvent,
    candidate_title: str,
    candidate_start: datetime | date | str | None = None,
    candidate_venue: str | None = None,
    candidate_city: str | None = None,
    candidate_state: str | None = None,
    min_confidence: float = 0.72,
) -> MatchEvaluation:
    """Deterministically evaluate whether a marketplace candidate refers to the exact same CanonicalEvent."""
    reasons: list[str] = []

    # 1. Hard rejection: non-ticket listings (parking, hospitality, season/multi-game)
    if is_non_ticket_item(candidate_title):
        return MatchEvaluation(False, 0.0, ["rejected: non-ticket item (parking/package/pass)"])

    # 2. Hard rejection: gender mismatch (Men's vs Women's)
    cand_gender = detect_gender(candidate_title)
    if canonical.gender == GenderCategory.MENS and cand_gender == GenderCategory.WOMENS:
        return MatchEvaluation(False, 0.0, ["rejected: women's event vs men's canonical"])
    if canonical.gender == GenderCategory.WOMENS and cand_gender == GenderCategory.MENS:
        return MatchEvaluation(False, 0.0, ["rejected: men's event vs women's canonical"])
    if canonical.gender == GenderCategory.WOMENS and cand_gender == GenderCategory.UNKNOWN:
        # On many sites, men's is unlabeled and women's IS labeled; require explicit women's label or strong date+venue+team match
        reasons.append("warning: candidate gender unlabeled for women's event")

    # 3. Parse candidate date & compare in event's LOCAL timezone (handles UTC midnight rollover!)
    try:
        tz = ZoneInfo(canonical.local_timezone)
    except Exception:
        tz = ZoneInfo("America/New_York")
    canon_local_dt = canonical.start_time_utc.astimezone(tz)
    canon_local_date = canon_local_dt.date()

    date_score = 0.0
    if candidate_start is not None:
        cand_date: date | None = None
        cand_dt: datetime | None = None
        if isinstance(candidate_start, datetime):
            cand_dt = candidate_start
        elif isinstance(candidate_start, date):
            cand_date = candidate_start
        elif isinstance(candidate_start, str):
            raw_s = candidate_start.strip()
            # Handle Vivid Seats bracket timezone format "2026-12-30T18:00:00-05:00[America/New_York]"
            raw_s = re.sub(r"\[[^\]]+\]$", "", raw_s)
            try:
                if "T" in raw_s:
                    parsed = datetime.fromisoformat(raw_s.replace("Z", "+00:00"))
                    cand_dt = parsed
                else:
                    cand_date = date.fromisoformat(raw_s[:10])
            except ValueError:
                cand_date = None

        if cand_dt is not None:
            if cand_dt.tzinfo is not None:
                # Compare UTC delta AND local date
                diff_hours = abs((cand_dt.astimezone(timezone.utc) - canonical.start_time_utc.astimezone(timezone.utc)).total_seconds()) / 3600.0
                cand_local_date = cand_dt.astimezone(tz).date()
                if diff_hours <= 3.0:
                    date_score = 1.0
                    reasons.append(f"exact time match (Δ{diff_hours:.1f}h)")
                elif cand_local_date == canon_local_date:
                    date_score = 0.90
                    reasons.append("same local date")
                elif diff_hours <= 10.0:
                    # Some JSON-LD feeds encode local midnight or UTC-naive date
                    date_score = 0.65
                    reasons.append(f"close time match (Δ{diff_hours:.1f}h)")
                elif abs((cand_local_date - canon_local_date).days) == 1:
                    return MatchEvaluation(False, 0.15, [f"rejected: date mismatch ({cand_local_date} vs {canon_local_date})"])
                else:
                    return MatchEvaluation(False, 0.0, [f"rejected: date mismatch ({cand_local_date} vs {canon_local_date})"])
            else:
                # Naive datetime (e.g., TickPick local time or Gametime UTC!)
                diff_as_local = abs((cand_dt - canon_local_dt.replace(tzinfo=None)).total_seconds()) / 3600.0
                diff_as_utc = abs((cand_dt - canonical.start_time_utc.replace(tzinfo=None)).total_seconds()) / 3600.0
                best_diff = min(diff_as_local, diff_as_utc)
                if best_diff <= 2.0:
                    date_score = 0.98
                    reasons.append("time match (naive local/UTC)")
                elif cand_dt.date() == canon_local_date or cand_dt.date() == canonical.start_time_utc.date():
                    date_score = 0.88
                    reasons.append("same calendar date")
                else:
                    return MatchEvaluation(False, 0.0, [f"rejected: date mismatch ({cand_dt.date()} vs {canon_local_date})"])
        elif cand_date is not None:
            if cand_date == canon_local_date:
                date_score = 0.92
                reasons.append("exact local date")
            elif cand_date == canonical.start_time_utc.date():
                date_score = 0.80
                reasons.append("same UTC date")
            else:
                return MatchEvaluation(False, 0.0, [f"rejected: date mismatch ({cand_date} vs {canon_local_date})"])
    else:
        reasons.append("no candidate date provided")

    # 4. Team matching (handles both 'Away at Home' and reversed 'Home vs Away'!)
    side_a, side_b = split_matchup_title(candidate_title)
    if side_a and side_b:
        sim_direct = (team_similarity(canonical.away_team, side_a) + team_similarity(canonical.home_team, side_b)) / 2.0
        sim_swap = (team_similarity(canonical.away_team, side_b) + team_similarity(canonical.home_team, side_a)) / 2.0
        # Also ensure BOTH teams individually meet a minimum similarity floor
        direct_min = min(team_similarity(canonical.away_team, side_a), team_similarity(canonical.home_team, side_b))
        swap_min = min(team_similarity(canonical.away_team, side_b), team_similarity(canonical.home_team, side_a))
        if sim_direct >= sim_swap:
            team_score = sim_direct
            min_single_team = direct_min
            reasons.append(f"team order match ({sim_direct:.2f})")
        else:
            team_score = sim_swap * 0.98
            min_single_team = swap_min
            reasons.append(f"reversed team match ({sim_swap:.2f})")
        if min_single_team < 0.50:
            return MatchEvaluation(False, round(min_single_team, 2), [f"rejected: opponent mismatch (min team sim {min_single_team:.2f})"])
    else:
        # Fallback for UFC or non-vs titles
        full_norm = normalize_text(candidate_title)
        away_hit = fuzz.partial_ratio(normalize_team_name(canonical.away_team), full_norm) / 100.0
        home_hit = fuzz.partial_ratio(normalize_team_name(canonical.home_team), full_norm) / 100.0
        if canonical.sport.lower() == "mma":
            team_score = fuzz.token_set_ratio(normalize_text(canonical.name), full_norm) / 100.0
            reasons.append(f"event title match ({team_score:.2f})")
        else:
            team_score = (away_hit + home_hit) / 2.0
            if min(away_hit, home_hit) < 0.55:
                return MatchEvaluation(False, round(team_score * 0.5, 2), ["rejected: missing team in title"])
            reasons.append(f"title team containment ({team_score:.2f})")

    # 5. Venue / City matching (prevents wrong home/away or neutral-site flex duplicates!)
    venue_score = 0.5  # neutral default when missing
    if candidate_venue and canonical.venue and canonical.venue != "TBD":
        va = normalize_text(canonical.venue)
        vb = normalize_text(candidate_venue)
        v_sim = fuzz.token_set_ratio(va, vb) / 100.0
        if v_sim >= 0.72:
            venue_score = 1.0
            reasons.append("venue match")
        elif candidate_city and canonical.city and normalize_text(candidate_city) == normalize_text(canonical.city):
            venue_score = 0.80
            reasons.append("city match (venue alias)")
        else:
            venue_score = 0.15
            reasons.append(f"warning: venue mismatch ({candidate_venue} vs {canonical.venue})")
    elif candidate_city and canonical.city:
        if normalize_text(candidate_city) == normalize_text(canonical.city):
            venue_score = 0.85
            reasons.append("city match")
        else:
            venue_score = 0.2
            reasons.append(f"warning: city mismatch ({candidate_city} vs {canonical.city})")

    # Weighted composite confidence
    if candidate_start is not None:
        confidence = 0.48 * team_score + 0.34 * date_score + 0.18 * venue_score
    else:
        confidence = 0.65 * team_score + 0.35 * venue_score

    # Penalize heavily if venue clearly disagrees (e.g., Pittsburgh vs Nashville NFL flex entry!)
    if venue_score < 0.30:
        confidence -= 0.22

    # Slight penalty for unlabeled women's candidate
    if canonical.gender == GenderCategory.WOMENS and cand_gender == GenderCategory.UNKNOWN:
        confidence -= 0.15

    confidence = max(0.0, min(1.0, round(confidence, 3)))
    return MatchEvaluation(accepted=confidence >= min_confidence, confidence=confidence, reasons=reasons)


# ---------------------------------------------------------------------------
# Comparison summary & ranking (STRICT comparable vs non-comparable separation!)
# ---------------------------------------------------------------------------


def recompute_comparison_summary(comp: ComparisonResult) -> ComparisonResult:
    """Recompute cheapest comparable price, lowest advertised price, deltas, and counts."""
    comp.marketplaces_total = len(comp.results)
    checked = 0
    successful = 0
    failed = 0
    comparable_items: list[tuple[int, int, MarketplaceSearchResult]] = []
    all_priced_items: list[tuple[int, MarketplaceSearchResult]] = []

    for r in comp.results:
        r.price_difference_from_cheapest_cents = None
        if r.progress_state in ("completed", "failed"):
            checked += 1
        if r.progress_state == "failed":
            failed += 1
        elif r.progress_state == "completed" and r.status in (
            "verified_live_listings",
            "event_starting_prices",
            "event_discovery_only",
        ):
            successful += 1

        unit_price = None
        p_status = r.price_verification_status
        if r.cheapest_eligible_listing and r.cheapest_eligible_listing.all_in_price_cents is not None:
            unit_price = r.cheapest_eligible_listing.all_in_price_cents
            p_status = r.cheapest_eligible_listing.price_verification_status
        elif r.advertised_starting_price and r.advertised_starting_price.price_per_ticket_cents is not None:
            unit_price = r.advertised_starting_price.price_per_ticket_cents
            p_status = r.advertised_starting_price.price_verification_status

        if unit_price is not None:
            all_priced_items.append((unit_price, r))
            if is_comparable_price(p_status):
                r.is_comparable = True
                rank_tie = VERIFICATION_PRIORITY.get(
                    PriceVerificationStatus(p_status) if isinstance(p_status, str) else p_status,
                    5,
                )
                comparable_items.append((unit_price, rank_tie, r))
            else:
                r.is_comparable = False
        else:
            r.is_comparable = False

    comp.marketplaces_checked = checked
    comp.marketplaces_successful = successful
    comp.marketplaces_failed = failed
    comp.comparable_count = len(comparable_items)
    comp.non_comparable_price_count = len(all_priced_items) - len(comparable_items)

    # Sort comparable strictly by (price, verification_priority)
    comparable_items.sort(key=lambda t: (t[0], t[1], t[2].marketplace_name))
    if comparable_items:
        best_price, _, best_r = comparable_items[0]
        comp.cheapest_comparable_marketplace = best_r.marketplace
        comp.cheapest_comparable_marketplace_name = best_r.marketplace_name
        comp.cheapest_comparable_price_cents = best_price
        comp.cheapest_comparable_total_cents = best_price * comp.requested_quantity
        comp.cheapest_comparable_verification_status = best_r.price_verification_status
        comp.cheapest_comparable_url = best_r.purchase_url
        comp.cheapest_verified_listing = best_r.cheapest_eligible_listing
        for price, _, r in comparable_items:
            r.price_difference_from_cheapest_cents = price - best_price
    else:
        comp.cheapest_comparable_marketplace = None
        comp.cheapest_comparable_marketplace_name = None
        comp.cheapest_comparable_price_cents = None
        comp.cheapest_comparable_total_cents = None
        comp.cheapest_comparable_verification_status = None
        comp.cheapest_comparable_url = None
        comp.cheapest_verified_listing = None

    # Track lowest advertised price separately (could include unverified/pre-fee — clearly labeled!)
    all_priced_items.sort(key=lambda t: (t[0], t[1].marketplace_name))
    if all_priced_items:
        low_price, low_r = all_priced_items[0]
        comp.lowest_advertised_marketplace = low_r.marketplace
        comp.lowest_advertised_marketplace_name = low_r.marketplace_name
        comp.lowest_advertised_price_cents = low_price
        if low_r.cheapest_eligible_listing:
            comp.lowest_advertised_fee_status = low_r.cheapest_eligible_listing.fee_inclusion_status
        elif low_r.advertised_starting_price:
            comp.lowest_advertised_fee_status = low_r.advertised_starting_price.fee_inclusion_status
        else:
            comp.lowest_advertised_fee_status = FeeInclusionStatus.UNAVAILABLE
    else:
        comp.lowest_advertised_marketplace = None
        comp.lowest_advertised_marketplace_name = None
        comp.lowest_advertised_price_cents = None
        comp.lowest_advertised_fee_status = None

    return comp
