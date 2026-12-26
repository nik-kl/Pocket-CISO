"""Answer checks: numbers/units, negation, modality and named roles of an answer against its quotes; value dimensions."""
from __future__ import annotations

import re
from typing import Iterable

from ..search.facts import DURATION_MIN, values_in
from ..search.normalize import FREQ_WORDS, TABLE_LABEL, UNIT_CANON, Vocab, analyze, fold


# Named roles and bodies: acronyms (CISO, BSI, SOC) and role nouns, also as the tail of a compound ("Küchenleitung", "CISO-Office")
ENTITY_RE = re.compile(r"\b(?:[A-ZÄÖÜ]{2,}[A-Za-z0-9]*(?:-[A-Za-zÄÖÜäöü]+)*|[\wÄÖÜäöüß-]*(?i:office|team|owner|leiter\w*|leitung|lead|admin\w*|beauftragte\w*|"
                       r"commander|desk|führung|vorstand|vorgesetzte\w*|behörde\w*|counsel|betrieb|mitarbeit\w+|dienstleister\w*|führungskräfte|"
                       r"benutzer\w*|nutzer\w*|employee\w*|staff|personal))\b")
NEG_RE = re.compile(r"\b(?:nicht|kein\w*|nie|niemals|ohne|untersagt\w*|verbot\w*|unzulassig\w*|ausgeschlossen|not|no|never|without|prohibit\w*|forbidden|cannot)\b")
MODAL_CLASSES = {
    "obligation": re.compile(r"\b(?:muss|mussen|musst|zwingend|verpflichtend\w*|verpflichtet|pflicht\w*|erforderlich|notwendig|must|shall|mandatory|required|requires|obligatory)\b"),
    "permission": re.compile(r"\b(?:darf|durfen|erlaubt|gestattet|zulassig|may|allowed|permitted|permits|authorized)\b"),
    "recommendation": re.compile(r"\b(?:soll|sollen|sollte|sollten|empfohlen|empfiehlt|should|recommended)\b"),
    "possibility": re.compile(r"\b(?:kann|konnen|can|could)\b"),
}



_SECTION = re.compile(r"§\s*[\d.]+")
_CARDINALS = ("ein one", "zwei two", "drei three", "vier four", "funf five", "sechs six", "sieben seven", "acht eight", "neun nine", "zehn ten", "elf eleven",
              "zwolf twelve", "dreizehn thirteen", "vierzehn fourteen", "funfzehn fifteen", "sechzehn sixteen", "siebzehn seventeen", "achtzehn eighteen",
              "neunzehn nineteen", "zwanzig twenty")
NUMBER_WORDS = {w: n for n, ws in enumerate(_CARDINALS, start=1) for w in ws.split()} | {
    w: n * 10 for n, ws in enumerate(("dreissig thirty", "vierzig forty", "funfzig fifty", "sechzig sixty", "siebzig seventy", "achtzig eighty", "neunzig ninety",
                                      "hundert hundred"), start=3) for w in ws.split()}
# in the quotes a number may begin a German compound or an ordinal ("dreimal", "sechsmonatig", "funfte"), but not another number or word ("vierteljahr", "achten")
_COMPOUND = re.compile(r"\b(?:(zwei|drei|vier|funf|sechs|sieben|neun|zehn|elf|zwolf)(?!zehn|zig|ssig|hundert|tausend|und|tel)|(ein|acht)(?=mal|fach|jahr|monat|woch|tag|stund|minut|stell))[a-z]+")
SAME_NUMBER = {"beide": 2, "beiden": 2, "both": 2, "twice": 2, "second": 2, "dritte": 3, "dritten": 3, "dritter": 3, "third": 3, "siebte": 7, "siebten": 7,
               "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10}
_UNIT_STEM = {"woch": "woche", "stund": "stunde", "minut": "minute"}
_WORD = "|".join(sorted(NUMBER_WORDS, key=len, reverse=True))
_COUNTED = re.compile(rf"\b({_WORD})(mal)?(?:\s+([a-z]+))?\b")
_BOUND = re.compile(
    r"(?<!\d )(?<!\d)\b(?:(?P<up>hochst\w*|maximal\w*|maximum|max|langstens|at most|(?:no|not) more than|nicht (?:mehr|langer) als|up to|bis zu|"
    r"innerhalb(?: von)?|binnen|within|weniger als|less than|fewer than|unter|under)"
    r"|(?P<late>spatestens|(?:no|not) later than|nicht spater als)"
    r"|(?P<low>mindest\w*|minimal\w*|minimum|min|wenigstens|fruhestens|at least|(?:no|not) less than|nicht weniger als|mehr als|more than|uber|ab))\b\W*"
    r"(?:(?:jedoch|aber|also|betragt|betragen|ist|sind|liegt|bei|von|is|are|of|but|however|nach|after)\s+){0,2}"
    rf"(?P<every>alle\s+|every\s+)?(?P<n>\d+(?:[.,]\d+)?|(?:{_WORD})\b)(?!\d)(?:\s+(?P<unit>[a-z]+))?(?P<ahead>\s+(?:vor|before|im voraus|in advance)\b)?")
_BOUND_AFTER = re.compile(rf"\b(?P<n>\d+(?:[.,]\d+)?|(?:{_WORD})\b)(?:\s+(?P<unit>[a-z]+))?\s+(?:oder|or)\s+(?:(?P<up>weniger|less|fewer)|mehr|more)\b")


def _bounds(folded: str) -> dict[str, set[tuple[bool, str | None]]]:
    """Number → (upper bound?, unit) wherever it is stated as a bound: "mindestens 12 und hochstens 64". "At least every 12 months"
    and "at the latest every 12 months" say the same, as do "at least" and "at the latest 14 days before"."""
    out: dict[str, set[tuple[bool, str | None]]] = {}

    def add(m: re.Match[str], upper: bool) -> None:
        n, unit = str(NUMBER_WORDS.get(m["n"], m["n"])).replace(",", "."), UNIT_CANON.get(m["unit"] or "")
        out.setdefault(n, set()).add((upper, unit))
        for _, minutes, _ in values_in(f"{n} {m['unit']}") if unit in DURATION_MIN else ():  # "zwei Jahre" = "24 Monate"
            out.setdefault(f"{minutes:g} min", set()).add((upper, None))

    folded = re.sub(r"\beine[mnrs]?\b", "ein", folded)
    for m in _BOUND.finditer(folded):
        upper = not m["ahead"] if m["late"] else bool(m["up"]) != bool(m["every"])
        upper = upper or bool(m["late"] and m["every"])
        add(m, upper)
    for m in _BOUND_AFTER.finditer(folded):
        add(m, bool(m["up"]))
    return out


def _twisted(answer: str, src: str) -> bool:
    """A bound of the answer that the quotes state for the same number (and unit, where both name one) only the other way round."""
    have = _bounds(src)
    for n, mine in _bounds(answer).items():
        for upper, unit in mine:
            theirs = {u for u, x in have.get(n, ()) if x == unit or not (x and unit)}
            if theirs and upper not in theirs:
                return True
    return False


def _times(folded: str) -> set[tuple[str, float]]:
    """Durations of a folded text, also those in words, by adjective ("jahrlich") or without a number ("im Quartal")."""
    f = re.sub(rf"\b({_WORD})(jahr|monat|woche?|tag|stunde?|minute?)[a-z]+", lambda m: f"{NUMBER_WORDS[m[1]]} {_UNIT_STEM.get(m[2], m[2])}", folded)  # "zwolfmonatig"
    f = re.sub(r"\b(jahr|monat|tag)e?s\b", r"\1", f)
    f = re.sub(rf"\b(?:{_WORD})(?:e[mnrs]?)?\b", lambda m: str(NUMBER_WORDS.get(m[0]) or 1), f)
    unit = r"(?:kalender|calendar )?((?:jahr|monat|woche|tag|stunde|minute|year|month|week|day|hour)e?[sn]?|werktag\w*)\b"
    f = re.sub(rf"(\d+)\s*(?:bis|to|oder|or|und|and|-|–)\s*(\d+)\s+{unit}", r"\1 \3 \2 \3", f)  # "zwei bis drei Tage"
    f = re.sub(rf"(\d+)\s+(?:\(\d+\)\s*)?(?:[a-z]+en?\s+)?{unit}", r"\1 \2", f)  # "zwei (2) Tage", "zwei volle Tage"
    f = re.sub(rf"\b({'|'.join(SAME_NUMBER)}|zweite[nrs]?)(?=\s+(?:tag|woche|monat|jahr|day|week|month|year)\b)", lambda m: str(SAME_NUMBER.get(m[1], 2)), f)  # "jeden dritten Monat"
    f = re.sub(r"\b(?:halbe[nrs]? jahr|half a year)\b", "6 monate", re.sub(r"\bquartal\w*|\bquarter\w*", "3 monate", f))
    f = re.sub(r"(?<!\d )\b(jahr|monat|woche|tag|stunde|minute|year|month|week|day|hour)(?=e?s?\b)", r"1 \1", f)
    return {(d, v) for d, v, _ in values_in(f) if d in ("time", "wd")}


def _in_words(answer: str, src: str) -> list[str]:
    """Numbers written as words that the quotes do not have, in words, in digits or as the same duration (folded texts)."""
    src = _SECTION.sub(" ", src)
    words = re.findall(r"[a-z]+", src)
    known = {NUMBER_WORDS[w] for w in words if w in NUMBER_WORDS and w not in ("ein", "one")} | {int(n) for n in re.findall(r"\d+", src)}
    known |= {NUMBER_WORDS[a or b] for a, b in _COMPOUND.findall(src)}
    # how often: "zweimal", "2 mal", "twice", "halbjahrlich"
    often = {NUMBER_WORDS[w] for w in re.findall(rf"\b({_WORD})mal", src)} | {NUMBER_WORDS.get(n) or int(n) for n in re.findall(rf"\b(\d+|{_WORD})\s+(?:mal|times)\b", src)}
    often |= {n for w, n in (("twice", 2), ("halbjahrlich", 2), ("semiannual", 2), ("vierteljahrlich", 4), ("quarterly", 4), ("quartalsweise", 4), ("monatlich", 12), ("monthly", 12)) if w in words}
    if re.search(r"\b(?:(?:im|pro|je|a|per) (?:jahr|year)|jahrlich|yearly|annually)\b", answer):  # "alle sechs Monate" is twice a year
        often |= {round(DURATION_MIN["y"] / v) for part in re.findall(r"\b(?:alle|jede[nrs]?|every)\s+(?:[\w-]+\s+)?[\w-]+", src) for d, v in _times(part) if d == "time" and v and abs(DURATION_MIN["y"] / v - round(DURATION_MIN["y"] / v)) < 0.02}
    tens = rf"\b({_WORD})und({'|'.join(w for w, n in NUMBER_WORDS.items() if n >= 20)})\b"
    compound = lambda text: {NUMBER_WORDS[a] + NUMBER_WORDS[b]: f"{a}und{b}" for a, b in re.findall(tens, text)}  # noqa: E731 "funfunddreissig"
    known |= set(compound(src))
    same, times, out = {SAME_NUMBER[w] for w in words if w in SAME_NUMBER}, _times(src), {w for n, w in compound(answer).items() if n not in known}
    for w, mal, unit in _COUNTED.findall(re.sub(r"\beine[mnrs]?\b", "ein", answer)):
        t = _times(f"{w} {unit}") if unit and not mal else set()
        if w in ("ein", "one") and not t:  # an article or a pronoun
            continue
        if not (t & times if t else NUMBER_WORDS[w] in often if mal else NUMBER_WORDS[w] in known | same):
            out.add(w)
    return sorted(out)


def _named(entity: str, quotes: str) -> bool:
    """An acronym stands there as a word of its own ("HR" is not in "Jahr", "IT" not in "mit"), with the role it is joined to
    ("IT-Leitung" is not "IT" here and "Geschaftsleitung" there); a role noun may be part of a compound."""
    if not entity[:2].isupper():
        return fold(entity) in fold(quotes)
    acronym, _, rest = entity.partition("-")
    word = rf"(?<![^\W_])(?:{re.escape(acronym)}|{re.escape(acronym.capitalize())}(?=-)" + (rf"|(?i:{re.escape(acronym)})" if len(acronym) > 2 else "") + r")s?(?![^\W_])"
    if not rest:
        return bool(re.search(word, quotes))
    stem = re.escape(re.sub(r"(?:en|es|er|[ens])$", "", rest) if len(rest) > 5 else rest)
    return bool(re.search(rf"{word}[-\s_]+(?i:{stem})|\b(?i:{stem})\w*\s+(?:(?:der|des|die|das|den|dem|fur|für|von|vom|of|the)\s+){{0,2}}{word}(?!-)", quotes))


def modal_classes(text: str) -> frozenset[str]:
    f = fold(text)
    return frozenset(k for k, rx in MODAL_CLASSES.items() if rx.search(f))


def entities(text: str) -> set[str]:
    return {e.strip("-") for e in ENTITY_RE.findall(text) if len(e.strip("-")) >= 2}


def numeric_terms(terms: Iterable[str]) -> set[str]:
    """Numbers, quantities ('24h') and identifiers ('tier2', 'tls1.3') — must be reproduced exactly."""
    return {t for t in terms if t[:1].isdigit() or re.fullmatch(r"[a-z]+\d[\d.]*", t)}


def answer_problems(answer: str, quotes: list[str], vocab: Vocab | None = None) -> list[str]:
    """Empty list = what the answer asserts stands in its quotes: every number with its unit and every identifier; the
    negation polarity of the best-matching quotes (all quotes when no term is shared, e.g. across languages) — a negation
    they lack ("ohne Beleg") or one they have and the answer drops ("fehlt"); no modality they lack; no "at most" for "at least"; numbers
    in words; every named role."""
    if not answer:
        return []
    st = set(analyze(answer, vocab))
    src = [set(analyze(q, vocab)) for q in quotes]
    problems = []
    missing = numeric_terms(st) - numeric_terms(set().union(*src))
    if missing:
        problems.append("Zahl/Einheit: " + ", ".join(sorted(missing)))
    top = max(len(st & s) for s in src)
    best = [q for q, s in zip(quotes, src) if len(st & s) == top]
    neg = [bool(NEG_RE.search(fold(q))) for q in best]
    if NEG_RE.search(fold(answer)) and not all(neg):
        problems.append("Verneinung ohne Beleg")
    elif not NEG_RE.search(fold(answer)) and any(neg):
        problems.append("Verneinung fehlt")
    if any(not modal_classes(answer) <= modal_classes(q) for q in best):
        problems.append("Modalität")
    joined = " ".join(quotes)
    a, s = fold(answer), fold(joined)
    if _twisted(a, s):
        problems.append("Grenze vertauscht")
    if words := _in_words(a, s):
        problems.append("Wert in Worten: " + ", ".join(words))
    problems += [f"Rolle/Stelle: {e}" for e in sorted(entities(answer)) if not _named(e, joined)]
    return problems


# ── value questions: the answer must carry a value of the asked dimension ──
# A value question ("wie oft", "how many", "bis wann", …) answered by a sentence of the right section without the value is a
# wrong answer even when the value sentence sat in the same window. Dimension from the question wording (generic
# interrogatives only); value check on the text with section references and table labels removed.
VALUE_DIMS = (
    ("frequency", re.compile(r"\b(?:wie oft|wie haufig|how often|how frequently|in welche\w* (?:abstand|abstanden|turnus|rhythmus)|intervall\w*|"
                            r"interval\w*|turnus|rhythmus)\b")),
    ("count", re.compile(r"\b(?:wie viele?\w*|wieviele?|how many|anzahl|number of)\b")),
    ("duration", re.compile(r"\b(?:wie lange?|fur wie lange?|how long|dauer|zeitraum)\b")),
    ("deadline", re.compile(r"\b(?:bis wann|ab wann|wann|innerhalb welche\w*|binnen welche\w*|nach wie viel\w*|wie schnell|wie fruh|frist\w*|"
                           r"deadline|by when|when|how (?:soon|quickly|fast)|within how)\b")),
)
_NUM_WORDS = r"(?:eine?[mnrs]?|zwei|drei|vier|funf|sechs|sieben|acht|neun|zehn|elf|zwolf|halbe\w*|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|an?|half an?)"
_TIME_UNITS = r"(?:sekunde|minute|stunde|werktag|arbeitstag|tag|woche|monat|quartal|jahr|second|minute|hour|business day|working day|day|week|month|quarter|year)(?:e?[sn]?|en)\b"
DURATION_IN_WORDS = re.compile(r"\b" + _NUM_WORDS + r"\s+" + _TIME_UNITS)
FREQ_IN_WORDS = re.compile(r"\b(?:(?:alle|jede[mnrs]?|every|each|je|pro|per)\s+(?:\d+|" + _NUM_WORDS + r"\s+)?\s*" + _TIME_UNITS + r"|\d+\s*-?\s*mal\b|"
                           r"(?:ein|zwei|drei|vier)mal|once|twice|\d+\s+times)")
DEADLINE_WORDS = re.compile(r"\b(?:unverzuglich\w*|sofort\w*|umgehend\w*|spatestens|immediately|promptly|without (?:undue )?delay|"
                            r"no later than|at the latest)\b")
DATE_OR_TIME = re.compile(r"\b\d{1,2}\.\s?\d{1,2}\.(?:\d{2,4})?|\b\d{1,2}(?::\d{2})?\s*uhr\b|\b\d{1,2}:\d{2}\b")
COUNT_WORDS = re.compile(r"\b(?:zwei|drei|vier|funf|sechs|sieben|acht|neun|zehn|elf|zwolf|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b")
INTERVAL_WORDS = re.compile(r"intervall|interval|zyklus|cycle|turnus|rhythmus|frequen|haufigkeit")
_CALENDAR = re.compile(r"\b(\d+\s*|(?:" + _NUM_WORDS + r"|fünf|zwölf|alle|jede[mnrs]?|every|each|je|pro|per)\s+)(?:kalender|calendar\s+)(?=" + _TIME_UNITS + ")", re.I)  # "30 Kalendertage" are 30 days


def value_dim(question: str) -> str:
    """Asked value dimension of a value question: frequency, count, duration, deadline, or 'value' (any value)."""
    f = fold(question)
    return next((dim for dim, rx in VALUE_DIMS if rx.search(f)), "value")


def has_value(dim: str, text: str) -> bool:
    """Does `text` carry a value of dimension `dim` (see value_dim)?"""
    plain = _CALENDAR.sub(r"\1", _SECTION.sub(" ", TABLE_LABEL.sub("", text)))
    f = fold(plain)
    vals = values_in(plain)
    time = any(d in ("time", "wd") for d, _, _ in vals) or bool(DURATION_IN_WORDS.search(f))  # working days count as time
    # a duration labelled as interval ("Prüfintervall: 12 Monate", "cycle: 6 months") is a frequency
    freq = any(w in FREQ_WORDS for w in re.findall(r"[a-z]+", f)) or bool(FREQ_IN_WORDS.search(f)) or (time and bool(INTERVAL_WORDS.search(f)))
    if dim == "frequency":
        return freq
    if dim == "duration":
        return time
    if dim == "deadline":
        return time or bool(DEADLINE_WORDS.search(f) or DATE_OR_TIME.search(f))
    if dim == "count":
        return bool(vals) or time or bool(COUNT_WORDS.search(f))
    return bool(vals) or time or freq


# Organisational units that answer a who-question without a role noun ("die Rechtsabteilung", "das Facility Management",
# "the Works Council"): generic suffixes only, never names from a corpus. Used for the key sentence (stage 1).
ORG_UNIT_RE = re.compile(r"\b[\wäöüß-]*(?:abteilung|bereich|referat|gremium|ausschuss|management|verwaltung|zentrale|dienst|stelle|"
                         r"(?:betriebs|personal|bei|aufsichts)rat|department|division|unit|committee|board|council|center|centre)\b", re.I)


def names_actor(text: str) -> bool:
    return bool(entities(text) or ORG_UNIT_RE.search(text))
