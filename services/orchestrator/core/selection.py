"""
core/selection.py — Pré-sélection des pièces d'un dossier selon la famille d'assurance.

Un formulaire d'assurance porte sur un événement : une maladie, un accident,
une perte de gain, une invalidité. Tout le dossier n'y a pas sa place : un
rapport de 2019 sur une autre affection « met trop de choses » dans un rapport
d'accident de 2026, et peut nuire au patient. La règle dépend de la famille :

- maladie, accident : les pièces datées à partir de la date de début ;
- perte de gain : idem, mais les pièces antérieures sont proposées au médecin
  plutôt qu'écartées d'office (trop d'information pénalise, une omission aussi) ;
- invalidité : tout le dossier.

Une pièce sans date trouvée n'est jamais classée d'office : elle va au médecin.
Filet contre l'oubli : une pièce n'est écartée d'office que si toutes les dates
lisibles de son texte (hors naissance, `date_max_texte`) sont antérieures à la
date de début. Une seule date à partir du début (un antécédent pris pour la
date de la pièce, un rendez-vous prévu) et elle va au médecin.
Ce module ne fait que proposer. Le médecin relit et décide ; rien n'est écarté
en silence, chaque pièce porte la raison de son classement.

Module pur : ni réseau, ni fichier, ni journal.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Iterable

FAMILLES = ("maladie", "accident", "perte_de_gain", "invalidite")
# Familles où la date de début décide.
FAMILLES_DATEES = ("maladie", "accident", "perte_de_gain")

RETENUE = "retenue"
A_DECIDER = "a_decider"
ECARTEE = "ecartee"

# Code → phrase courte, montrée au médecin et reprise dans la fiche de sélection.
RAISONS = {
    "posterieure": "datée à partir de la date de début",
    "anterieure": "antérieure à la date de début",
    "anterieure_au_choix": "antérieure à la date de début : au choix du médecin",
    "date_absente": "sans date : au choix du médecin",
    "plusieurs_dates": "plusieurs dates dans la pièce, dont une à partir de la date de début : à vous de voir",
    "invalidite": "invalidité : tout le dossier est retenu",
    "illisible": "document illisible : aucun texte lu",
}

_DMY = re.compile(r"^\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\s*$")
_ISO = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})\s*$")


def parse_date(value: Any) -> date | None:
    """JJ.MM.AAAA (ou AAAA-MM-JJ, celui d'un champ date de navigateur) → date ; None sinon."""
    text = str(value or "")
    match = _DMY.match(text)
    if match:
        day, month, year = (int(g) for g in match.groups())
    else:
        match = _ISO.match(text)
        if not match:
            return None
        year, month, day = (int(g) for g in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def format_date(value: date) -> str:
    return f"{value.day:02d}.{value.month:02d}.{value.year}"


def _raison(code: str) -> dict[str, str]:
    return {"code": code, "texte": RAISONS[code]}


def _classer(fiche: dict[str, Any], famille: str, debut: date | None) -> tuple[str, str]:
    """(groupe, code de raison) d'une pièce."""
    if fiche.get("lisible") is False:
        return ECARTEE, "illisible"
    if famille == "invalidite":
        return RETENUE, "invalidite"
    piece_date = parse_date(fiche.get("date_document")) if fiche.get("date_trouvee") else None
    if piece_date is None or debut is None:
        return A_DECIDER, "date_absente"
    # Le jour même compte comme « à partir de ».
    if piece_date >= debut:
        return RETENUE, "posterieure"
    if famille == "perte_de_gain":
        return A_DECIDER, "anterieure_au_choix"
    latest = parse_date(fiche.get("date_max_texte"))
    if latest is not None and latest >= debut:
        return A_DECIDER, "plusieurs_dates"
    return ECARTEE, "anterieure"


def preselectionner(fiches: Iterable[dict[str, Any]], famille: str,
                    date_debut: str | date | None) -> list[dict[str, Any]]:
    """
    Pré-sélection de chaque pièce selon la règle de la famille.

    Args:
        fiches: une par pièce, `{id, date_document, date_trouvee, date_max_texte?, lisible?}`.
            Dates au format JJ.MM.AAAA ; seule une date trouvée (retrouvée
            dans le texte de la pièce) est prise en compte. `date_max_texte` :
            la plus récente date du texte, hors naissance (core/pieces.py).
        famille: l'une de FAMILLES.
        date_debut: date de début de l'événement ; sans objet pour l'invalidité.

    Returns:
        Pour chaque pièce, dans l'ordre reçu : `{id, retenue, groupe, raison}`,
        `raison` = `{code, texte}`. Seul le groupe « retenue » est coché.
    """
    if famille not in FAMILLES:
        raise ValueError(f"famille inconnue : {famille}")
    debut = date_debut if isinstance(date_debut, date) else parse_date(date_debut)
    if famille in FAMILLES_DATEES and debut is None:
        raise ValueError("date de début requise pour cette famille")
    out = []
    for fiche in fiches:
        groupe, code = _classer(fiche, famille, debut)
        out.append({"id": fiche["id"], "retenue": groupe == RETENUE, "groupe": groupe,
                    "raison": _raison(code)})
    return out
