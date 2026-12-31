# Restauration

Gestion d'un restaurant : fournisseurs et catalogue, ingrédients, recettes, plats, commandes,
paiements, planning du personnel, plan de tables avec QR codes, commande publique par les clients
et analyses (événements, météo, ventes, régression).

Django REST (`backend/`) + Angular 18 (`frontend/`), authentification Keycloak, déployée sur le lab
par le moteur (`deploy`). L'avancement et les lots sont dans [FEUILLE_DE_ROUTE.md](FEUILLE_DE_ROUTE.md).

| | Adresse |
|---|---|
| App | `https://<domaine>/restauration/` |
| API | `https://<domaine>/restauration-api/api/` |
| Commande publique | `https://<domaine>/restauration/commander?table=<n>` |

## Rôles

L'accès est réservé aux membres des groupes Keycloak `manager`, `cuisinier` et `serveur`
(`--require-group` dans `.keycloak-client-opts`, puis contrôle de `azp` et du claim `groups` dans
`backend/api/authentication.py`). Dans l'app, les droits sont fixés par vue
(`backend/api/permissions.py`) :

| Domaine | manager | cuisinier | serveur |
|---|---|---|---|
| Fournisseurs, catalogue, robot de synchronisation | tout | — | — |
| Ingrédients, recettes | tout | lecture et écriture (suppression : manager) | — |
| Mouvements de stock | tout | tout | — |
| Unités, stock des plats | tout | lecture | — |
| Plats | tout | — | lecture |
| Catégories de plats, tables, planning | tout | lecture | lecture |
| Commandes (une commande encaissée ne change plus que de statut de service) | tout | tout | tout |
| Paiements | lecture | lecture | lecture |
| Encaissement sur place (`confirmer_paiement`) | oui | — | oui |
| Annulation d'un encaissement, journal de caisse | oui | — | — |
| Analyses, paramétrage (Stripe, essai d’envoi des emails, prompts de l’IA du lab, Météo-France), utilisateurs | tout | — | — |

## Commande publique

1. Le manager crée les tables (page **Plan de tables**) et imprime leurs QR codes. Chaque QR code
   mène à `/commander?table=<n>`.
2. Le client, sans compte, ouvre la page : la carte vient de `GET /api/public/plats/` ; les photos
   des plats sont relayées par `GET /api/public/plats/<id>/photo/` depuis l'app `storage`.
3. Une commande n'est créée que pour une table **existante et active**. Sa création rend un
   **jeton** (`secrets.token_urlsafe(32)`, rendu une seule fois ; seule son empreinte SHA-256 est
   gardée) que la page garde dans `sessionStorage` (cet onglet) et présente dans l'en-tête
   `X-Commande-Jeton` — jamais dans l'URL. Toute route `/api/public/commandes/<id>/…` (détail,
   lignes, paiement, Stripe) exige ce jeton : l'id seul, un mauvais jeton ou celui d'une autre
   commande donnent 404. Les commandes créées par le personnel, ou avant le jeton (2026-12),
   n'en ont pas et ne sont plus consultables ni modifiables par la page publique. Le client
   ajoute ou retire des lignes tant que la commande n'est pas réglée (écritures publiques
   limitées en débit).
4. Règlement :
   - **sur place** (espèces, ticket restaurant…) : le paiement est enregistré « en attente » ; un
     serveur ou un manager le confirme ensuite depuis la page **Commandes** ;
   - **par carte** : uniquement par Stripe Checkout (voir ci-dessous). Une carte déclarée « sur
     place » est refusée.
5. Si le client laisse un email, la facture PDF lui est envoyée (au mieux : un échec d'envoi
   n'empêche pas la commande).

## Caisse : journal des encaissements

Voie retenue : attestation individuelle de l'éditeur (art. 286 I 3° bis CGI). Le lot 5 couvre l'inaltérabilité
et la sécurisation ; clôtures, archives et attestation suivent au lot 8 (voir la feuille de route).

- Chaque encaissement (règlement sur place confirmé, libre-service confirmé, paiement Stripe) ajoute une
  écriture au journal `ecriture_caisse` : numéro continu, montants TTC et TVA, méthode, auteur, détail figé
  des lignes, horodatage, et une empreinte SHA-256 qui inclut celle de l'écriture précédente
  (`backend/api/caisse.py`).
- Une commande encaissée est **close** : ses lignes, son montant et son paiement ne se modifient ni ne se
  suppriment (409). Seul son statut de service (en préparation, servie…) change encore.
- Une erreur se corrige par **Annuler l'encaissement** (manager, motif obligatoire) : une écriture inverse
  de montant négatif s'ajoute, l'encaissement d'origine reste au journal.
- Un paiement « en attente » (libre-service à régler sur place) n'est pas un encaissement.
- Vérifier le journal : `python manage.py verifier_chaine_caisse` (code 1 à la première rupture), ou
  `GET /api/caisse/ecritures/verifier/` (manager). Une ligne modifiée, déplacée ou supprimée en base, ou un
  paiement payé sans écriture, y apparaît.
- Les paiements déjà payés avant l'ouverture du journal y ont été repris (auteur `reprise`, migration 0027).

## Stripe

- Les clés se saisissent dans **Paramétrage → Stripe** (manager) : clé secrète, clé publique et
  secret du webhook. Elles sont chiffrées en base sous `VAULT_ENCRYPTION_KEY` et ne sont jamais
  renvoyées en clair par l'API.
- Sans clé secrète, le paiement en ligne répond 503 et la page propose seulement le règlement sur
  place.
- Le paiement n'est tenu pour acquis qu'à la réception de l'événement `checkout.session.completed`.
  Déclarer dans le tableau de bord Stripe le webhook
  `https://<domaine>/restauration-api/api/stripe/webhook/` ; sa signature est vérifiée avec le
  secret du webhook. Le retour du client sur `/commander?paiement=succes` ne vaut pas paiement.

## Gestion des comptes

Page **Utilisateurs** (manager seulement). Le backend agit sur Keycloak avec le compte de service
`restauration-admin` (rôles listés dans `.keycloak-service-account-roles`).

- Un manager crée un compte (email, nom, rôles parmi `manager`, `cuisinier`, `serveur`) : un mot de
  passe provisoire est posé et l'invitation part par email (voir « Emails »). Si l'envoi
  échoue, le compte est créé et l'erreur est affichée.
- Il peut changer les rôles, réinviter (nouveau mot de passe provisoire) ou désactiver un compte,
  **seulement** si ce compte est membre d'un groupe de l'app ; tout autre compte du realm répond 404.
- Un manager ne peut ni se désactiver, ni se retirer le rôle `manager` (403).

### Compte de service et chemin à portes

`.keycloak-service-account-roles` n'est pas vide (`manage-users`, `view-users`, `query-users`,
`query-groups`). Le chemin à portes du lab refuse ce fichier non vide pour l'app d'un développeur :
c'est un pouvoir d'administration sur le realm. Cette app appartient au superutilisateur du lab, et
la règle ne s'applique qu'à un autre propriétaire. **Une copie de cette app par un autre
développeur doit retirer ce fichier**, et la page **Utilisateurs** ne fonctionnera pas chez lui.

## Emails

L'app n'a aucun compte d'envoi : `backend/api/lab_mail.py` (copie identique du gabarit) remet chaque
email à **oauth-hub**, où chacun règle son compte (« Mon email », `/oauth-hub/email`).

- Action d'une personne connectée (invitation, facture envoyée depuis **Commandes**, email d'essai de
  **Paramétrage**) : son compte ; à défaut celui du propriétaire de l'app, puis le compte du lab.
- Facture d'une commande publique : personne n'est connecté, donc le compte du propriétaire, puis
  celui du lab. Un échec n'empêche ni la commande ni le paiement.
- En échec, l'API rend `{"code": "mail_error", "detail", "manage_url"?, "manage_label"?}` (502, ou 504
  si oauth-hub tarde trop : l'email est peut-être parti) et l'écran affiche le lien de réglage.
- L'app doit être autorisée une fois dans oauth-hub par un administrateur. Essai en ligne de commande :
  `python manage.py test_email <adresse>`. `LAB_MAIL_MODE=journal` écrit les emails dans le journal.
- L'ancien réglage SMTP a disparu : modèle retiré par la migration `0033`, table `configuration_email`
  supprimée par la `0034`.

## IA et robot fournisseur

Trois usages : robot fournisseur, génération de recettes, calendrier d'événements. Tous passent
par l'**IA du lab** (Modal, par oauth-hub — `backend/api/lab_ai.py`, copie identique du gabarit,
service `chat` déclaré dans `backend/lab-ai.json`). Aucune clé n'est saisie dans l'app (l'écran
et la route `mistral/configuration/` ont été retirés, la clé Mistral effacée par la migration
`0029`) ; les prompts restent modifiables dans **Paramétrage**.

- Une vue paie avec le jeton de la personne qui demande ; en cas d'échec elle répond
  `LabAIError.as_dict()` — `{"code": "ai_<code>", "detail", "manage_url"?, "manage_label"?,
  "state"?}` (jamais 500). La page l'affiche par `<app-ai-error>` (`frontend/src/app/shared/lab-ai/`,
  copie identique du gabarit) : la phrase et, s'il y en a un, le lien vers oauth-hub dont le
  texte (`manage_label`) vient du backend — « Activer l'IA de cette application », « Suivre la
  construction », « Voir ma consommation Modal »…
- `GET /api/ai-status/` rend l'état de l'IA pour la personne connectée ; le bandeau
  `<app-ai-status-banner />` l'affiche en tête des écrans Recettes, Analyse — événements,
  Fournisseurs et dans la carte IA de Paramétrage (rien si l'IA est prête).
- Le robot tourne dans un thread après la requête : il paie au nom de la personne qui a lancé
  la synchronisation (`SynchroCatalogue.owner_sub`, `on_behalf_of`) et enregistre `ai_<code>`
  dans `code_erreur` et l'état de l'activation dans `etat_ia` ; l'API de la synchronisation en
  rend `erreur_ia` (même corps qu'une vue).
- Délais : `LAB_AI_WAIT_S=55` (démarrage du modèle) et `LAB_AI_TIMEOUT_S=55`, sous le
  `timeout = 120` de gunicorn.
- **Sortie réseau du robot** (`backend/api/egress.py`) : Chromium passe tout son trafic par un
  proxy local qui n'accepte qu'Internet — chaque connexion (navigation, chaque saut de
  redirection, sous-ressource, worker, WebSocket) est vérifiée après résolution DNS et ouverte
  vers l'adresse vérifiée (pas de rebinding). Adresses privées, boucle locale, lien local, ULA,
  `0.0.0.0`, IPv4 mappées en IPv6, noms sans point et `localhost` sont refusés ; même règle que
  `robot-lab/engine/url-guard.js`.

## Réglages

Variables propres à l'app, posées par `env_set` (jamais dans le dépôt) et décrites dans
`lab-module.json` :

| Variable | Rôle |
|---|---|
| `VAULT_ENCRYPTION_KEY` | clé Fernet du coffre des secrets ; **obligatoire**, le backend ne démarre pas sans |
| `RESTO_NOM`, `RESTO_ADRESSE`, `RESTO_SIRET`, `RESTO_TVA_INTRA` | en-tête des factures ; `RESTO_NOM` est aussi l'expéditeur affiché des emails |
| `FACTURE_TVA_TAUX` | taux de TVA des factures, en % (défaut 10) |

Les variables `DB_*`, `KEYCLOAK_*`, `SECRET_KEY`, `DOMAIN`, `LAB_*` sont gérées par le lab.
Les fichiers (photos des plats) sont stockés dans l'app `storage`, jamais en base ni sur un volume.

## Tests

```bash
cd backend && python manage.py test          # tests backend (joués par le moteur avant mise en service)
```

`frontend/e2e/cloisonnement.spec.ts` est le test de cloisonnement du lab, joué par `run_tests`
après chaque déploiement ; il est copié tel quel du gabarit et ne doit pas être adapté.

## Licence

MIT — voir [LICENSE](LICENSE).
