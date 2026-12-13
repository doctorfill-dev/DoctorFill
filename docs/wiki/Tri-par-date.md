# Tri par date

## But

Un formulaire d'assurance porte sur un événement : une maladie, un accident,
une perte de gain, une invalidité. Le parcours classique (`/process-form`) lit
tout le dossier et « met trop de choses » : un rapport ancien sur une autre
affection peut nuire au patient.

Le tri par date fait choisir les pièces **avant** le remplissage :

1. le médecin dépose le dossier, choisit le formulaire, la famille d'assurance
   et la date de début ;
2. l'outil lit chaque pièce et en dresse une fiche (date, type, auteur, résumé
   d'une ligne) ;
3. il coche les pièces selon la règle de la famille ;
4. le médecin ajuste ;
5. le formulaire est rempli **avec les seules pièces retenues** ;
6. relecture et téléchargement comme d'habitude, plus une fiche de sélection.

Le médecin relit et décide toujours. Rien n'est écarté en silence : chaque
pièce porte la raison de son classement.

## Règle par famille

| Famille | Pièce datée à partir du début | Pièce antérieure | Pièce sans date trouvée |
|---|---|---|---|
| `maladie` | retenue | écartée (*) | à décider |
| `accident` | retenue | écartée (*) | à décider |
| `perte_de_gain` | retenue | à décider (non cochée) | à décider |
| `invalidite` | retenue | retenue | retenue |

(*) Filet contre l'oubli : une pièce n'est écartée d'office que si **toutes**
les dates lisibles de son texte, hors dates de naissance, sont antérieures à
la date de début. Si le texte contient au moins une date à partir du début
(rendez-vous prévu compris), la pièce va dans « à décider », raison
`plusieurs_dates` : « plusieurs dates dans la pièce, dont une à partir de la
date de début : à vous de voir ». Cette date (`date_max_texte`) est lue sans
modèle, sur le texte complet de la pièce.

- Le jour même de la date de début compte comme « à partir de ».
- Une pièce illisible reste dans la liste, écartée, et ne peut pas être cochée.
- « À décider » et « écartée » ne sont pas cochées ; le médecin peut tout changer.

Code : `services/orchestrator/core/selection.py` (module pur, sans réseau).

## Fiche d'une pièce

`services/orchestrator/core/pieces.py`. Un appel au modèle déjà configuré par
pièce, température 0, réponse contrainte par schéma JSON :

| Champ | Contenu |
|---|---|
| `date_document` | date de rédaction, JJ.MM.AAAA, ou null |
| `type` | consultation, imagerie, rapport_hospitalier, urgences, operation, hospitalisation, certificat, laboratoire, lettre, autre |
| `auteur` | personne ou établissement, ou null |
| `resume` | une ligne, 25 mots au plus |
| `source_date` | court extrait qui porte la date, montré au médecin sous la date, entre guillemets |

Une pièce longue n'est envoyée que par son début et sa fin
(`PIECE_HEAD_CHARS`, `PIECE_TAIL_CHARS`).

**Contrôle sans modèle : « date trouvée ».** `date_trouvee` est vrai seulement si :

- l'extrait `source_date` est recopié tel quel du texte lu par le modèle (aux
  espaces près) et contient la date : 15.03.2026, 15/3/26, 2026-03-15,
  « 15 mars 2026 », « 1er mars », espaces laissés par l'OCR, heure qui suit
  (« 15.03.2026 14:30 », « 15.03.26 10h ») ;
- ce n'est pas une date de naissance : les mots juste avant la date ne disent
  pas « né le », « née le », « né(e) le », « (date de) naissance », « naiss. »,
  « DDN », « DN », « geb. », « geboren », « Geburtsdatum », « data di
  nascita », « nato/nata il », « date of birth », « DOB », « born » (mots
  entiers, sans tenir compte des majuscules) ;
- elle n'est pas dans le futur (jour à Zurich, pas celui du serveur).

Sinon la pièce va au médecin (« date non trouvée »). Si le modèle ne répond
pas pour une pièce, la pièce reste, sans date trouvée.

**Ce que « date trouvée » ne garantit pas.** Seulement que le modèle a recopié
une date présente dans le texte et que ce n'est pas une naissance. Ce peut
être la date d'un antécédent (« hospitalisé le 03.02.2019 ») ou d'un
rendez-vous (« contrôle prévu le 15.01.2026 ») plutôt que celle de la
rédaction. D'où l'extrait affiché sous la date, et le filet `plusieurs_dates`
ci-dessus. L'interface et la fiche de sélection ne parlent jamais de date
« fiable » : « date trouvée dans le texte » ou « date non trouvée ».

Deux fichiers de même nom (« a/rapport.pdf » et « b/rapport.pdf » d'un ZIP)
donnent deux pièces : le second reçoit un suffixe (« rapport_2.pdf »).

## Consignes au modèle

Pour `maladie`, `accident` et `perte_de_gain`, la synthèse se limite à
l'événement qui débute à la date donnée, et l'extraction reçoit une règle de
plus : un antécédent antérieur n'est utilisé que si la question le demande.
Pour `invalidite` et `/process-form`, les prompts sont inchangés (vérifié par
empreinte dans `tests/test_selection.py`).

## Routes

Toutes protégées par la clé d'API, comme les autres. Jeton du cas dans
l'en-tête `X-Job-Token`.

| Route | Rôle |
|---|---|
| `POST /cases` | fichiers + `form_id` + `famille` + `date_debut` (JJ.MM.AAAA ; facultative pour l'invalidité ; refusée si elle est dans le futur ou avant le 01.01.1900). Rend `job_id` et `token`. Lecture et fiches dans la même file que les autres jobs. 429 au-delà de `MAX_WAITING_CASES` cas en attente |
| `GET /status/{job_id}` | comme d'habitude ; `awaiting_selection` quand les pièces attendent le choix |
| `GET /cases/{job_id}/pieces` | pièces, fiches, groupe, raison, case cochée ou non |
| `POST /cases/{job_id}/selection` | `{"retenues": ["p01", …]}` : lance le remplissage avec ces pièces |
| `POST /cases/{job_id}/abandon` | « Recommencer » pendant le choix : le cas, ses textes et ses fiches sont effacés tout de suite |
| `GET /cases/{job_id}/selection` | fiche de sélection : famille, date de début, et par pièce nom, date, type, retenue, raison, choix (règle ou médecin). Jamais le texte |

Tant que les pièces attendent le choix, `/fields`, `/download`, `/chat`,
`/synthesis` et `/rerun` refusent. Ensuite ils fonctionnent comme pour un job
classique, sur les seules pièces retenues.

**Fiche de sélection.** L'interface la télécharge en fichier `.txt` **sur le
poste du médecin**. Elle contient les **noms des fichiers** des pièces (qui
peuvent porter le nom du patient), leur date, leur type, la raison et qui a
choisi. Elle sort donc du serveur : à ranger comme le reste du dossier.

## Activation

`CASES_ENABLED=true` dans `services/.env`. Défaut : `false`, les routes
répondent 404.

`MAX_WAITING_CASES` (défaut 5) : nombre de cas en lecture ou en attente du
choix à la fois. Chacun garde le texte de ses pièces en mémoire jusqu'au choix,
à l'abandon ou à l'expiration (`JOB_RETENTION_SECONDS`). Au-delà, `POST /cases`
répond 429 « Trop de dossiers en attente de choix des pièces… ». Ces cas ne
comptent pas dans `MAX_CONCURRENT_JOBS` une fois lus.

`/health` (avec la clé) annonce `"cases": true|false` ; l'interface ne propose
« Selon la date » que si c'est `true`.

Côté interface, la route dépend du mode choisi, jamais de l'état du serveur :
si « Selon la date » est choisi et que le parcours n'est pas disponible (ou
que l'état du serveur est inconnu), rien n'est envoyé. Un échec isolé du
contrôle `/health` garde le dernier état connu. Pendant le choix des pièces,
le dépôt, les options et l'envoi sont verrouillés ; « Recommencer » abandonne
le cas.

## Garanties testées

`services/orchestrator/tests/test_cases.py` et `test_selection.py` :

- **Rien d'une pièce non retenue n'atteint le modèle après la sélection.** Le
  texte des autres pièces est effacé de la mémoire au moment du choix. Un
  marqueur unique, placé dans le texte **et la fiche** (résumé, auteur, extrait
  daté) d'une pièce écartée par la règle et d'une pièce pré-retenue que le
  médecin décoche, n'apparaît dans aucune requête au faux vLLM ni au faux TEI :
  index, synthèse, extraction, chat, synthèse régénérée, re-run.
- **Aucune nouvelle destination réseau** : le parcours n'appelle que marker,
  TEI et vLLM configurés ; toute autre connexion fait échouer le test.
  Au choix, la fiche des pièces non retenues est vidée (résumé, auteur,
  extrait) : un parcours de tout le job en mémoire ne retrouve plus le
  marqueur.
- **Rien de durable** : les PDF reçus sont effacés dès la lecture ; fiches et
  texte vivent dans le job, en mémoire, et sont purgés avec lui (un cas en
  attente expire comme un job terminé). Le nombre de cas en attente est borné.
- **Journaux propres** : ni nom de fichier, ni texte, ni nom de patient, ni
  date de début, ni date de pièce.
- Règle de chaque famille, date égale, date absente, pièce antérieure, filet
  `plusieurs_dates` ; contrôle de date (formats, espaces d'OCR, date absente
  du texte, chaque variante de date de naissance et des mots qui n'en sont
  pas) ; cas en attente sans synthèse, chat ni re-run ; limite de cas en
  attente ; bornes de la date de début ; drapeau coupé (404) ; clé d'API
  exigée.

## Évaluation

Dossier `LCA_IncapaciteTravail__anterieur` (`eval/dossiers/scenarios_cas.py`) :
perte de gain, avec une pièce sur la même maladie avant la date, une sur une
autre maladie avant la date, une pièce sans date, et un avis récent qui cite
l'antécédent. Le scénario déclare la date de chaque pièce et des fragments
propres aux pièces anciennes.

`eval/regression.py` passe ce dossier par `/process-form` comme les autres,
et aussi par `/cases` si le backend l'annonce. Deux mesures de plus :

- **information antérieure retrouvée dans le formulaire** : champs qui
  reprennent un fragment des pièces anciennes (toute hausse est une régression) ;
- **dates des pièces justes** : fiche contre la date déclarée.
