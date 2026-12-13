# Formulaires non connus d'avance : plan

> Plan du 12.12.2026, à valider. Aucun code écrit. Suivi : #60 (brique de #57).

## En bref

- **C'est faisable.** L'idée : séparer **« ajouter le formulaire »** (une fois par formulaire) et **« remplir »** (à chaque dossier).
- **Remplir ne change pas** : même modèle, même chaîne qu'aujourd'hui. Une seule chose est nouvelle : la fiche du formulaire (champs et questions) est faite par la machine, au lieu d'être relue à la main. C'est donc elle qu'il faut mesurer.
- **Scan : on ne redessine pas le formulaire.** On garde l'image de la page en fond et on pose de vrais champs par-dessus. La mise en page est identique par construction.
- **Mesure :** on fait passer les 21 formulaires éprouvés pour des « inconnus » (aplatis, puis scannés) et on compare au score d'aujourd'hui (398 champs justes sur 398, 0 valeur inventée).
- **Pas de gros modèle en plus** prévu sur le Spark : un petit détecteur, marker et le modèle actuel. À confirmer par l'essai.

## Ce qui existe aujourd'hui

- 99 formulaires medForms, fixes. Chacun a une fiche (`template/*.json`) : pour chaque champ, une question, un type, des options et l'adresse du champ dans le PDF.
- Ces PDF ont déjà leurs champs. Les fiches en sont dérivées hors ligne (`tools/gen_template.py`), puis relues.
- Le remplissage sait déjà écrire dans un PDF à champs simples (AcroForm), sans XFA.
- Jeu d'essai : 25 dossiers inventés, 398 champs attendus, 166 champs qui doivent rester vides (`eval/regression.py`).

## Approche

Trois cas, du plus simple au plus dur :

| Cas | Ce qu'on reçoit | Ce qu'il faut ajouter |
|---|---|---|
| A | PDF remplissable (champs présents) | Trouver le libellé imprimé de chaque champ ; écrire les questions |
| B | PDF sans champs, texte net | Détecter les champs (lignes, cases, cadres) et les créer |
| C | Scan (image) | Redresser et nettoyer ; lire le texte avec sa position ; puis comme B, avec l'image en fond |

La chaîne « ajouter un formulaire » :

1. **Nettoyer** la page (scan : redressement, contraste).
2. **Lire le texte avec sa position** : couche texte du PDF, sinon OCR.
3. **Détecter les champs** : zones de texte, cases à cocher, signature. Deux sources croisées : les traits de la page, et un petit modèle de détection (FFDNet du projet CommonForms, à évaluer).
4. **Construire le PDF** : la page d'origine (ou l'image du scan) et des champs AcroForm posés dessus.
5. **Écrire la fiche** : pour chaque champ, le libellé (texte voisin), le type, les options (cases d'un même groupe) et la question. Fait par le modèle actuel, à partir du texte et des positions.
6. **Écran de contrôle** : la page avec les champs dessinés. On corrige un libellé, on retire un faux champ, on en ajoute un. Puis on enregistre.
7. Le formulaire entre dans la liste avec un badge **« importé »** (comme « nouveau » aujourd'hui). Le remplissage passe par la chaîne existante.

## Mesurer « le modèle ne perd pas en qualité »

Principe : **mêmes dossiers, même modèle, seul le formulaire change.** Tout écart vient donc de l'import.

**Jeu d'essai (aucune donnée de patient) :**

- Les 21 formulaires éprouvés, en 3 versions : d'origine (référence), **aplati** (champs retirés : cas B), **scanné simulé** (image, léger biais, bruit ; plus une version « fax » : cas C).
- 5 à 10 formulaires vierges d'assureurs **hors medForms**, pris sur leurs sites publics et annotés à la main. Sans eux, on risque de se régler sur le seul style medForms.

**Quatre scores :**

| # | Score | Vérité |
|---|---|---|
| 1 | **Champs trouvés** : part des vrais champs retrouvés au bon endroit ; nombre de faux champs | Les champs des PDF d'origine (99 formulaires) : gratuit |
| 2 | **Fiche** : type juste, options justes, libellé juste | Les fiches relues |
| 3 | **Remplissage de bout en bout** : champs justes, valeurs inventées, non-réponses (comme `regression.py`). Chaque champ importé est rapproché du champ de référence par sa position | Les 398 champs des 25 dossiers |
| 4 | **Mise en page** : chaque valeur tient dans sa case ; le fond est identique à l'original | Contrôle automatique, plus quelques pages à l'œil |

**Seuils proposés** (à ajuster après la première mesure) :

- Cas A et B, sans correction humaine : au moins 95 % des champs justes de la référence.
- Cas C (scan), sans correction : au moins 90 %.
- Après correction à l'écran : la règle actuelle (pas plus de 2 points de baisse, pas plus d'une valeur inventée de plus par formulaire).

**Limite :** les dossiers d'essai sont inventés et propres. La comparaison avant/après reste valable. Elle ne dit rien de la qualité sur de vrais dossiers ([platform#39](https://gitlab.com/doctorfill/platform/-/work_items/39)).

## Risques

- **Libellés ambigus** (case « oui / non » loin de sa question, tableaux). C'est là que la qualité se perd. D'où l'écran de contrôle et le badge.
- **Formulaire déjà en partie rempli par l'assureur** (nom du patient, numéro de sinistre) : c'est alors une donnée de patient. Par défaut, un formulaire importé est traité comme un dossier (effacé après le travail). Il n'entre dans la liste commune que confirmé vierge.
- **Scans mauvais** (fax, photo de biais, manuscrit) : en dessous d'un plancher de lisibilité, refus avec un message clair.
- **Licence du détecteur** : FFDNet repose sur YOLO11, dont la licence peut être contraignante. À vérifier avant de l'adopter. Repli : détection par les traits seulement, ou un autre détecteur.
- **Mémoire du Spark** : rien de gros en plus prévu. Si les libellés sur scan restent trop faibles, le repli est un modèle qui « voit » la page, donc un changement de modèle : décision à prendre avec l'infra.
- **Charge en production** : un import utilise marker et le modèle. Il passe par la même file qu'un dossier.

## Étapes

1. **Essai de détection sur le Mac**, sans le Spark : scores 1 et 4 sur les 99 formulaires, aplatis puis scannés. Répond à « peut-on reconstruire depuis un scan ? ».
2. **Fiche automatique**, scores 2 et 3. Il faut le modèle : fenêtre sur le Spark, convenue avec l'infra.
3. **Code dans DoctorFill** : import, écran de contrôle, badge. MR relue, essai, déploiement dans une fenêtre.
4. **Formulaires d'assureurs réels (vierges)**, puis réglages.

## Questions ouvertes

1. **Qui ajoute un formulaire ?** Le médecin dans l'app, au moment du besoin ? Ou l'exploitante, à l'avance ?
2. Un **contrôle de 1 à 2 minutes à l'écran**, au premier ajout d'un formulaire, c'est acceptable ?
3. **« Éditable »** veut dire « on peut remplir les champs » (proposition) ? Ou faut-il aussi pouvoir changer le texte du formulaire ?
4. Y a-t-il **3 à 5 exemples** de formulaires visés, vierges ? Sinon : des formulaires publics d'assureurs.

Aucune de ces questions ne bloque l'étape 1.

## Sources

- CommonForms et FFDNet : [article](https://arxiv.org/abs/2509.16506v1), [dépôt](https://github.com/jbarrow/commonforms), [paquet](https://pypi.org/project/commonforms/). Licence non confirmée.
- Sortie de marker (positions par bloc, pas par ligne dans les versions récentes) : [dépôt](https://github.com/datalab-to/marker/releases).
