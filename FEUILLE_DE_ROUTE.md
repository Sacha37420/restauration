# Feuille de route — restauration

Ce fichier est lu par une machine : `validate-app.sh` refuse de déployer s'il manque ou s'il ne
contient aucun lot au format ci-dessous, et `app-test.sh` lit la commande de test. Garder les titres
tels quels.

App livrée avant l'obligation de feuille de route : le Lot 1 résume l'existant. Les lots suivants
viennent de l'analyse du 2026-10-31 ; la vue d'ensemble est dans `to_do_global.md`, à la racine du
dépôt du lab. Légende : [C] constaté, [D] déduit.

## Commande de test
python manage.py test

## Lot 1 — Existant : cuisine, salle, commande publique, analyses   ·   statut : livré
**Objectif :** gestion d'un restaurant :
- fournisseurs, ingrédients, recettes, plats, commandes ;
- plan de tables avec QR codes ;
- commande publique anonyme avec paiement Stripe ;
- analyses (ventes, météo, régression) ;
- gestion des utilisateurs par les managers.

Accès : `manager,cuisinier,serveur`.
**Tâches :**
- [x] Fonctionnalités en service ; photos des plats dans `storage`, republiées par un proxy public
**Tests à passer avant de clore le lot :**
- [x] 127 tests backend (`backend/api/tests.py`) ; `cloisonnement.spec.ts` présent
**Vérifié le :** 2026-10-31 — relevé par lecture (version en service = `827d4fc`), tests non rejoués.
L'app n'était pas couverte par le chantier tests.

## Lot 2 — Gestion des utilisateurs limitée aux comptes de l'app   ·   statut : livré
**Objectif :** un manager n'agit que sur les membres de `manager`, `cuisinier` ou `serveur`.
**Constat [C] :**
- `UtilisateurRolesView`, `UtilisateurInvitationView` et `UtilisateurEtatView`
  (`backend/api/views_users.py:103-148`) prennent un `user_id` arbitraire.
- Le compte de service `restauration-admin` a `manage-users`.
- Un manager peut donc désactiver n'importe quel compte du realm, ou en réinitialiser le mot de passe
  par « inviter » (`set_temporary_password`) — superutilisateur compris.

**P1, urgence U4.**
**Tâches :**
- [x] Refuser (404) tout `user_id` absent de `list_app_users()` ; un manager ne se désactive pas lui-même
  et ne se retire pas le rôle `manager` (403) — `_cible`, `_est_soi_meme` dans `views_users.py`.
  L'invitation pose le mot de passe sur l'`id` vérifié (plus de relecture par email).
- [ ] Revoir si `manage-users` peut être restreint (rôles plus fins, ou un groupe dédié) — hors du
  chantier « urgences » (contrat v1 § 7 : le rôle du compte de service n'est pas modifié)
**Tests à passer avant de clore le lot :**
- [x] Keycloak simulé : désactiver, inviter ou changer les rôles d'un compte hors app → 404, et aucun appel d'administration émis
  (`GestionUtilisateursPerimetreTest.test_hors_app_*`, `test_liste_illisible_502_sans_appel`, `test_non_manager_refuse_avant_toute_lecture`)
- [x] Un compte de l'app reste géré normalement (`test_membre_*`, `test_manager_peut_*`) ;
  le manager contre lui-même → 403 (`test_manager_ne_se_*`)
**Vérifié le :** 2026-10-31 — `bash chantiers/tests/essai.sh restauration` : 140 tests verts (127 + 13). **Mis en service le 2026-10-31** (chantier « urgences ») : image construite pendant que l'ancienne tournait, `scripts/app-test.sh` vert sur cette image, puis `up -d --no-build` ; test de cloisonnement par `lab-runner` vert après déploiement.
Contre-épreuve : les 13 nouveaux tests joués sur l'ancien `views_users.py` → 8 échecs, comme attendu.
(« Pas encore en service », écrit avant la mise en service ci-dessus, retiré le 2026-11-08.)

## Lot 3 — Le code en service vient de l'image, pas du dossier   ·   statut : livré
**Objectif :** un redémarrage ne met plus en service le contenu du dossier sans tests.
**Constat [C] :** `docker-compose.yml:23-24` monte `./backend:/app`. **P1.**
**Tâches :**
- [x] Retirer le montage (fait dans `docker-compose.yml` ; le Dockerfile copie déjà le code, `COPY . .` ;
  `frontend` ne monte que sa configuration nginx ; aucun code n'écrit sous `/app` à l'exécution)
- [x] Reconstruire, tester, puis `up -d --no-build` (déploiement, par l'architecte) — fait le 2026-10-31 (« Mis en service » ci-dessous)
**Tests à passer avant de clore le lot :**
- [x] `docker inspect restauration-backend` ne montre aucun montage sur `/app` ; suite verte (2026-10-31 : `Mounts=[]`)
  (suite verte par `essai.sh` ; `docker compose config` ne contient plus aucun `/app` ; le
  `docker inspect` reste à faire après déploiement — aujourd'hui il montre encore le bind)
**Vérifié le :** 2026-10-31 — `docker compose config -q` valide, sans montage `/app`. **Mis en service le 2026-10-31** (chantier « urgences ») : image construite pendant que l'ancienne tournait, `scripts/app-test.sh` vert sur cette image, puis `up -d --no-build` ; test de cloisonnement par `lab-runner` vert après déploiement.
2026-11-08 : `docker inspect restauration-backend` ne montre toujours aucun montage (conteneur du 2026-11-01).

## Lot 4 — Envoi de la photo d'un plat depuis l'interface   ·   statut : à faire
**En attente** (2026-12-06) : code terminé et poussé (`7e22e55`) ; reste le déploiement (bloqué par
https://github.com/Sacha37420/lab-admin/issues/14) et l'essai en navigateur réel. Remis à « à faire » sur décision du
développeur, pour avancer le lot 5.
**Objectif :** un manager ajoute ou remplace la photo d'un plat depuis la page Plats, sans passer par l'API.
**Constat [C] :**
- Le backend accepte `photo_file` (`serializers.py:250`), mais `frontend/src/app/core/api.service.ts:90` ne connaît que `photo`.
- `updatePlat` envoie un `PUT` ; le bouton Activer/Désactiver n'envoie que `{actif}` : un `PUT` incomplet est refusé (400).
- Un échec de `storage` à l'envoi n'est pas rattrapé : erreur 500 sans message.
**Tâches :**
- [x] `updatePlat` en `PATCH` (mise à jour partielle : bouton Activer/Désactiver, formulaire)
- [x] Page Plats : champ fichier (images seulement) avec aperçu dans la fenêtre d'édition, vignette de la photo sur chaque
  carte ; envoi en multipart (`FormData`) quand un fichier est choisi, en JSON sinon ; erreur d'enregistrement affichée ; selects en `[ngValue]` (recette, catégorie et sous-catégorie arrivaient
  en chaînes, `"null"` compris, et le filtre des sous-catégories ne trouvait rien)
- [x] Backend : un échec de `storage` à l'envoi répond 502 avec un message, sans créer ni modifier le plat
**Tests à passer avant de clore le lot :**
- [x] `PlatPhotoTest` (`storage` simulé) : création multipart comme l'envoie le front (`recette` vide, booléens en texte) → 201
  et photo déposée ; remplacement par `PATCH` multipart → nouvelle photo, ancienne supprimée ; `PATCH` JSON `{actif}` → 200
  sans toucher la photo ; `storage` en échec → 502, base inchangée ; serveur ou cuisinier → 403
- [x] `ng build` vert
- [ ] En navigateur réel : la photo envoyée s'affiche sur `/commander` sans connexion (à faire par le développeur après
  déploiement : l'essai n'a pas le compte de service `restauration-admin` qui écrit dans `storage`)
**Vérifié le :** 2026-12-06 — non déployé. `PlatPhotoTest` 7/7 en local (SQLite, réglages jetables) ; suite entière 158 tests OK ;
`makemigrations --check` : aucun changement. Contre-épreuve sur l'ancien `views.py` : 2 erreurs (`test_storage_en_echec_502_base_inchangee`,
`test_purge_en_echec_ne_casse_pas_la_mise_a_jour`), comme attendu. `ng build` vert. Essai `dev-sacha` construit : `/plats` en 200, le
bundle servi porte `photo_file`, `/api/plats/` en 403 sans jeton. Restent la suite par `deploy` (Postgres), `run_tests` et l'essai en navigateur.

## Lot 5 — Caisse : inaltérabilité et chaînage des encaissements   ·   statut : à faire
**En attente** (2026-12-06) : code terminé et poussé (`05fa797`, `6ed32f5`) ; reste le déploiement, bloqué par
https://github.com/Sacha37420/lab-admin/issues/14. Remis à « à faire » sur décision du développeur, pour avancer le lot 8.
**Objectif :** l'app est de fait un logiciel de caisse. Voie retenue par le développeur le 2026-12-06 :
**auto-attestation de l'éditeur** (attestation individuelle, art. 286 I 3° bis CGI). La loi de finances 2025 (art. 43)
l'avait supprimée ; la loi de finances 2026 (loi n° 2026-103, art. 125) l'a rétablie. À revérifier sur le site de la DGFiP
avant de signer l'attestation (lot 8). Ce lot couvre les conditions **I**naltérabilité et **S**écurisation ; le lot 8
couvre la **C**onservation, l'**A**rchivage et l'attestation.
**Constat [C] :**
- `CommandeViewSet` et `PaiementViewSet` sont des `ModelViewSet` libres (`views.py:576,745`) : un paiement encaissé se
  modifie ou se supprime ; `Paiement.commande` et `LigneCommande.commande` sont en `CASCADE`.
- `PaiementViewSet` accepte `POST`/`PATCH` de tout employé, et la page Commandes propose un menu de statut du paiement :
  n'importe quel rôle peut passer un paiement à « payé » sans encaissement tracé.
- Le webhook Stripe fait un `update_or_create` sur le paiement (`views_stripe.py`), donc il réécrit une ligne existante.
- La base en service porte **deux** statuts « payé » : `payé` (ancien libellé accentué, 4 paiements, 20 €) et `paye`
  (libellé du code, 2 paiements, 5 €) — relevé le 2026-12-06 par `sql`. Le code ne comparait qu'à `paye` : analyses de
  ventes et factures ignoraient les 4 anciens.
- Les ventes agrégées (`VenteAgregee`, `ventes.py:61,149`) sont recalculées par suppression puis reconstruction. Ce sont des
  données d'analyse dérivées, pas des données fiscales : elles peuvent rester ainsi tant que leur source est inaltérable.
**Tâches :**
- [x] Ⓟ Choix de la voie : auto-attestation (2026-12-06)
- [x] Une commande dont le paiement est « payé » est **close** : `PUT`/`PATCH`/`DELETE` sur la commande, ses lignes ou son
  paiement → 409 (paiement : 405, l'API est en lecture seule) ; seul le statut de service reste modifiable ; l'écriture tient
  sa commande et son paiement en `PROTECT`, le modèle refuse `save`/`delete`/`update` après création
- [x] Annulation par **écriture inverse** : action `annuler` (manager) qui crée un enregistrement d'annulation de montant
  négatif, avec motif et auteur, sans toucher l'original
- [x] Journal des encaissements `EcritureCaisse` en ajout seul : un enregistrement par encaissement et par annulation
  (horodatage, montant TTC, TVA, méthode, auteur, n° de séquence continu), chaîné par empreinte SHA-256 de son contenu et de
  l'empreinte précédente ; écrit dans la même transaction que le paiement (sur place, libre-service, webhook Stripe)
- [x] `PaiementViewSet` en lecture seule ; le menu de statut du paiement retiré de la page Commandes (remplacé par
  « Annuler l'encaissement », manager) ; ajout et suppression de lignes masqués sur une commande close
- [x] Webhook Stripe idempotent : un second événement pour une commande déjà payée ne réécrit rien
- [x] Commande de gestion `verifier_chaine_caisse` et endpoint manager de vérification : rend la première rupture trouvée
- [x] Reprise de l'existant (migration `0027_reprise_journal_caisse`) : une écriture par paiement déjà payé, auteur `reprise`,
  rejouable — testée par `RepriseJournalCaisseTest`
- [x] Les deux libellés reconnus (`constants.STATUTS_PAIEMENT_PAYE`) par la reprise et les contrôles de caisse ; migration
  `0028_normaliser_statut_paye` : les paiements `payé` passent au statut `paye` (montants intacts), l'ancien statut est retiré
  — testée par `RepriseJournalCaisseTest.test_normalisation_du_statut_paye`
- [x] README : section « Caisse : journal des encaissements », droits mis à jour
**Tests à passer avant de clore le lot :**
- [x] `CaisseInalterableTest` : `PUT`/`PATCH`/`DELETE` d'un paiement payé (405), de sa commande ou d'une de ses lignes (409), base inchangée
- [x] `CaisseAnnulationTest` : `annuler` crée une écriture inverse de montant négatif, l'original reste intact ; un non-manager → 403
- [x] `CaisseChaineTest` : chaque encaissement (sur place, libre-service, Stripe) ajoute une écriture chaînée ; séquence
  continue ; une altération en SQL brut (montant, ordre, suppression d'une ligne) est détectée par `verifier_chaine_caisse`
- [x] `StripeWebhookIdempotentTest` : deux `checkout.session.completed` pour la même commande → une seule écriture
- [ ] Suite backend entière verte par `deploy` ; `run_tests` (cloisonnement) vert
**Vérifié le :** 2026-12-06 — non déployé. `api/test_caisse.py` : 21 tests OK en local (SQLite, réglages jetables), dont
`RepriseJournalCaisseTest` ; suite entière 179 tests OK ; `makemigrations --check` : aucun changement. Contre-épreuve avec
l'ancien `views.py`/`views_stripe.py` : 17 des 20 en échec (les 3 autres ne passent pas par les vues : refus ORM, reprise, annulation
d'une commande non encaissée). `ng build` vert. Essai `dev-sacha` : migrations 0026, 0027 et 0028 appliquées sur Postgres (`django_migrations` du schéma `restauration__essai`),
`/api/caisse/ecritures/` et `/verifier/` en 403 sans jeton (route présente). Restent la suite par `deploy` (Postgres) et `run_tests`, bloqués par lab-admin#14.

## Lot 6 — Gabarit front, documentation et chemin à portes   ·   statut : à faire
**Bloqué** (2026-12-06) : code terminé et poussé, mais non déployable tant que https://github.com/Sacha37420/lab-admin/issues/14
n'est pas résolu. Remis à « à faire » sur décision du développeur, pour avancer le lot 4 pendant l'attente.
**Objectif :** même comportement que le gabarit corrigé (T3), un README, un déploiement par le moteur (T1).
**Tâches :**
- [x] Polices en chemin relatif ; `redirectUri` sur la page courante (`core/redirect-uri.ts`, copie de lab-admin ; sauf `/commander`, en `check-sso`, qui garde `appUrl`) ; `tokenBases()` (`core/env.ts` : la seule API de l'app ; `core/token-scope.ts`, copie de lab-admin) ; `pkceMethod: 'S256'` (front) — `--pkce` sur le client reste à poser par l'architecte après déploiement
- [x] Ports publiés liés à `${LAB_BIND_ADDR:-127.0.0.1}` (chantier « failles », I1)
- [x] Couleurs du bouton Stripe en tokens — tranché le 2026-12-06 : les couleurs de marque restent, mais portées par
  `--brand-stripe`, `--brand-stripe-hover`, `--brand-stripe-on` (`styles.scss`) ; plus aucune couleur en dur dans
  `commande-publique.component.scss`
- [x] `README.md` : rôles, parcours de commande publique, Stripe, gestion des comptes, réglages
- [x] Le chemin à portes refuse un `.keycloak-service-account-roles` non vide : pour cette app du
  superutilisateur, la règle ne s'applique qu'à un autre propriétaire. Le dire dans le README (section « Compte de service et chemin à portes »).
- [x] `lab-module.json` porté par le dépôt (reprend `modules/restauration.json` du lab et y ajoute les réglages
  `VAULT_ENCRYPTION_KEY`, `RESTO_*`, `FACTURE_TVA_TAUX`, sans valeur)
- [x] Image backend reconstructible : Playwright 1.65 (non borné) embarque un `node` qui exige `libatomic1`, absent de
  `python:3.12-slim` — le build échouait (`libatomic.so.1: cannot open shared object file`, essai du 2026-12-06).
  `backend/Dockerfile` installe `libatomic1` avant `playwright install --with-deps chromium`
- [ ] Ⓟ **Déploiement par le moteur bloqué par deux portes du lab** (constaté le 2026-12-06, job `efd94c2d8f10187e`) :
  1. `app-sync.sh` refuse tout commit qui suit `.keycloak-client-opts`. Le retirer par `git rm --cached` ferait
     **supprimer** la copie du serveur au `checkout` (passage d'un commit qui le suit à un commit qui ne le suit plus),
     puis `validate-app.sh` refuserait « `.keycloak-client-opts` absent ». Il faut qu'un administrateur garde ou
     réécrive ce fichier côté serveur au moment du retrait.
  2. `validate-app.sh` refuse un `.keycloak-service-account-roles` non vide, sans exception de propriétaire ; or la page
     Utilisateurs a besoin de `manage-users`. Décision du lab attendue (exception, ou autre voie que ce fichier).
  Ticket : https://github.com/Sacha37420/lab-admin/issues/14 (2026-12-06).
**Tests à passer avant de clore le lot :**
- [x] Lien direct conservé ; WOFF2 en 200 ; `validate-app.sh restauration --quality-only` vert — *2026-11-01 : lien direct et WOFF2 vérifiés ; 2026-11-08 : `validate-app.sh --quality-only` (copie jetable, `valq.sh`) code 0*
- [ ] `commande-publique.component.scss` sans aucune couleur hexadécimale (`grep`) ; `ng build` vert ; `lab-module.json`
  valide (JSON, clés du schéma 1, aucune valeur de réglage) ; déploiement par `deploy` avec tests backend verts et
  `run_tests` (cloisonnement) vert
**Vérifié le :** 2026-11-01 — non déployé. Chantier « failles » (secteur E) : image candidate
`restauration-frontend:candidat` construite (`npm install` + `ng build` OK ; le bundle porte
`pkceMethod:"S256"`, les WOFF2 sont référencés en `./media/…`) ; `docker compose config` rend
`host_ip: 127.0.0.1` pour les deux ports. Les tests du lot demandent le déploiement. Restent les
couleurs du bouton Stripe, le README et la règle du chemin à portes (hors chantier).

## Lot 7 — Coffre des secrets sous une clé propre (`VAULT_ENCRYPTION_KEY`)   ·   statut : livré
**Objectif :** les secrets chiffrés de l'app (Stripe, SMTP, Mistral, Météo, portails fournisseurs) ne dépendent plus de `SECRET_KEY` (chantier « failles », F7 → I3).
*Annotation du 2026-12-12 (modal-ia) :* la clé Mistral ne fait plus partie du coffre — remplacée par l'IA du lab
(Modal, par oauth-hub), effacée par la migration `0029_purger_cle_ia` et sa table retirée par `0030_lab_ai` (lot 9).
Le coffre garde les secrets non-IA (Stripe, SMTP, Météo, portails fournisseurs).
*Annotation du 2026-12-31 (smtp-apps) :* l'app n'a plus de compte SMTP, réglé dans oauth-hub (lot 11).
**Constat [C] :** `EncryptedTextField` dérivait sa clé Fernet de `SECRET_KEY` et rendait **le texte chiffré** quand le
déchiffrement échouait : faire tourner `SECRET_KEY` détruisait en silence les secrets, une fuite de `SECRET_KEY` les livrait.
**Tâches :**
- [x] `backend/api/fields.py` : chiffrement sous `VAULT_ENCRYPTION_KEY` (`config/settings.py`, sans valeur par défaut) ;
  lecture de l'ancien chiffrement par `MultiFernet` ; valeur indéchiffrable traitée comme absente (journalisée sans sa
  valeur), sauf valeur historique en clair (pas de forme `gAAAAA…`)
- [x] Migration de données `backend/api/migrations/0025_rechiffrer_coffre.py` : rechiffre chaque valeur lisible (ancienne clé ou clair) en SQL brut ; laisse en base
  l'indéchiffrable ; rejouable ; retour arrière = remise sous l'ancienne clé
**Tests à passer avant de clore le lot :**
- [x] `backend/api/test_coffre.py` : chiffré sous la nouvelle clé et pas sous l'ancienne ; ancienne valeur relue puis rechiffrée ; clair
  historique relu puis rechiffré ; valeur corrompue ou d'une autre clé → absente, journal sans la valeur ; rotation de
  `SECRET_KEY` sans perte ; clé absente des réponses de l'API
**Vérifié le :** 2026-11-01 — non déployé. `bash chantiers/tests/essai.sh restauration` : 151 tests OK (11 dans `api/test_coffre.py`, joués aussi seuls) ; `makemigrations --check` : aucun changement. Les réponses gardaient alors le masque `••••••••` + 4 derniers caractères (8 pour Stripe) ; depuis `cc3268e` (en service le 2026-11-01), le masque seul ; une valeur indéchiffrable y donne désormais `''` au lieu d'un suffixe de texte chiffré.

## Lot 8 — Caisse : clôtures, archives et attestation   ·   statut : en cours
**Objectif :** compléter l'auto-attestation (lot 5) par les conditions de **C**onservation et d'**A**rchivage, et
rédiger l'attestation individuelle de l'éditeur. S'appuie sur le journal du lot 5 (code poussé, pas encore déployé).
**Constat [C] :** `TIME_ZONE` n'est pas réglé (`config/settings.py`) : Django prend `America/Chicago`. Une journée de caisse
découpée dans ce fuseau commencerait à 7 h, heure de Paris. Les clôtures utilisent donc un fuseau explicite
(`CAISSE_FUSEAU`, `Europe/Paris` par défaut) ; le réglage global n'est pas modifié ici.
**Tâches :**
- [ ] Clôture journalière (Z) `ClotureCaisse` : écritures non encore clôturées jusqu'au jour J inclus (fuseau de caisse),
  totaux TTC et TVA, ventilation par taux et par méthode, nombre d'écritures, première et dernière séquence,
  **grand total perpétuel** ; chaînée par empreinte SHA-256 à la clôture précédente ; ajout seul comme le journal
- [ ] Clôtures mensuelle et annuelle : cumul des clôtures de la période, possibles une fois la période échue et toutes ses
  écritures clôturées ; une clôture déjà faite pour une période est refusée (409)
- [ ] `cloturer_caisse` (commande de gestion, à lancer chaque jour) et endpoints manager : clôturer les journées échues,
  clôturer un mois ou une année ; vérification de chaîne étendue aux clôtures
- [ ] Archive d'une période close (clôture mensuelle ou annuelle) : JSON (écritures, clôtures, empreinte de l'archive) et CSV
  des écritures, déposés dans `storage` (jamais en base ni sur un volume) ; `ArchiveCaisse` garde le chemin et l'empreinte ;
  téléchargement manager ; recalcul de l'empreinte hors de l'app décrit dans la documentation
- [ ] Page « Caisse » (manager, section Administration) : clôtures, vérification, archives
- [ ] Conservation 6 ans : aucune purge des écritures, clôtures, archives et factures ; le dire dans le README
- [ ] Modèle d'attestation individuelle de l'éditeur (`docs/attestation-caisse.md`) : version du logiciel, conditions
  remplies, renvoi aux tests ; à signer par le développeur, pas par l'IA
**Tests à passer avant de clore le lot :**
- [ ] `ClotureCaisseTest` : la clôture Z donne les bons totaux, ventilations et grand total (annulations comprises) ; journée
  découpée dans le fuseau de caisse ; seconde clôture du même jour → 409 ; mensuelle et annuelle cumulent ; chaînage des
  clôtures vérifié, altération en SQL brut détectée ; une clôture ne se modifie ni ne se supprime
- [ ] `ArchiveCaisseTest` (`storage` simulé) : l'archive contient toutes les écritures et clôtures de la période et son
  empreinte se recalcule à l'identique ; période non close → 409 ; `storage` en échec → 502 sans `ArchiveCaisse` ; non-manager → 403
- [ ] `ng build` vert
- [ ] Suite backend entière verte par `deploy` ; `run_tests` (cloisonnement) vert
**Vérifié le :**

## Lot 9 — IA par Modal (chantier « modal-ia »)   ·   statut : livré
**Objectif :** plus aucune clé d'IA dans l'app : robot fournisseur, génération de recettes et calendrier d'événements
passent par l'IA du lab (Modal, compte de chaque utilisateur, par oauth-hub).
**Tâches :**
- [x] `backend/api/lab_ai.py` et `enregistrer_ia` (copies identiques du gabarit), `backend/lab-ai.json` (service `chat`)
- [x] Vues : jeton de la personne (`user_token`) ; robot : `on_behalf_of=SynchroCatalogue.owner_sub` ; erreur ⇒ `ai_<code>`, jamais 500
- [x] Migrations `0029_purger_cle_ia` (clé Mistral effacée sans déchiffrement) et `0030_lab_ai` (table retirée,
  `owner_sub`, `code_erreur`) ; route et écran de saisie de clé retirés ; prompts gardés
- [x] Commandes publiques lisibles avec leur jeton seulement (`0031_commande_jeton_public`) ; sortie réseau du robot
  par un proxy qui refuse toute adresse privée (`api/egress.py`)
**Tests à passer avant de clore le lot :**
- [x] `api/test_ia_du_lab.py`, `api/test_egress.py`, `api/test_commande_publique_jeton.py` ; suite entière verte
**Vérifié le :** 2026-12-12 — PR #5 (`c7db5c2`, `f2c5c3b`) : 270 tests OK, `makemigrations --check` propre, `ng build` OK.

## Lot 10 — IA lisible côté utilisateur (modal-ia, contrat v7)   ·   statut : livré
**Objectif :** dire à chacun où en est l'IA de l'app pour lui (pas activée, en construction, en échec, à mettre à jour,
crédit épuisé), avant l'échec, avec le bon lien vers oauth-hub — sans libellé écrit en dur dans l'app.
**Tâches :**
- [x] `lab_ai.py`, `enregistrer_ia.py`, `api/test_lab_ai_identite.py`, `api/test_lab_ai.py`, `api/test_enregistrer_ia.py`
  et `frontend/src/app/shared/lab-ai/` recopiés à l'identique du gabarit (sha256 vérifiés par le test d'identité)
- [x] `GET /api/ai-status/` (`lab_ai.status_view`) ; toute erreur d'IA rendue par `LabAIError.as_dict()`
  (`manage_label`, `state` en plus) ; `api/ai_errors.py` retiré
- [x] Robot : `SynchroCatalogue.etat_ia` (migration `0032_synchro_etat_ia`) ; la synchronisation expose `erreur_ia`
  (`as_dict()` reconstruit du code et de l'état) ; `manage_url` gardé pour compatibilité
- [x] `lab-ai.json` : `"title": "Restauration"` ; défauts `LAB_AI_WAIT_S=55`, `LAB_AI_TIMEOUT_S=55`
- [x] Frontend : `<app-ai-status-banner />` sur Recettes, Analyse — événements, Fournisseurs, Paramétrage (carte IA) ;
  `<app-ai-error>` pour la génération de recette, les propositions d'événements et la synchronisation ; plus de lien
  « Activer l'IA… » en dur (`core/ia.ts` et le style `.lien-ia` retirés)
**Tests à passer avant de clore le lot :**
- [x] `api/test_ia_du_lab.py` : 409 `building` (état, phrase, « Suivre la construction »), budget (lien `/oauth-hub/keys`,
  « Voir ma consommation Modal »), état gardé dans la synchronisation, `/api/ai-status/` (prête, en construction, budget,
  `no-store`, sans jeton refusé) ; test d'identité ; suite entière verte ; `ng build` vert
**Vérifié le :** 2026-12-12 — non déployé. `bash chantiers/tests/essai.sh restauration` (code du clone) : 290 tests OK ;
`makemigrations --check` : aucun changement ; `ng build` OK ; `lab-ai.spec.ts` sous Node : 9/9. `title` ne doit partir
qu'après le déploiement d'oauth-hub (A2).

## Lot 11 — Emails par oauth-hub (chantier « smtp-apps »)   ·   statut : livré
**Objectif :** plus aucun compte SMTP ni mot de passe d'envoi dans l'app : chacun règle le sien dans oauth-hub
(« Mon email ») ; à défaut, celui du propriétaire de l'app, puis le compte du lab.
**Tâches :**
- [x] `backend/api/lab_mail.py` et `api/test_lab_mail.py` (copies identiques du gabarit) ; réglages `EMAIL_*` retirés,
  nom affiché = `RESTO_NOM`
- [x] Invitation, facture envoyée depuis Commandes, email d'essai : compte de la personne connectée ; facture d'une
  commande publique : sans personne. Un échec rend `LabMailError.as_dict()` (lien de réglage) et n'annule rien
- [x] `ConfigurationEmail`, sa route et son écran retirés ; migration `0033` : la table `configuration_email` reste en base
- [x] Paramétrage : explication, lien vers oauth-hub et essai d'envoi ; lien de réglage aussi sur Commandes et Utilisateurs
- [x] Table `configuration_email` supprimée (décision du propriétaire, 2026-12-31) : migration `0034`
**Tests à passer avant de clore le lot :**
- [x] `api/test_envoi_emails.py` ; suite entière verte ; `makemigrations --check` ; `ng build` vert
**Vérifié le :** 2026-12-31 — non déployé. `bash chantiers/tests/essai.sh restauration` (code du clone) : 347 tests OK ;
`makemigrations --check` : aucun changement ; `ng build` OK. Reste à éprouver en service : un envoi réel par oauth-hub (app à y
autoriser) et les écrans en navigateur.

## Lot 12 — Robot fournisseur : rattachements fiables   ·   statut : livré
**Objectif :** une synchronisation aboutit du premier coup, modèle endormi compris, et n'écrit ni quantité fausse ni vin
blanc en « Vin rouge » (constaté le 2026-12-31 sur « Auchan alcool »).
**Tâches :**
- [x] Attente du démarrage du modèle (10 min au plus) ; toute autre erreur de l'IA remonte aussitôt
- [x] 8 articles par appel (25 dépassait le délai d'un appel)
- [x] Masses et volumes calculés depuis le texte (`api/contenu.py`), jamais d'après l'IA ; au moindre doute, aucune quantité
- [x] Couleur contraire et effervescents refusés par le code : essayé en réel, le modèle ignore la consigne « le même
  produit, pas le plus proche »
- [x] L'unité d'un article rattaché n'est plus remise à « pièce » à chaque synchronisation
**Tests à passer avant de clore le lot :**
- [x] `api/test_robot_rattachement.py` ; suite entière verte ; `makemigrations --check`
**Vérifié le :** 2026-12-31 — `bash chantiers/tests/essai.sh restauration` (code du clone) : 357 tests OK.

## Mise en service — chantier « failles » (2026-11-01)
Les mentions « non déployé » ci-dessus datent d'avant cette mise en service. Image construite pendant
que l'ancienne tournait, `scripts/app-test.sh` : 151 tests OK, puis `up -d --no-build` ; ports
publiés sur `127.0.0.1` ; client Keycloak passé en PKCE S256 exigé, URI de retour réduites à celles de
l'app (`create-app-client.sh --pkce --prune-uris`) ; cloisonnement `lab-runner` 3/3 avant et après le durcissement du client, puis de nouveau 3/3 sur Keycloak 26.8.1.
Restent les vérifications en navigateur réel notées dans les lots (images, coffres de clés, envois).
