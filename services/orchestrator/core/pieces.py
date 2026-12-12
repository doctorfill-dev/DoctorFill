"""
core/pieces.py — Fiche de chaque pièce d'un dossier, pour le tri par date.

Parcours « tri par date » (docs/wiki/Tri-par-date.md) : avant de remplir le
formulaire, chaque pièce lue reçoit une fiche — date de rédaction, type,
auteur, résumé d'une ligne, extrait qui porte la date. Le médecin trie ensuite
les pièces à partir de ces fiches ; core/selection.py propose un tri.

La date décide de tout : elle est donc contrôlée sans modèle. L'extrait
rendu avec la date (`source_date`) doit être recopié tel quel du texte que le
modèle a lu et contenir la date, sous l'une des écritures courantes
(15.03.2026, 15/3/26, 2026-03-15, « 15 mars 2026 », espaces laissés par l'OCR
au milieu des chiffres). Une date de naissance (« née le », « date de
naissance ») n'est jamais celle de la pièce. Sinon la date n'est pas fiable et
la pièce va au médecin, comme une pièce sans date.

« Aujourd'hui » est le jour à Zurich, pas celui du serveur (UTC dans le
conteneur) : entre minuit et 1 h ou 2 h, les deux diffèrent.

Une panne du modèle sur une pièce ne fait pas échouer le cas : la pièce reste,
sans date fiable.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import unicodedata
from datetime import date, datetime, timezone
from typing import Any, Dict
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

import extraction
from prompts import PIECE_TYPES, build_piece_card_messages, piece_card_schema

# Début et fin d'une pièce longue : la date est en en-tête ou près de la signature.
PIECE_HEAD_CHARS = int(os.getenv("PIECE_HEAD_CHARS", "4000"))
PIECE_TAIL_CHARS = int(os.getenv("PIECE_TAIL_CHARS", "2000"))
PIECE_CARD_MAX_TOKENS = int(os.getenv("PIECE_CARD_MAX_TOKENS", "512"))

RESUME_MAX_WORDS = 25

try:
    _ZONE = ZoneInfo("Europe/Zurich")
except ZoneInfoNotFoundError:          # image sans données de fuseau : heure du serveur
    _ZONE = None
    logging.getLogger(__name__).warning("Fuseau Europe/Zurich introuvable : dates à l'heure du serveur.")


def now_local(now: datetime | None = None) -> datetime:
    """Heure à Zurich (`now` : un instant donné, pour les tests)."""
    now = now or datetime.now(timezone.utc)
    return now.astimezone(_ZONE) if _ZONE else now.astimezone()


def today_local(now: datetime | None = None) -> date:
    """Le jour à Zurich."""
    return now_local(now).date()

_SHORT_TEXT_CHARS = 160

_MONTHS = (
    ("janvier", "janv"), ("fevrier", "fevr", "fev"), ("mars",), ("avril", "avr"), ("mai",),
    ("juin",), ("juillet", "juil"), ("aout",), ("septembre", "sept"), ("octobre", "oct"),
    ("novembre", "nov"), ("decembre", "dec"),
)
_MONTH_NUMBER = {name: i + 1 for i, names in enumerate(_MONTHS) for name in names}

_NUMERIC = re.compile(r"^(\d{1,2})\s*[./-]\s*(\d{1,2})\s*[./-]\s*(\d{2}|\d{4})$")
_ISO = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_NAMED = re.compile(r"^(\d{1,2})(?:er)?\s+([a-z]+)\.?\s+(\d{4})$")


def _fold(text: str) -> str:
    """Minuscules, sans accents : « Février » et « fevrier » se comparent."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def normalize_date(value: Any, today: date | None = None) -> date | None:
    """
    Date rendue par le modèle → date, quelle que soit son écriture.

    Une année à deux chiffres est lue dans le siècle qui ne la place pas dans
    le futur (« 7.4.38 » : 1938).
    """
    text = _fold(str(value or "").strip())
    if not text:
        return None
    today = today or today_local()
    match = _NUMERIC.match(text)
    if match:
        day, month, year = (int(g) for g in match.groups())
        if len(match.group(3)) == 2:
            year += 2000 if 2000 + year <= today.year else 1900
    elif _ISO.match(text):
        year, month, day = (int(g) for g in _ISO.match(text).groups())
    elif _NAMED.match(text):
        day_s, month_name, year_s = _NAMED.match(text).groups()
        month = _MONTH_NUMBER.get(month_name)
        if month is None:
            return None
        day, year = int(day_s), int(year_s)
    else:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _spaced(number: str) -> str:
    """Chiffres d'un nombre, une espace d'OCR tolérée entre deux (« 1 2 » pour 12)."""
    return r"\s?".join(number)


def _alternatives(*forms: str) -> str:
    return "(?:" + "|".join(_spaced(f) for f in dict.fromkeys(forms)) + ")"


def date_pattern(value: date) -> re.Pattern:
    """Toutes les écritures courantes de `value`, à chercher dans un texte replié (_fold)."""
    days = _alternatives(str(value.day), f"{value.day:02d}")
    months = _alternatives(str(value.month), f"{value.month:02d}")
    year4 = _spaced(str(value.year))
    year2 = _spaced(f"{value.year % 100:02d}")
    sep = r"\s*[./-]\s*"
    names = "|".join(_MONTHS[value.month - 1])
    # Année à deux chiffres : prudence, « 15.03.20 26 » peut être 2026 coupé
    # par l'OCR. Seule une heure peut suivre (« 15.03.26 10h », « 15.03.26 8:15 »).
    after2 = r"(?:(?!\s?\d)|(?=\s\d{1,2}\s?[:h]))"
    return re.compile(
        rf"(?<!\d){days}{sep}{months}{sep}{year4}(?!\d)"                # 15.03.2026, 15.03.2026 14:30
        rf"|(?<!\d){days}{sep}{months}{sep}{year2}{after2}"             # 15/3/26, 15.03.26 10h
        rf"|(?<!\d){year4}\s*-\s*{months}\s*-\s*{days}(?!\d)"          # 2026-03-15
        rf"|(?<!\d){days}(?:er)?\s+(?:{names})\.?\s+{year4}(?!\d)"     # 15 mars 2026, 1er mars 2026
    )


def date_in_text(value: date, text: str) -> bool:
    """La date figure-t-elle dans le texte, sous l'une de ses écritures courantes ?"""
    return bool(date_pattern(value).search(_fold(text)))


# Mots qui, juste avant une date, en font une date de naissance (texte replié).
_BIRTH = re.compile(r"(?:\bnee?\s*(?:\(\s*e\s*\))?\s+le|\bdate\s+de\s+naissance|\bnaissance)\s*:?\s*$")
_BIRTH_CONTEXT_CHARS = 40


def _flat(text: str) -> str:
    """Texte replié (_fold), espaces ramenées à une seule."""
    return " ".join(_fold(text).split())


def source_supports_date(value: date, source: Any, seen_text: str) -> bool:
    """
    L'extrait `source` justifie-t-il la date de la pièce ?

    Il doit être recopié tel quel du texte lu (aux espaces près), contenir la
    date, et ne pas en faire une date de naissance : ni dans l'extrait, ni dans
    les mots qui le précèdent dans le texte.
    """
    src, text = _flat(str(source or "")), _flat(seen_text)
    found = date_pattern(value).search(src) if src else None
    if found is None:
        return False
    start = text.find(src)
    while start != -1:
        before = text[max(0, start - _BIRTH_CONTEXT_CHARS):start] + src[:found.start()]
        if not _BIRTH.search(before):
            return True
        start = text.find(src, start + 1)
    return False


def piece_excerpt(text: str, head: int | None = None, tail: int | None = None) -> tuple[str, bool]:
    """
    Texte envoyé au modèle : la pièce entière, ou son début et sa fin.

    Returns:
        (extrait, partiel). `partiel` vaut True quand le milieu est omis.
    """
    head = PIECE_HEAD_CHARS if head is None else head
    tail = PIECE_TAIL_CHARS if tail is None else tail
    if len(text) <= head + tail + _SHORT_TEXT_CHARS:
        return text, False
    return text[:head] + "\n\n[…]\n\n" + text[-tail:], True


def _line(value: Any, limit: int) -> str | None:
    text = " ".join(str(value or "").split())
    return text[:limit] or None


def card_from_answer(answer: Dict[str, Any], seen_text: str, today: date | None = None) -> Dict[str, Any]:
    """
    Fiche d'une pièce à partir de la réponse du modèle, contrôlée sans modèle.

    Args:
        seen_text: le texte que le modèle a lu. La date rendue doit s'y trouver.
    """
    today = today or today_local()
    parsed = normalize_date(answer.get("date_document"), today)
    # Une pièce ne peut pas être rédigée après aujourd'hui : c'est une date citée
    # (rendez-vous, intervention prévue), pas celle de la pièce.
    reliable = (parsed is not None and parsed <= today and date_in_text(parsed, seen_text)
                and source_supports_date(parsed, answer.get("source_date"), seen_text))
    kind = str(answer.get("type") or "").strip().lower()
    resume = _line(answer.get("resume"), 400)
    if resume:
        resume = " ".join(resume.split()[:RESUME_MAX_WORDS])
    return {
        "date_document": f"{parsed.day:02d}.{parsed.month:02d}.{parsed.year}" if parsed else None,
        "date_fiable": reliable,
        "type": kind if kind in PIECE_TYPES else "autre",
        "auteur": _line(answer.get("auteur"), 120),
        "resume": resume,
        "source_date": _line(answer.get("source_date"), 120),
    }


def empty_card() -> Dict[str, Any]:
    """Fiche d'une pièce que le modèle n'a pas pu lire : rien n'est supposé."""
    return {"date_document": None, "date_fiable": False, "type": "autre", "auteur": None,
            "resume": None, "source_date": None}


async def read_piece(client: httpx.AsyncClient, url: str, model: str, filename: str, text: str,
                     llm_sem: asyncio.Semaphore) -> tuple[Dict[str, Any], str | None]:
    """
    Fiche d'une pièce, par le modèle déjà configuré.

    Returns:
        (fiche, erreur). `erreur` est le type de l'exception quand le modèle
        n'a pas répondu ; la fiche est alors vide, sans date fiable.
    """
    excerpt, partial = piece_excerpt(text)
    for attempt in range(2):
        try:
            answer = await extraction.call_json(
                client, url, model, build_piece_card_messages(filename, excerpt, partial),
                piece_card_schema(), "fiche_piece", llm_sem, PIECE_CARD_MAX_TOKENS)
            return card_from_answer(answer, excerpt), None
        except extraction.ContextOverflow as exc:
            if attempt:
                return empty_card(), type(exc).__name__
            # Une seule reprise, sur un extrait quatre fois plus court.
            excerpt, partial = piece_excerpt(text, PIECE_HEAD_CHARS // 4, PIECE_TAIL_CHARS // 4)
        except Exception as exc:  # panne du modèle : la pièce reste, sans date fiable
            return empty_card(), type(exc).__name__
    return empty_card(), "ContextOverflow"
