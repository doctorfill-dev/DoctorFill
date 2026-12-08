# Templates de formulaires

## Vue d'ensemble

DoctorFill supporte les 99 formulaires medForms français (liste : `services/orchestrator/tools/catalog_fr.txt`). Chaque template est défini dans un fichier JSON qui mappe les champs du formulaire aux chemins XML/XFA du PDF. Les templates sont dérivés des PDF par `tools/gen_template.py` ; les questions que le vocabulaire medForms ne couvre pas sont rédigées dans le template et conservées à chaque régénération, comme les champs écartés (`computed`), les types corrigés (`text`) et les libellés d'options corrigés.

Boutons radio sans libellé propre (« ◯ non ◯ oui » imprimé à côté) : `gen_template` reprend le texte imprimé juste à droite de chaque bouton ; à défaut, sous des en-têtes de colonne, le nom « no / yes » du bouton. Les autres noms de boutons ne sont pas fiables (medForms copie des groupes entiers d'une question à l'autre) : le groupe reste alors sans options, donc jamais rempli, sauf libellés écrits à la main dans le template (conservés s'ils désignent les mêmes valeurs d'export). Les formulaires éprouvés (`_verified`) ne sont pas relibellés. `test_choice_options_match_the_question` repère une question qui contredit ses options.

Métadonnées d'un template : `_title`, `_category` et `_medforms_code` (medforms.ch, pour la recherche de l'interface), `_reviewed` (toutes les questions écrites : publié par `/forms`), `_verified` (éprouvé sur un dossier d'évaluation ; sinon « nouveau » dans l'interface, et un oui/non sans trace dans le dossier est laissé vide), `_hidden` (raison, non vide, pour laquelle le formulaire n'est pas proposé ; il reste dans le dépôt, la régénération le garde masqué, et `tools.smoke_forms` ne le vérifie plus : le relancer avant de le rendre disponible). Les 21 templates éprouvés sont figés par `tests/verified_templates.json`.

Contrôle d'une image construite, sans GPU : `docker run --rm --network none --entrypoint python doctorfill/orchestrator:<tag> -m tools.smoke_forms`.

> Les sections ci-dessous décrivent les premiers templates écrits à la main ; elles sont conservées pour l'historique.

## Structure d'un template

```json
{
  "id": "1.1",
  "question": "Quel est le nom de famille du patient ?",
  "xml_path": "Seite1.nom_patient"
}
```

| Champ | Description |
|-------|-------------|
| `id` | Identifiant unique du champ dans le formulaire |
| `question` | Question envoyée au LLM pour l'extraction |
| `xml_path` | Chemin dans l'arbre XML/XFA du PDF |

## Templates disponibles

### Form_AVS — Assurance vieillesse et survivants

- **Fichier** : `template/Form_AVS.json`
- **Champs** : ~100
- **Sections** :
  1. Canton de traitement
  2. Données du patient (nom, prénom, adresse, AVS, etc.)
  3. Détails de traitement (7 périodes)
  4. Informations médicales (symptômes, diagnostic, médicaments, pronostic)
  5. Activité professionnelle et restrictions
  6. Horaires de travail et pronostic d'intégration
  7. Informations complémentaires et coordonnées du médecin

### Form_Cardio — Formulaire de cardiologie

- **Fichier** : `template/Form_Cardio.json`
- **Champs** : ~60
- **Sections** :
  - Données patient et assurance
  - Contact médecin
  - Raison du traitement et rendez-vous
  - Examens (ECG, tests d'effort, échocardiographie, pacemaker)
  - Anamnèse et notes médicales
  - Contact spécialiste et médecin traitant

### Form_LAA_ABRG — Accident (loi fédérale)

- **Fichier** : `template/Form_LAA_ABRG.json`
- **Champs** : ~23
- **Sections** :
  - Numéro d'accident et données patient
  - Dates de traitement et incapacité
  - Coordonnées du médecin et certification

## Bonnes pratiques pour les questions

### À faire

- Rédiger des questions complètes et spécifiques
- Inclure le contexte de l'entité ("du patient", "du médecin")
- Être précis sur le type de donnée attendu

```json
{
  "question": "Quel est le numéro de téléphone du patient ?"
}
```

### À éviter

- Questions trop courtes (1-2 mots) → mauvais retrieval
- Questions ambiguës (sans contexte d'entité)

```json
{
  "question": "Téléphone"
}
```

## Problèmes connus

| Template | Problème | Issue |
|----------|----------|-------|
| AVS | ID 3.29 dupliqué | #22 |
| AVS | Champ 1.1 "Ne répond rien" | #24 |
| LAA | ID 4.1 utilisé 3 fois | #22 |
| Cardio | Questions trop courtes | #23 |
| LAA | Questions trop courtes | #23 |
