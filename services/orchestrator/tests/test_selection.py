"""
Tri par date, partie sans service : règle de famille, contrôle de la date,
fiche d'une pièce, consignes par famille. Données fictives uniquement.
"""

import asyncio
import hashlib
import json
from datetime import date, datetime, timezone

import httpx
import pytest

import extraction
import prompts
from core import pieces
from core.selection import A_DECIDER, ECARTEE, RETENUE, parse_date, preselectionner
from tests import fakes

DEBUT = "01.03.2026"


def _fiche(piece_id, when, trouvee=True, lisible=True):
    return {"id": piece_id, "date_document": when, "date_trouvee": trouvee, "lisible": lisible}


FICHES = [
    _fiche("avant", "28.02.2026"),
    _fiche("jour", "01.03.2026"),
    _fiche("apres", "15.04.2026"),
    _fiche("sans", None, trouvee=False),
    _fiche("douteuse", "15.04.2026", trouvee=False),
    _fiche("illisible", None, trouvee=False, lisible=False),
]


def _by_id(famille, debut=DEBUT):
    return {p["id"]: p for p in preselectionner(FICHES, famille, debut)}


# --- Règle de famille ---------------------------------------------------------

@pytest.mark.parametrize("famille", ["maladie", "accident"])
def test_illness_and_accident_keep_pieces_from_the_start_date(famille):
    got = _by_id(famille)
    assert (got["avant"]["groupe"], got["avant"]["retenue"]) == (ECARTEE, False)
    assert got["avant"]["raison"] == {"code": "anterieure", "texte": "antérieure à la date de début"}
    # Le jour même compte comme « à partir de ».
    assert (got["jour"]["groupe"], got["jour"]["retenue"]) == (RETENUE, True)
    assert (got["apres"]["groupe"], got["apres"]["retenue"]) == (RETENUE, True)


def test_loss_of_earnings_offers_earlier_pieces_to_the_doctor():
    got = _by_id("perte_de_gain")
    assert (got["avant"]["groupe"], got["avant"]["retenue"]) == (A_DECIDER, False)
    assert got["avant"]["raison"]["texte"] == "antérieure à la date de début : au choix du médecin"
    assert got["jour"]["retenue"] and got["apres"]["retenue"]


def test_disability_keeps_the_whole_file_even_without_a_start_date():
    got = _by_id("invalidite", None)
    readable = [p for pid, p in got.items() if pid != "illisible"]
    assert all(p["retenue"] and p["groupe"] == RETENUE for p in readable)
    assert got["sans"]["raison"]["code"] == "invalidite"


@pytest.mark.parametrize("famille", ["maladie", "accident", "perte_de_gain"])
def test_a_piece_without_a_date_found_in_the_text_goes_to_the_doctor(famille):
    got = _by_id(famille)
    for pid in ("sans", "douteuse"):
        assert (got[pid]["groupe"], got[pid]["retenue"]) == (A_DECIDER, False)
        assert got[pid]["raison"]["texte"] == "sans date : au choix du médecin"


@pytest.mark.parametrize("famille", ["maladie", "perte_de_gain", "invalidite"])
def test_an_unreadable_piece_is_listed_not_hidden(famille):
    got = _by_id(famille, DEBUT)
    assert (got["illisible"]["groupe"], got["illisible"]["retenue"]) == (ECARTEE, False)
    assert got["illisible"]["raison"]["code"] == "illisible"


def test_rule_keeps_order_and_rejects_bad_input():
    assert [p["id"] for p in preselectionner(FICHES, "maladie", DEBUT)] == [f["id"] for f in FICHES]
    assert preselectionner(FICHES, "accident", date(2026, 3, 1)) == preselectionner(FICHES, "accident", DEBUT)
    with pytest.raises(ValueError):
        preselectionner(FICHES, "voyage", DEBUT)
    with pytest.raises(ValueError):
        preselectionner(FICHES, "maladie", None)


def test_parse_date_accepts_swiss_and_browser_formats():
    assert parse_date("01.03.2026") == date(2026, 3, 1)
    assert parse_date("2026-03-01") == date(2026, 3, 1)
    assert parse_date("31.02.2026") is None
    assert parse_date("mars 2026") is None


# --- Contrôle de la date, sans modèle ----------------------------------------

TODAY = date(2026, 12, 12)


@pytest.mark.parametrize("text", [
    "Lausanne, le 05.03.2026",
    "Lausanne, le 5.3.2026",
    "Lausanne, le 5.3.26",
    "Lausanne, le 05/03/2026",
    "Lausanne, le 5 mars 2026",
    "LAUSANNE, LE 5 MARS 2026",
    "Daté du 2026-03-05.",
    "le 0 5.03.2026",                       # espace d'OCR dans le jour
    "le 05. 03. 2026",                      # espaces autour des points
    "le 05.03.20 26",                       # espace d'OCR dans l'année
    "Examen du 05.03.2026 14:30",           # suivie d'une heure
    "05.03.2026 08:15",
    "05.03.26 10h",
    "le 05.03.26 8:15",
    "le 0 5.03.2026 14:30",                 # espace d'OCR et heure
])
def test_the_date_is_found_whatever_its_writing(text):
    assert pieces.date_in_text(date(2026, 3, 5), text)


@pytest.mark.parametrize("text", [
    "Lausanne, le 15.03.2026",              # autre jour
    "Lausanne, le 05.03.2025",              # autre année
    "Lausanne, le 05.03.20261",             # nombre plus long
    "le 05.03.26 12",                       # deux chiffres puis un nombre : pas une heure
    "Rendez-vous en mars 2026",             # pas de jour
    "Aucune date ici.",
])
def test_a_date_absent_from_the_text_is_not_found(text):
    assert not pieces.date_in_text(date(2026, 3, 5), text)


def test_first_of_the_month_and_accents():
    assert pieces.date_in_text(date(2026, 2, 1), "Genève, le 1er février 2026")
    assert pieces.date_in_text(date(2026, 2, 1), "Geneve, le 1 fevrier 2026")
    assert pieces.date_in_text(date(2026, 8, 20), "le 20 août 2026")


@pytest.mark.parametrize("value, expected", [
    ("05.03.2026", date(2026, 3, 5)), ("5.3.26", date(2026, 3, 5)), ("7.4.38", date(1938, 4, 7)),
    ("2026-03-05", date(2026, 3, 5)), ("5 mars 2026", date(2026, 3, 5)), ("1er février 2026", date(2026, 2, 1)),
    ("", None), ("mars 2026", None), ("31.02.2026", None), ("hier", None),
])
def test_returned_dates_are_normalized(value, expected):
    assert pieces.normalize_date(value, TODAY) == expected


def test_card_is_checked_against_the_text_the_model_read():
    text = "# Consultation\n\nLausanne, le 5 mars 2026\n\nLombalgie. Patient né le 02.02.1985."
    card = pieces.card_from_answer({"date_document": "05.03.2026", "type": "consultation",
                                    "auteur": " Dr  Test ", "resume": "mot " * 40,
                                    "source_date": "Lausanne, le 5 mars 2026"}, text, TODAY)
    assert card["date_document"] == "05.03.2026" and card["date_trouvee"] is True
    assert card["auteur"] == "Dr Test"
    assert len(card["resume"].split()) == pieces.RESUME_MAX_WORDS

    invented = pieces.card_from_answer({"date_document": "06.03.2026", "type": "radio"}, text, TODAY)
    assert invented["date_document"] == "06.03.2026" and invented["date_trouvee"] is False
    assert invented["type"] == "autre"                      # hors liste fermée

    future = pieces.card_from_answer({"date_document": "05.03.2027"}, text + " Contrôle le 05.03.2027.", TODAY)
    assert future["date_trouvee"] is False                   # une pièce n'est pas datée du futur

    empty = pieces.card_from_answer({"date_document": ""}, text, TODAY)
    assert empty["date_document"] is None and empty["date_trouvee"] is False


def test_a_two_digit_year_is_not_read_inside_a_longer_number():
    # « 05.03.20 26 » : 2026 coupé par l'OCR, pas le 05.03.2020.
    assert not pieces.date_in_text(date(2020, 3, 5), "le 05.03.20 26")
    assert pieces.date_in_text(date(2020, 3, 5), "le 05.03.20 10h")


def test_the_source_must_be_copied_from_the_text_and_hold_the_date():
    text = "# Consultation\n\nLausanne,  le 5 mars 2026\n\nLombalgie."
    answer = {"date_document": "05.03.2026", "type": "consultation"}
    ok = pieces.card_from_answer({**answer, "source_date": "Lausanne, le 5 mars 2026"}, text, TODAY)
    assert ok["date_trouvee"] is True                        # aux espaces près
    for source in ("", "Genève, le 5 mars 2026",            # pas dans le texte
                   "Lausanne,"):                            # dans le texte, sans la date
        card = pieces.card_from_answer({**answer, "source_date": source}, text, TODAY)
        assert card["date_trouvee"] is False, source


@pytest.mark.parametrize("text, source", [
    ("Patiente née le 05.03.1985. Lausanne, le 12.03.2026", "née le 05.03.1985"),
    ("Patiente née le 05.03.1985. Lausanne, le 12.03.2026", "05.03.1985"),
    ("Patient né le 05.03.1985.", "05.03.1985"),
    ("Patient(e) né(e) le 05.03.1985.", "05.03.1985"),
    ("Date de naissance : 05.03.1985", "Date de naissance : 05.03.1985"),
    ("NAISSANCE : 05.03.1985", "05.03.1985"),
])
def test_a_birth_date_is_never_the_date_of_the_piece(text, source):
    card = pieces.card_from_answer({"date_document": "05.03.1985", "source_date": source}, text, TODAY)
    assert card["date_document"] == "05.03.1985" and card["date_trouvee"] is False


@pytest.mark.parametrize("text", [
    "Date de naiss. : 01.02.1980", "Date de naissance: 01.02.1980", "DDN 01.02.1980", "ddn: 01.02.1980",
    "DN: 01.02.1980", "DN 01.02.1980", "geb. 01.02.1980", "geb. am 01.02.1980", "geboren am 01.02.1980",
    "Geburtsdatum: 01.02.1980", "Data di nascita: 01.02.1980", "nato il 01.02.1980", "Nata il 01.02.1980",
    "Date of birth: 01.02.1980", "DOB 01.02.1980", "DOB: 01.02.1980",
    "born 01.02.1980", "Born on 01.02.1980",
])
def test_birth_date_variants_are_recognised(text):
    card = pieces.card_from_answer({"date_document": "01.02.1980", "source_date": "01.02.1980"}, text, TODAY)
    assert card["date_trouvee"] is False, text
    assert pieces.latest_date(text, TODAY) is None, text


@pytest.mark.parametrize("text", [
    "ADN 01.02.1980",                       # « dn » dans un mot
    "Mdn: 01.02.1980",
    "Gebiet 01.02.1980",                    # « geb » au début d'un mot
    "abgeb. 01.02.1980",                    # « geb » à la fin d'un mot
    "Abdomen, le 01.02.1980",
    "Reborn 01.02.1980",                    # « born » à la fin d'un mot
])
def test_words_that_only_contain_a_birth_marker_do_not_count(text):
    card = pieces.card_from_answer({"date_document": "01.02.1980", "source_date": "01.02.1980"}, text, TODAY)
    assert card["date_trouvee"] is True, text
    assert pieces.latest_date(text, TODAY) == date(1980, 2, 1), text


def test_latest_date_of_the_text():
    text = ("Patiente née le 01.02.1985. Hospitalisée le 3 février 2019. Lausanne, le 05.03.2026. "
            "Contrôle prévu le 15.01.27 10h.")
    assert pieces.latest_date(text, TODAY) == date(2027, 1, 15)        # un rendez-vous compte
    assert pieces.latest_date("Rapport du 2019-06-12, revu le 1er juillet 2019.", TODAY) == date(2019, 7, 1)
    assert pieces.latest_date("Aucune date, version 3.5.2.", TODAY) is None
    # Une naissance n'entre jamais dans le calcul, même plus récente que tout le reste.
    assert pieces.latest_date("Rapport du 12.06.2019. Enfant né le 01.02.2024.", TODAY) == date(2019, 6, 12)


def test_an_antecedent_taken_for_the_date_of_a_recent_piece_goes_to_the_doctor():
    """Le modèle prend la date d'un antécédent ; la pièce récente n'est pas écartée d'office."""
    text = "Lausanne, le 05.03.2026\n\nAntécédent : hospitalisé le 03.02.2019 pour pneumonie."
    card = pieces.card_from_answer({"date_document": "03.02.2019", "source_date": "hospitalisé le 03.02.2019"},
                                   text, TODAY)
    assert card["date_trouvee"] is True                     # la date est bien dans le texte…
    fiche = {"id": "recente", **card, "date_max_texte": "05.03.2026"}
    for famille in ("maladie", "accident"):
        (out,) = preselectionner([fiche], famille, DEBUT)
        assert (out["groupe"], out["retenue"], out["raison"]["code"]) == (A_DECIDER, False, "plusieurs_dates")
        assert out["raison"]["texte"].endswith("à vous de voir")


@pytest.mark.parametrize("famille, groupe, code", [
    ("maladie", ECARTEE, "anterieure"), ("accident", ECARTEE, "anterieure"),
    ("perte_de_gain", A_DECIDER, "anterieure_au_choix"), ("invalidite", RETENUE, "invalidite"),
])
def test_a_piece_whose_dates_are_all_older_keeps_its_group(famille, groupe, code):
    fiche = _fiche("ancienne", "12.06.2019") | {"date_max_texte": "30.06.2019"}
    (out,) = preselectionner([fiche], famille, DEBUT)
    assert (out["groupe"], out["raison"]["code"]) == (groupe, code)


@pytest.mark.parametrize("famille, groupe, code", [
    ("perte_de_gain", A_DECIDER, "anterieure_au_choix"), ("invalidite", RETENUE, "invalidite"),
])
def test_the_safety_net_changes_nothing_for_loss_of_earnings_and_disability(famille, groupe, code):
    fiche = _fiche("recente", "12.06.2019") | {"date_max_texte": "05.03.2026"}
    (out,) = preselectionner([fiche], famille, DEBUT)
    assert (out["groupe"], out["raison"]["code"]) == (groupe, code)
    retenue = _fiche("apres", "05.03.2026") | {"date_max_texte": "05.03.2026"}
    assert preselectionner([retenue], "maladie", DEBUT)[0]["groupe"] == RETENUE


def test_the_same_date_elsewhere_than_the_birth_date_is_found():
    text = "Patiente née le 05.03.2026 (nouveau-né). Maternité, le 05.03.2026 : sortie."
    card = pieces.card_from_answer({"date_document": "05.03.2026", "source_date": "05.03.2026"}, text, TODAY)
    assert card["date_trouvee"] is True


def test_today_is_the_day_in_zurich_not_on_the_server():
    # 23 h 30 UTC le 4 mars = 0 h 30 le 5 mars à Zurich.
    late = datetime(2026, 3, 4, 23, 30, tzinfo=timezone.utc)
    assert pieces.today_local(late) == date(2026, 3, 5)
    assert pieces.now_local(late).strftime("%d.%m.%Y %H:%M") == "05.03.2026 00:30"
    summer = datetime(2026, 7, 1, 22, 15, tzinfo=timezone.utc)      # heure d'été : UTC+2
    assert pieces.now_local(summer).strftime("%d.%m.%Y %H:%M") == "02.07.2026 00:15"


def test_a_card_written_today_in_zurich_is_not_in_the_future(monkeypatch):
    monkeypatch.setattr(pieces, "datetime", _Clock(datetime(2026, 3, 4, 23, 30, tzinfo=timezone.utc)))
    card = pieces.card_from_answer({"date_document": "05.03.2026", "source_date": "le 05.03.2026"},
                                   "Lausanne, le 05.03.2026")
    assert card["date_trouvee"] is True                      # en UTC, ce serait demain


class _Clock:
    """`datetime` dont `now()` rend un instant fixé."""

    def __init__(self, instant):
        self.instant = instant

    def now(self, tz=None):
        return self.instant.astimezone(tz) if tz else self.instant


def test_long_pieces_send_only_their_head_and_tail():
    text = "EN-TÊTE 05.03.2026 " + "x" * 50_000 + " SIGNATURE"
    excerpt, partial = pieces.piece_excerpt(text, head=1000, tail=500)
    assert partial and excerpt.startswith("EN-TÊTE") and excerpt.endswith("SIGNATURE")
    assert len(excerpt) < 1600
    assert pieces.piece_excerpt("court", head=1000, tail=500) == ("court", False)


# --- Fiche d'une pièce : appel au modèle ------------------------------------

def _read(monkeypatch, handler, text="Lausanne, le 05.03.2026\n\nTexte."):
    fakes.install(monkeypatch, handler)

    async def _go():
        async with httpx.AsyncClient() as client:
            return await pieces.read_piece(client, "http://vllm.test/v1", "model", "a.pdf", text,
                                           asyncio.Semaphore(2))
    return asyncio.run(_go())


def test_card_call_is_schema_constrained_at_temperature_zero(monkeypatch):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return fakes.card("05.03.2026")
    card, error = _read(monkeypatch, handler)
    assert error is None and card["date_trouvee"] is True
    body = seen[0]
    assert body["temperature"] == 0.0
    assert body["response_format"]["json_schema"]["name"] == "fiche_piece"
    assert set(body["response_format"]["json_schema"]["schema"]["properties"]["type"]["enum"]) \
        == set(prompts.PIECE_TYPES)


def test_a_model_failure_leaves_the_piece_without_a_date_found_in_the_text(monkeypatch):
    card, error = _read(monkeypatch, lambda request: httpx.Response(500, text="panne"))
    assert error == "HTTPStatusError"
    # Rien du modèle ; la date la plus récente du texte est lue sans lui.
    assert card == {**pieces.empty_card(), "date_max_texte": "05.03.2026"}


def test_context_overflow_is_retried_once_on_a_shorter_excerpt(monkeypatch):
    sizes = []

    def handler(request):
        sizes.append(len(json.loads(request.content)["messages"][1]["content"]))
        if len(sizes) == 1:
            return httpx.Response(400, text="maximum context length is 32768")
        return fakes.card("05.03.2026")
    card, error = _read(monkeypatch, handler, text="Lausanne, le 05.03.2026\n\n" + "mot " * 20_000)
    assert error is None and card["date_trouvee"] is True
    assert sizes[1] < sizes[0]


# --- Consignes par famille ----------------------------------------------------

# Empreintes des prompts classiques avant le tri par date (12.12.2026). Le
# parcours /process-form et l'invalidité doivent rester identiques au caractère près.
_CLASSIC = {
    "synthesis_system": "72dd89c53b7ebe448a2d7f8b2fcdf0e4195b98c258c58039a7041409accd9e41",
    "synthesis_user": "035ba5634cf1cb22b12996c249765f3edd2d062663bb58dcf0d0aa903af701dc",
    "merge_system": "67bb6cfe8c3459bcbae13f71f2acea5c9da34748050809fdca813c5db94d8427",
    "merge_user": "2a746066594a3d4086d5b1addcbf7f8aff4836b55b07b88e5b2c044b5b8a8905",
    "extraction_system": "720e4874dba33eb471fae3df76c2d4252411a618a81a261599456abe8feccff6",
    "extraction_messages": "67fbe69e7e3dc9ad4d96ead5ff75f81f47c659c193126138a1792a3bb246bd66",
}
_FIELDS = [{"id": "1.1", "question": "Nom ?"},
           {"id": "1.2", "question": "Canton ?", "type": "choice", "options": ["NE", "VD"]}]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _fingerprints(scope):
    messages = prompts.build_batch_extraction_messages(_FIELDS, "{}", "DOCS", full_documents=True, scope=scope)
    return {
        "synthesis_system": _sha(prompts.synthesis_system_prompt(scope)),
        "synthesis_user": _sha(prompts.build_synthesis_prompt("DOCS", scope)),
        "merge_system": _sha(prompts.merge_system_prompt(scope)),
        "merge_user": _sha(prompts.build_merge_summaries_prompt("[]", scope)),
        "extraction_system": _sha(prompts.extraction_system_prompt(scope)),
        "extraction_messages": _sha(json.dumps(messages, ensure_ascii=False)),
    }


def test_classic_prompts_are_unchanged():
    assert _fingerprints(None) == _CLASSIC
    assert prompts.SYSTEM_PROMPT_SYNTHESIS == prompts.synthesis_system_prompt(None)
    # Invalidité : tout le dossier, consignes classiques.
    assert prompts.event_scope("invalidite", DEBUT) is None


@pytest.mark.parametrize("famille", ["maladie", "accident", "perte_de_gain"])
def test_dated_families_limit_synthesis_and_extraction_to_the_event(famille):
    scope = prompts.event_scope(famille, DEBUT)
    got = _fingerprints(scope)
    assert all(got[k] != _CLASSIC[k] for k in _CLASSIC)
    system = prompts.synthesis_system_prompt(scope)
    assert "tous les antécédents" not in prompts.build_synthesis_prompt("DOCS", scope)
    assert "NE LAISSE AUCUN diagnostic de côté" not in system
    assert f"qui débute le {DEBUT}" in system and "médecin expert" in system
    rule = prompts.extraction_system_prompt(scope)
    assert rule.startswith(prompts.SYSTEM_PROMPT_BATCH_EXTRACT)
    assert "que si la question le demande explicitement" in rule


def test_call_json_falls_back_when_the_schema_is_refused(monkeypatch):
    formats = []

    def handler(request):
        body = json.loads(request.content)
        formats.append(body["response_format"]["type"])
        if body["response_format"]["type"] == "json_schema":
            return httpx.Response(400, text="response_format json_schema not supported")
        return fakes.completion({"ok": True})
    monkeypatch.setattr(extraction, "_schema_supported", True)
    fakes.install(monkeypatch, handler)

    async def _go():
        async with httpx.AsyncClient() as client:
            return await extraction.call_json(client, "http://vllm.test/v1", "m", [], {}, "x",
                                              asyncio.Semaphore(1), 10)
    assert asyncio.run(_go()) == {"ok": True}
    assert formats == ["json_schema", "json_object"]
