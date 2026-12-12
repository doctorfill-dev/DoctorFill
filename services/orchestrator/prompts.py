"""
prompts.py — Centralisation de tous les prompts LLM de DoctorFill.

Trois familles de prompts :
1. Synthèse médicale globale (nouveau pipeline)
2. Résumé par document (pipeline hiérarchique, si trop de documents)
3. Extraction de champs (remplissage du formulaire — mode batch)
"""

from typing import Dict, List

# ---------------------------------------------------------------------------
# 0. PÉRIMÈTRE D'UN FORMULAIRE : l'événement qui débute à une date
# ---------------------------------------------------------------------------
#
# Parcours « tri par date » (docs/wiki/Tri-par-date.md). Pour la maladie,
# l'accident et la perte de gain, le formulaire porte sur un événement qui
# débute à une date : la synthèse et l'extraction s'y limitent. L'invalidité,
# et le parcours classique (/process-form), gardent les consignes d'origine.

_EVENEMENTS = {
    "maladie": "la maladie",
    "accident": "l'accident",
    "perte_de_gain": "l'incapacité de travail (perte de gain)",
}


def event_scope(famille: str, date_debut: str | None) -> Dict | None:
    """Périmètre des consignes ; None (consignes classiques) pour l'invalidité."""
    if famille not in _EVENEMENTS or not date_debut:
        return None
    return {"famille": famille, "date_debut": date_debut}


def _evenement(scope: Dict) -> str:
    return f"{_EVENEMENTS[scope['famille']]} qui débute le {scope['date_debut']}"


# ---------------------------------------------------------------------------
# 1. SYNTHÈSE MÉDICALE GLOBALE
# ---------------------------------------------------------------------------

SYSTEM_PROMPT_SYNTHESIS = """\
Tu es un médecin expert spécialisé dans l'analyse de dossiers médicaux complexes.
On te fournit le contenu intégral de plusieurs documents médicaux (rapports, expertises, bilans).

TON RÔLE :
Extraire de manière EXHAUSTIVE et STRUCTURÉE toutes les informations médicales pertinentes
présentes dans l'ensemble des documents fournis.

RÈGLES ABSOLUES :
1. NE LAISSE AUCUN diagnostic de côté, même les antécédents ou diagnostics secondaires.
2. Pour chaque diagnostic, note TOUJOURS la date si elle est mentionnée et le document source.
3. Extrais TOUTES les périodes d'incapacité de travail avec leurs taux exacts.
4. Si deux documents donnent des informations contradictoires sur la même chose, inclus les deux
   avec leurs sources respectives et date la plus récente en premier.
5. Réponds UNIQUEMENT en JSON valide, sans aucun texte avant ou après le JSON.
6. Si une information est absente, utilise null (pas de chaîne vide, pas "inconnu").
7. Conserve les codes ICD/CIM exacts s'ils sont mentionnés (ex: M54.4, F32.1).
8. Pour les dates, utilise le format DD.MM.YYYY.
"""

_RAPPEL_SYNTHESIS = ("RAPPEL : inclus ABSOLUMENT tous les diagnostics, même les antécédents "
                     "et les diagnostics secondaires.")

_SYSTEM_PROMPT_SYNTHESIS_EVENT = """\
Tu es un médecin expert spécialisé dans l'analyse de dossiers médicaux complexes.
On te fournit les pièces d'un dossier médical que le médecin a retenues pour un formulaire d'assurance.
Le formulaire porte sur un seul événement : {evenement}.

TON RÔLE :
Extraire de manière STRUCTURÉE les informations médicales qui concernent cet événement.

RÈGLES ABSOLUES :
1. Limite-toi à cet événement : ses diagnostics, ses incapacités de travail, ses traitements, son \
évolution. Un antécédent antérieur au {date_debut} n'y figure que s'il est en lien direct avec \
l'événement ; marque-le alors "antecedent".
2. Pour chaque diagnostic, note TOUJOURS la date si elle est mentionnée et le document source.
3. Extrais TOUTES les périodes d'incapacité de travail liées à l'événement avec leurs taux exacts.
4. Si deux documents donnent des informations contradictoires sur la même chose, inclus les deux
   avec leurs sources respectives et date la plus récente en premier.
5. Réponds UNIQUEMENT en JSON valide, sans aucun texte avant ou après le JSON.
6. Si une information est absente, utilise null (pas de chaîne vide, pas "inconnu").
7. Conserve les codes ICD/CIM exacts s'ils sont mentionnés (ex: M54.4, F32.1).
8. Pour les dates, utilise le format DD.MM.YYYY.
"""


def synthesis_system_prompt(scope: Dict | None = None) -> str:
    """Prompt système de la synthèse : classique sans `scope`, limité à l'événement avec."""
    if scope is None:
        return SYSTEM_PROMPT_SYNTHESIS
    return _SYSTEM_PROMPT_SYNTHESIS_EVENT.format(evenement=_evenement(scope),
                                                 date_debut=scope["date_debut"])


def _rappel_event(scope: Dict) -> str:
    return (f"RAPPEL : limite-toi à {_evenement(scope)}. Un antécédent antérieur à cette date "
            "n'y figure que s'il est en lien direct avec cet événement.")


def build_synthesis_prompt(docs_text: str, scope: Dict | None = None) -> str:
    """
    Consigne de synthèse. `scope` (voir `event_scope`) limite la synthèse à
    l'événement qui débute à la date donnée ; sans lui, la consigne classique.
    """
    rappel = _RAPPEL_SYNTHESIS if scope is None else _rappel_event(scope)
    return f"""\
DOCUMENTS MÉDICAUX À ANALYSER :
{docs_text}

---

Produis une synthèse médicale complète en JSON avec la structure suivante :

{{
  "patient": {{
    "nom": "...",
    "prenom": "...",
    "date_naissance": "DD.MM.YYYY",
    "numero_avs": "...",
    "adresse": "...",
    "canton": "..."
  }},
  "diagnostics": [
    {{
      "code_icd": "...",
      "description": "...",
      "date_diagnostic": "DD.MM.YYYY",
      "document_source": "...",
      "medecin": "...",
      "statut": "principal | secondaire | antecedent"
    }}
  ],
  "incapacites_travail": [
    {{
      "taux": 50,
      "date_debut": "DD.MM.YYYY",
      "date_fin": "DD.MM.YYYY",
      "motif": "...",
      "document_source": "..."
    }}
  ],
  "traitements": [
    {{
      "type": "medicament | physiotherapie | chirurgie | autre",
      "description": "...",
      "date_debut": "DD.MM.YYYY",
      "date_fin": "DD.MM.YYYY"
    }}
  ],
  "medecins": [
    {{
      "nom": "...",
      "prenom": "...",
      "specialite": "...",
      "etablissement": "...",
      "role": "traitant | consultant | expert"
    }}
  ],
  "dates_cles": {{
    "premier_arret_travail": "DD.MM.YYYY",
    "debut_maladie": "DD.MM.YYYY",
    "derniere_consultation": "DD.MM.YYYY",
    "accident": "DD.MM.YYYY"
  }},
  "pronostic": "...",
  "canton_traitement": "..."
}}

{rappel}\
"""


# ---------------------------------------------------------------------------
# 2. SYNTHÈSE HIÉRARCHIQUE (par document, puis fusion)
# ---------------------------------------------------------------------------

SYSTEM_PROMPT_PER_DOC_SUMMARY = """\
Tu es un médecin expert. On te fournit un document médical.
Extrais toutes les informations médicales importantes de ce document.
Réponds UNIQUEMENT en JSON valide, sans texte avant ou après.
"""


def build_per_doc_summary_prompt(doc_text: str, doc_name: str) -> str:
    return f"""\
DOCUMENT : {doc_name}

CONTENU :
{doc_text}

---

Extrais les informations médicales de ce document en JSON :

{{
  "document": "{doc_name}",
  "patient": {{
    "nom": null,
    "prenom": null,
    "date_naissance": null,
    "numero_avs": null
  }},
  "diagnostics": [
    {{
      "code_icd": null,
      "description": "...",
      "date_diagnostic": null,
      "statut": "principal | secondaire | antecedent"
    }}
  ],
  "incapacites_travail": [
    {{
      "taux": null,
      "date_debut": null,
      "date_fin": null,
      "motif": null
    }}
  ],
  "traitements": ["..."],
  "medecins": [
    {{
      "nom": "...",
      "specialite": "...",
      "role": "traitant | consultant | expert"
    }}
  ],
  "dates_importantes": ["DD.MM.YYYY : description"],
  "pronostic": null
}}\
"""


SYSTEM_PROMPT_MERGE_SUMMARIES = """\
Tu es un médecin expert. On te fournit les résumés JSON de plusieurs documents médicaux d'un même patient.
Fusionne ces résumés en un seul dossier médical complet et cohérent.
En cas de conflit entre documents, garde TOUTES les versions avec leurs sources.
Réponds UNIQUEMENT en JSON valide, sans texte avant ou après.
"""

_MERGE_ALL = "IMPORTANT : inclus TOUS les diagnostics de TOUS les documents, sans en omettre aucun."


def merge_system_prompt(scope: Dict | None = None) -> str:
    if scope is None:
        return SYSTEM_PROMPT_MERGE_SUMMARIES
    return SYSTEM_PROMPT_MERGE_SUMMARIES + f"Le formulaire porte sur un seul événement : {_evenement(scope)}.\n"


def _merge_event(scope: Dict) -> str:
    return (f"IMPORTANT : garde les diagnostics de {_evenement(scope)}, de tous les documents. "
            "Un antécédent antérieur à cette date n'y figure que s'il est en lien direct avec l'événement.")


def build_merge_summaries_prompt(summaries_json: str, scope: Dict | None = None) -> str:
    consigne = _MERGE_ALL if scope is None else _merge_event(scope)
    return f"""\
RÉSUMÉS DES DOCUMENTS MÉDICAUX :
{summaries_json}

---

Fusionne ces résumés en un dossier médical unifié. Structure identique à celle demandée
dans la synthèse globale (patient, diagnostics[], incapacites_travail[], traitements[],
medecins[], dates_cles{{}}, pronostic, canton_traitement).

{consigne}
Ajoute un champ "document_source" à chaque diagnostic et chaque période d'incapacité.\
"""


# ---------------------------------------------------------------------------
# 3. EXTRACTION BATCH (remplissage du formulaire — plusieurs champs par appel)
# ---------------------------------------------------------------------------

SYSTEM_PROMPT_BATCH_EXTRACT = """\
Tu es un assistant spécialisé dans l'extraction précise de données depuis des dossiers médicaux suisses, \
pour remplir un formulaire administratif d'assurance (AI, LAA, LAMal, LAM, LCA).

On te fournit :
- une SYNTHÈSE MÉDICALE structurée du dossier, produite automatiquement : elle aide à s'orienter \
mais peut contenir des erreurs ;
- les DOCUMENTS du dossier (texte intégral ou extraits les plus pertinents), chacun précédé de sa source ;
- la liste des CHAMPS à remplir, chacun identifié par son ID entre crochets.

RÈGLES STRICTES :
1. Réponds pour TOUS les IDs demandés, en reprenant exactement ces IDs comme clés du JSON.
2. Les DOCUMENTS font foi. En cas de désaccord entre la synthèse et les documents, suis les documents.
3. Si l'information est introuvable, "value" vaut "" (chaîne vide). N'écris jamais « non mentionné », \
« inconnu », « N/A », « ... » ni un exemple de format à la place d'une valeur.
4. NE JAMAIS inventer, déduire ou supposer une valeur absente des sources.
5. Distingue les personnes et les entités : patient, médecin traitant, médecin de famille, employeur, \
assureur, destinataire. Une coordonnée n'appartient qu'à la personne ou l'entité à laquelle le document \
l'attribue. Ne complète JAMAIS une adresse ou une coordonnée partielle avec des éléments d'une autre \
personne ou entité : une adresse de cabinet sans rue reste sans rue.
6. Dates au format JJ.MM.AAAA. Nombres et pourcentages : le nombre seul, sans unité ni symbole.
7. Question fermée (oui/non) : réponds seulement si les sources permettent de trancher, sinon "".
8. Si le champ propose une liste de valeurs, reprends exactement l'une d'elles.
9. Champs répétés (« n°2 sur 4 ») : attribue les éléments dans l'ordre indiqué, un élément différent \
par occurrence. S'il y a moins d'éléments que d'occurrences, laisse "" les occurrences en surnombre \
plutôt que d'y recopier un élément déjà attribué. Cette règle porte sur les occurrences, pas sur les \
valeurs : deux champs peuvent avoir la même valeur (un taux d'activité de 100 et un taux d'incapacité \
de 100, par exemple) ; ne laisse jamais un champ vide pour cette raison.
10. Pour les listes (ex : diagnostics), liste TOUTES les entrées séparées par des sauts de ligne.
11. "source_quote" : citation EXACTE et courte (100 caractères au plus) du passage des DOCUMENTS qui \
justifie la valeur, recopiée mot pour mot. "" si la valeur est vide.
12. Les clés techniques de la synthèse ("document_source", noms de fichiers .pdf) désignent la \
provenance interne d'une information : ne les utilise JAMAIS comme valeur d'un champ.
13. Réponds UNIQUEMENT par l'objet JSON demandé, sans texte avant ou après.
"""


def extraction_system_prompt(scope: Dict | None = None) -> str:
    """
    Prompt système de l'extraction. Avec `scope`, une règle de plus : le
    formulaire porte sur un événement, un antécédent n'y entre que si la
    question le demande. Placée dans le prompt système, elle reste dans le
    préfixe commun à tous les lots du job (cache de vLLM).
    """
    if scope is None:
        return SYSTEM_PROMPT_BATCH_EXTRACT
    return SYSTEM_PROMPT_BATCH_EXTRACT + (
        f"14. Le formulaire porte sur {_evenement(scope)}. N'utilise un antécédent antérieur au "
        f"{scope['date_debut']} que si la question le demande explicitement (antécédents, état "
        "antérieur, affections préexistantes).\n")


def build_batch_extraction_messages(
    fields: List[Dict],
    synthesis_json: str | None,
    documents: str | None,
    full_documents: bool = False,
    scope: Dict | None = None,
) -> List[Dict]:
    """
    Messages d'extraction pour un lot de champs.

    L'ordre compte pour vLLM (--enable-prefix-caching) : prompt système, synthèse
    puis documents forment un préfixe identique pour tous les lots d'un job
    lorsque les documents sont transmis en entier — il n'est calculé qu'une fois.
    Seule la liste des champs, placée en dernier, varie d'un lot à l'autre.
    """
    parts = []
    if synthesis_json:
        parts.append("SYNTHÈSE MÉDICALE (aide à l'orientation — les documents font foi) :\n"
                     + synthesis_json)
    if documents:
        title = ("DOCUMENTS DU DOSSIER (texte intégral)" if full_documents
                 else "EXTRAITS DE DOCUMENTS (les plus pertinents pour ces champs)")
        parts.append(f"{title} :\n{documents}")

    # Les options d'une liste doivent être reprises telles quelles : le remplissage
    # les apparie au libellé exact pour choisir le bouton à cocher.
    def _line(f: Dict) -> str:
        line = f'• [{f["id"]}] {f.get("prompt_question") or f["question"]}'
        options = f.get("options")
        if options and f.get("type") == "choice":
            line += " (réponds exactement par l'une de ces valeurs : " + " | ".join(options) + ")"
        return line

    parts.append("CHAMPS À EXTRAIRE :\n" + "\n".join(_line(f) for f in fields))
    ids = ", ".join(f'"{f["id"]}"' for f in fields)
    parts.append(
        "RÉPONDS UNIQUEMENT par un objet JSON dont les clés sont exactement : " + ids + ".\n"
        'Chaque clé a pour valeur un objet {"value": <chaîne>, "source_quote": <chaîne>}.'
    )
    return [
        {"role": "system", "content": extraction_system_prompt(scope)},
        {"role": "user", "content": "\n\n".join(parts)},
    ]


# ---------------------------------------------------------------------------
# 3 bis. FICHE D'UNE PIÈCE (parcours « tri par date »)
# ---------------------------------------------------------------------------

PIECE_TYPES = ("consultation", "imagerie", "rapport_hospitalier", "urgences", "operation",
               "hospitalisation", "certificat", "laboratoire", "lettre", "autre")

SYSTEM_PROMPT_PIECE_CARD = """\
Tu lis une pièce d'un dossier médical et tu en dresses la fiche, pour qu'un médecin puisse trier \
les pièces du dossier par date.

Champs de la fiche :
- "date_document" : date à laquelle la pièce a été rédigée, signée ou établie (en-tête, « Lieu, le … », \
signature, date de l'examen d'un compte rendu), au format JJ.MM.AAAA. Ce n'est PAS la date de naissance \
du patient, ni une date seulement citée dans le texte (antécédent, accident, consultation précédente, \
rendez-vous à venir). "" si la pièce ne porte aucune date de rédaction.
- "type" : l'une des valeurs proposées ; "autre" si aucune ne convient.
- "auteur" : la personne ou l'établissement qui a rédigé la pièce, tel qu'écrit. "" s'il n'apparaît pas.
- "resume" : une seule ligne de 25 mots au plus : de quoi parle la pièce.
- "source_date" : le court extrait du texte (80 caractères au plus) qui contient la date retenue, \
recopié mot pour mot. "" si la date est vide.

N'invente rien. Une pièce longue n'est donnée que par son début et sa fin : la date est le plus souvent \
en en-tête ou près de la signature.
Réponds UNIQUEMENT par l'objet JSON demandé, sans texte avant ou après.
"""


def piece_card_schema() -> Dict:
    text = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "date_document": text,
            "type": {"type": "string", "enum": list(PIECE_TYPES)},
            "auteur": text,
            "resume": text,
            "source_date": text,
        },
        "required": ["date_document", "type", "auteur", "resume", "source_date"],
        "additionalProperties": False,
    }


def build_piece_card_messages(filename: str, excerpt: str, partial: bool) -> List[Dict]:
    title = "TEXTE DE LA PIÈCE (début et fin seulement)" if partial else "TEXTE DE LA PIÈCE"
    return [
        {"role": "system", "content": SYSTEM_PROMPT_PIECE_CARD},
        {"role": "user", "content": f"PIÈCE : {filename}\n\n{title} :\n<<<\n{excerpt}\n>>>"},
    ]


# ---------------------------------------------------------------------------
# 4. CHAT MÉDICAL INTERACTIF
# ---------------------------------------------------------------------------

SYSTEM_PROMPT_CHAT = """\
Tu es un assistant médical expert qui analyse le dossier médical d'un patient spécifique.
Tu as accès à : (1) une synthèse structurée du dossier, (2) les valeurs pré-remplies dans le formulaire administratif, (3) des extraits pertinents des documents originaux.

RÈGLES STRICTES :
1. Réponds en français, de manière précise et concise.
2. Base-toi UNIQUEMENT sur les informations présentes dans les données fournies.
3. Si l'information demandée est absente, dis-le clairement : "Cette information ne figure pas dans les documents."
4. Ne pose pas de diagnostic, ne prescris rien — tu analyses et résumes des données existantes.
5. Cite les sources quand c'est utile (ex: "selon le rapport du Dr X du...").
6. **Formate toujours tes réponses en Markdown** : utilise les listes (`-`), le gras (`**`), les titres (`###`) et les blocs de code si pertinent.
7. Pour les listes (diagnostics, traitements, périodes), utilise des puces Markdown avec une entrée par ligne.
"""


def build_chat_messages(
    synthesis_json: str | None,
    chunks_context: str | None,
    fields_context: str | None,
    history: List[Dict],
    question: str,
) -> List[Dict]:
    """Construit la liste de messages pour le chat médical (format OpenAI)."""
    messages: List[Dict] = [{"role": "system", "content": SYSTEM_PROMPT_CHAT}]

    # Injecter le contexte comme premier échange (grounding)
    context_parts = []
    if synthesis_json:
        context_parts.append(f"SYNTHÈSE MÉDICALE STRUCTURÉE :\n{synthesis_json}")
    if fields_context:
        context_parts.append(f"VALEURS PRÉ-REMPLIES DANS LE FORMULAIRE :\n{fields_context}")
    if chunks_context:
        context_parts.append(f"EXTRAITS PERTINENTS DES DOCUMENTS ORIGINAUX :\n{chunks_context}")

    if context_parts:
        messages.append({
            "role": "user",
            "content": "Voici le dossier médical du patient :\n\n" + "\n\n---\n\n".join(context_parts),
        })
        messages.append({
            "role": "assistant",
            "content": "J'ai pris connaissance du dossier médical et des valeurs pré-remplies dans le formulaire. Je suis prêt à répondre à vos questions.",
        })

    # Historique de conversation
    for msg in history:
        if msg.get("role") in ("user", "assistant") and msg.get("content"):
            messages.append({"role": msg["role"], "content": msg["content"]})

    # Question courante
    messages.append({"role": "user", "content": question})
    return messages


# ---------------------------------------------------------------
# --- SYNTHESIS REFINEMENT ---

SYSTEM_PROMPT_SYNTHESIS_REFINE = """\
Tu es un expert en données médicales structurées. Tu vas modifier une synthèse médicale JSON selon les instructions de l'utilisateur.

RÈGLES STRICTES :
1. Conserve EXACTEMENT la même structure et les mêmes clés JSON.
2. Applique UNIQUEMENT les modifications demandées — ne change rien d'autre.
3. Retourne UNIQUEMENT le JSON mis à jour, sans explication, sans commentaire, sans balises Markdown.
4. Le JSON doit être syntaxiquement valide et complet.
5. Si l'instruction est ambiguë, interprète-la de la façon la plus conservative possible.
"""


def build_synthesis_refine_messages(synthesis_json: str, instruction: str) -> List[Dict]:
    """Construit les messages pour affiner la synthèse médicale via LLM."""
    return [
        {"role": "system", "content": SYSTEM_PROMPT_SYNTHESIS_REFINE},
        {"role": "user", "content": (
            f"Synthèse médicale actuelle :\n```json\n{synthesis_json}\n```\n\n"
            f"Instruction de modification : {instruction}\n\n"
            "Retourne uniquement le JSON modifié."
        )},
    ]
