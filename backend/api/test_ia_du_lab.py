"""IA du lab (Modal, par oauth-hub) — chantier « modal-ia », I3/I4.

Pour chaque vue qui appelle l'IA — génération de recette (`recettes/generer/`),
événements (`analyse/evenements/proposer-mistral/`) — :
- oauth-hub répond `not_ready` ⇒ 409 `ai_not_ready` avec `manage_url` ;
- Modal répond 503 ⇒ 503 `ai_warming` ;
- aucune réponse imprévue (corps illisible, exception réseau, JSON de travers) ne
  donne une 500, et aucune ne laisse passer une URL ou un secret ;
- qui paie : le jeton de la personne.
Robot fournisseur (thread, sans utilisateur connecté) : il paie au nom de la personne
qui a lancé la synchronisation (`owner_sub`), et enregistre `ai_<code>` dans la
synchronisation. Enfin, la purge de la clé Mistral (migrations 0029 et 0030).

Le double est au niveau de `requests.post` de `api.lab_ai` : le client commun
s'exécute réellement.
"""
import json
import time
from unittest import mock

import jwt
import requests
from cryptography.hazmat.primitives.asymmetric import rsa
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient

from . import lab_ai
from .authentication import KeycloakJWTAuthentication
from .models import Fournisseur, SynchroCatalogue

CLIENT_ID = 'restauration'
CLE_RSA = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class JwksLocal:
    class _Cle:
        key = CLE_RSA.public_key()

    def get_signing_key_from_jwt(self, token):
        return self._Cle()


def jeton(uid='alice', groups=('manager',)):
    return jwt.encode({'sub': f'sub-{uid}', 'preferred_username': uid, 'azp': CLIENT_ID,
                       'email': f'{uid}@ssolab.local', 'groups': list(groups),
                       'exp': int(time.time()) + 300}, CLE_RSA, algorithm='RS256')


# ── Faux Keycloak, faux oauth-hub, faux Modal ─────────────────────────────────

HUB = 'http://faux-hub:8000'
KC_TOKEN = 'http://faux-keycloak:8080/realms/ssolab/protocol/openid-connect/token'
MODAL = 'https://faux--restauration-chat.modal.run'
URL_CLE = f'{HUB}/api/ai/{CLIENT_ID}/key'
MANAGE_URL = f'/oauth-hub/ai?app={CLIENT_ID}'
BUDGET_URL = '/oauth-hub/keys'
CLE_MODAL = 'ws-SECRET-modal-0123'
SECRET_SERVICE = 'secret-du-compte-de-service'
SECRETS = (CLE_MODAL, 'wk-ID-modal', SECRET_SERVICE, 'jeton-du-service', HUB, MODAL, 'modal.run')

REGLAGES = dict(
    KEYCLOAK_CLIENT_ID=CLIENT_ID,
    KEYCLOAK_REQUIRED_GROUPS='manager,cuisinier,serveur',
    LAB_AI_APP=CLIENT_ID,
    LAB_AI_OAUTH_HUB_URL=HUB,
    LAB_AI_SERVICE_CLIENT_ID='restauration-admin',
    LAB_AI_SERVICE_CLIENT_SECRET=SECRET_SERVICE,
    LAB_AI_KEYCLOAK_TOKEN_URL=KC_TOKEN,
    LAB_AI_WAIT_S=0,      # un 503 de Modal devient aussitôt `warming`, sans attente
    LAB_AI_TIMEOUT_S=5,
)


class Rep:
    def __init__(self, status, corps=None, brut=None):
        self.status_code = status
        self._corps = corps
        self._brut = brut

    def json(self):
        if self._brut is not None:
            return json.loads(self._brut)
        if self._corps is None:
            raise ValueError('pas de JSON')
        return self._corps


def cle_ok():
    return Rep(200, {'app': CLIENT_ID, 'auth_scheme': 'modal-proxy', 'key_id': 'wk-ID-modal',
                     'key_secret': CLE_MODAL, 'endpoints': {'chat': MODAL}})


def hub_409(code='not_ready', state=None):
    return Rep(409, {'code': code, 'detail': 'phrase du hub', 'state': state,
                     'manage_url': '/oauth-hub/ai'})


def modal_json(objet, finish='stop'):
    contenu = objet if isinstance(objet, str) else json.dumps(objet)
    return Rep(200, {'choices': [{'index': 0, 'finish_reason': finish,
                                  'message': {'role': 'assistant', 'content': contenu}}],
                     'usage': {'prompt_tokens': 1, 'completion_tokens': 1}})


class FauxReseau:
    """Remplace `api.lab_ai.requests.post`. Une file de réponses par cible ; la dernière
    réponse d'une file est rejouée indéfiniment."""

    def __init__(self, hub=None, modal=None):
        self.files = {'hub': list(hub or [cle_ok()]), 'modal': list(modal or []),
                      'keycloak': [Rep(200, {'access_token': 'jeton-du-service', 'expires_in': 300})]}
        self.appels = []

    def __call__(self, url, **kw):
        cible = ('keycloak' if url == KC_TOKEN else 'hub' if url.startswith(HUB)
                 else 'modal' if url.startswith(MODAL) else None)
        self.appels.append((cible, url, kw))
        if cible is None:
            raise AssertionError(f'URL inattendue : {url}')
        file = self.files[cible]
        if not file:
            raise AssertionError(f'aucune réponse prévue pour {cible}')
        item = file.pop(0) if len(file) > 1 else file[0]
        if isinstance(item, BaseException):
            raise item
        return item

    def vers(self, cible):
        return [a for a in self.appels if a[0] == cible]


class _IA:
    """Mélange commun : JWKS local, réseau de l'IA fermé par défaut."""

    def installer(self):
        lab_ai._forget_service_token()
        self.addCleanup(lab_ai._forget_service_token)
        self.reseau = FauxReseau(hub=[AssertionError('appel à oauth-hub non prévu')])
        p = mock.patch('api.lab_ai.requests.post',
                       side_effect=lambda url, **kw: self.reseau(url, **kw))
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(KeycloakJWTAuthentication, '_get_jwks_client',
                              classmethod(lambda cls: JwksLocal()))
        p.start()
        self.addCleanup(p.stop)

    def reseau_ia(self, **files):
        self.reseau = FauxReseau(**files)
        return self.reseau


RECETTE = {'nom': 'Tarte', 'nb_portions': 4, 'temps_preparation': 30,
           'instructions_html': '<p>Cuire.</p>',
           'ingredients': [{'nom': 'Farine', 'quantite': 200, 'unite': 'g'}]}
EVENEMENTS = {'evenements': [{'titre': 'Fête', 'date_debut': '2026-06-21',
                              'surplus_frequentation': 20, 'confiance': 'haute'}]}


@override_settings(**REGLAGES)
class VuesIATests(_IA, TestCase):

    def setUp(self):
        self.installer()
        self.jeton = jeton('alice')
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.jeton}')
        self.vues = {
            'recette': lambda: self.client.post('/api/recettes/generer/',
                                                {'demande': 'une tarte'}, format='json'),
            'evenements': lambda: self.client.post('/api/analyse/evenements/proposer-mistral/',
                                                   {'ville': 'Tours', 'annee': 2026}, format='json'),
        }
        self.bonne_reponse = {'recette': RECETTE, 'evenements': EVENEMENTS}

    def assertSansSecret(self, r):
        texte = r.content.decode()
        for secret in SECRETS:
            self.assertNotIn(secret, texte)

    def test_ia_pas_activee_409_avec_lien(self):
        for nom, vue in self.vues.items():
            with self.subTest(nom):
                reseau = self.reseau_ia(hub=[hub_409('not_ready')])
                r = vue()
                self.assertEqual(r.status_code, 409, r.content)
                self.assertEqual(r.json(), {'code': 'ai_not_ready',
                                            'detail': lab_ai._ERRORS['not_ready'][1],
                                            'manage_url': MANAGE_URL,
                                            'manage_label': "Activer l'IA de cette application"})
                self.assertEqual(reseau.vers('modal'), [])

    def test_ia_en_construction_409_avec_etat_et_libelle(self):
        # Contrat v7 : l'état de l'activation choisit la phrase et le texte du lien.
        for nom, vue in self.vues.items():
            with self.subTest(nom):
                self.reseau_ia(hub=[hub_409('not_ready', state='building')])
                r = vue()
                self.assertEqual(r.status_code, 409, r.content)
                self.assertEqual(r.json(), lab_ai.LabAIError('not_ready', 'building').as_dict())
                self.assertEqual((r.json()['state'], r.json()['manage_label'], r.json()['manage_url']),
                                 ('building', 'Suivre la construction', MANAGE_URL))
                self.assertIn('en cours de construction', r.json()['detail'])

    def test_budget_atteint_409_avec_lien(self):
        for nom, vue in self.vues.items():
            with self.subTest(nom):
                self.reseau_ia(hub=[hub_409('budget_reached')])
                r = vue()
                self.assertEqual(r.status_code, 409)
                self.assertEqual(r.json(), {
                    'code': 'ai_budget',
                    'detail': "Crédit Modal du mois presque épuisé : l'IA reprend le mois prochain.",
                    'manage_url': BUDGET_URL, 'manage_label': 'Voir ma consommation Modal'})
                self.assertNotIn('state', r.json())

    def test_app_non_autorisee_403_sans_lien(self):
        for nom, vue in self.vues.items():
            with self.subTest(nom):
                self.reseau_ia(hub=[Rep(403, {'code': 'forbidden'})])
                r = vue()
                self.assertEqual(r.status_code, 403)
                self.assertEqual(r.json()['code'], 'ai_not_allowed')
                self.assertNotIn('manage_url', r.json())

    def test_modele_qui_demarre_503(self):
        for nom, vue in self.vues.items():
            with self.subTest(nom):
                self.reseau_ia(modal=[Rep(503)])
                r = vue()
                self.assertEqual(r.status_code, 503)
                self.assertEqual(r.json(), {'code': 'ai_warming',
                                            'detail': lab_ai._ERRORS['warming'][1]})

    def test_aucune_500_ni_fuite_sur_reponse_imprevue(self):
        pannes_hub = {
            'hub illisible': Rep(200, brut='<html>'),
            'hub clé incomplète': Rep(200, {'key_id': 'wk-ID-modal'}),
            'hub 500': Rep(500),
            'hub 409 inconnu': Rep(409, {'code': 'autre'}),
            'hub injoignable': requests.ConnectionError(f'{URL_CLE} refusé'),
            'hub redirige': Rep(302),
        }
        pannes_modal = {
            'modal illisible': Rep(200, brut='<html>'),
            'modal sans choices': Rep(200, {'choices': []}),
            'modal objet de travers': Rep(200, {'choices': [{'message': {'content': 5}}]}),
            'modal pas du JSON': modal_json('Voici une recette : tarte.'),
            'modal tableau': modal_json([1, 2, 3]),
            'modal tronqué': modal_json(RECETTE, finish='length'),
            'modal 401': Rep(401),
            'modal délai': requests.Timeout(f'{MODAL} lent'),
        }
        # Objet JSON rendu, mais pas à la forme attendue par la vue.
        formes_de_travers = {
            'recette': [{'ingredients': 'farine'}, {'ingredients': [5]},
                        {'ingredients': [], 'nb_portions': 'quatre'}],
            'evenements': [{'evenements': 'fête'}, {'evenements': [5]},
                           {'evenements': [{'surplus_frequentation': 'beaucoup'}]}],
        }
        for nom, vue in self.vues.items():
            for panne, rep in pannes_hub.items():
                with self.subTest(vue=nom, panne=panne):
                    self.reseau_ia(hub=[rep])
                    r = vue()
                    self.assertIn(r.status_code, (502, 504), r.content)
                    self.assertTrue(r.json()['code'].startswith('ai_'))
                    self.assertSansSecret(r)
            for panne, rep in pannes_modal.items():
                with self.subTest(vue=nom, panne=panne):
                    self.reseau_ia(modal=[rep])
                    r = vue()
                    self.assertIn(r.status_code, (502, 504), r.content)
                    self.assertIn(r.json()['code'], ('ai_bad_response', 'ai_unavailable', 'ai_timeout'))
                    self.assertSansSecret(r)
            for objet in formes_de_travers[nom]:
                with self.subTest(vue=nom, forme=objet):
                    self.reseau_ia(modal=[modal_json(objet)])
                    r = vue()
                    self.assertEqual(r.status_code, 502, r.content)
                    self.assertEqual(r.json()['code'], 'ai_bad_response')

    def test_reponse_normale_payee_avec_le_jeton_de_la_personne(self):
        for nom, vue in self.vues.items():
            with self.subTest(nom):
                reseau = self.reseau_ia(modal=[modal_json(self.bonne_reponse[nom])])
                r = vue()
                self.assertEqual(r.status_code, 200, r.content)
                (_, url, kw), = reseau.vers('hub')
                self.assertEqual(url, URL_CLE)
                self.assertEqual(kw['headers'], {'Authorization': f'Bearer {self.jeton}'})
                self.assertNotIn('json', kw)
                self.assertEqual(reseau.vers('keycloak'), [])   # pas de compte de service
                (_, _, kw), = reseau.vers('modal')
                self.assertNotIn('model', kw['json'])
                self.assertEqual(kw['json']['response_format']['type'], 'json_schema')
        r = self.vues['evenements']()
        self.assertEqual(r.json()['evenements'][0]['titre'], 'Fête')

    def test_etat_de_l_ia_route_ai_status(self):
        # GET /api/ai-status/ (contrat v7) : état pour la personne, jamais la clé.
        reseau = self.reseau_ia()
        r = self.client.get('/api/ai-status/')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json(), {'ready': True, 'code': None, 'state': None})
        self.assertEqual(r['Cache-Control'], 'no-store')
        self.assertSansSecret(r)
        (_, _, kw), = reseau.vers('hub')
        self.assertEqual(kw['headers'], {'Authorization': f'Bearer {self.jeton}'})
        self.assertEqual(reseau.vers('modal'), [])

        self.reseau_ia(hub=[hub_409('not_ready', state='building')])
        r = self.client.get('/api/ai-status/')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()['ready'], r.json()['code'], r.json()['state'],
                          r.json()['manage_label']),
                         (False, 'not_ready', 'building', 'Suivre la construction'))

        self.reseau_ia(hub=[hub_409('budget_reached')])
        r = self.client.get('/api/ai-status/')
        self.assertEqual((r.json()['code'], r.json()['manage_url']), ('budget', BUDGET_URL))

    def test_ai_status_refuse_sans_jeton(self):
        r = APIClient().get('/api/ai-status/')
        self.assertIn(r.status_code, (401, 403))

    def test_saisie_de_cle_retiree(self):
        self.assertEqual(self.client.get('/api/mistral/configuration/').status_code, 404)


def _fausse_page():
    page = mock.MagicMock()
    page.content.return_value = '<html><body><a href="/catalogue">Catalogue</a></body></html>'
    page.url = 'https://fournisseur.example/'
    return page


def _faux_playwright(page):
    """`sync_playwright()` sans navigateur : un contexte qui rend `page`."""
    pw = mock.MagicMock()
    navigateur = pw.chromium.launch.return_value
    contexte = navigateur.new_context.return_value
    contexte.new_page.return_value = page
    contexte.storage_state.return_value = {'cookies': []}
    gestionnaire = mock.MagicMock()
    gestionnaire.__enter__.return_value = pw
    gestionnaire.__exit__.return_value = False
    return mock.MagicMock(return_value=gestionnaire), pw


@override_settings(**REGLAGES)
class RobotFournisseurIATests(_IA, TransactionTestCase):
    """Thread du robot : réel (passerelle ORM, proxy de sortie), navigateur simulé."""

    def setUp(self):
        self.installer()
        self.fournisseur = Fournisseur.objects.create(nom='Grossiste', url='https://fournisseur.example/')

    def _synchroniser(self, owner_sub='sub-alice'):
        synchro = SynchroCatalogue.objects.create(fournisseur=self.fournisseur, owner_sub=owner_sub)
        fabrique, pw = _faux_playwright(_fausse_page())
        with mock.patch('playwright.sync_api.sync_playwright', fabrique):
            from .robot_fournisseur import synchroniser
            synchroniser(synchro.id)
        synchro.refresh_from_db()
        return synchro, pw

    def test_lancement_memorise_le_sub_de_la_personne(self):
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f'Bearer {jeton("alice")}')
        with mock.patch('api.views.threading.Thread') as fil:
            r = c.post(f'/api/fournisseurs/{self.fournisseur.pk}/synchroniser/')
        self.assertEqual(r.status_code, 202, r.content)
        self.assertEqual(SynchroCatalogue.objects.get(pk=r.json()['id']).owner_sub, 'sub-alice')
        fil.return_value.start.assert_called_once()

    def test_ia_pas_activee_code_enregistre_dans_la_synchro(self):
        self.reseau_ia(hub=[hub_409('not_ready')])
        synchro, _ = self._synchroniser()
        self.assertEqual(synchro.statut, 'echec')
        self.assertEqual(synchro.code_erreur, 'ai_not_ready')
        self.assertEqual(synchro.message, lab_ai._ERRORS['not_ready'][1])
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f'Bearer {jeton("alice")}')
        data = c.get(f'/api/synchros-catalogue/{synchro.pk}/').json()
        self.assertEqual((data['code_erreur'], data['manage_url']), ('ai_not_ready', MANAGE_URL))
        self.assertEqual(data['erreur_ia'], lab_ai.LabAIError('not_ready').as_dict())
        self.assertEqual(synchro.etat_ia, '')

    def test_ia_en_echec_de_construction_etat_garde_dans_la_synchro(self):
        self.reseau_ia(hub=[hub_409('not_ready', state='error')])
        synchro, _ = self._synchroniser()
        self.assertEqual((synchro.code_erreur, synchro.etat_ia), ('ai_not_ready', 'error'))
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f'Bearer {jeton("alice")}')
        data = c.get(f'/api/synchros-catalogue/{synchro.pk}/').json()
        self.assertEqual(data['erreur_ia'], {
            'code': 'ai_not_ready', 'state': 'error', 'manage_url': MANAGE_URL,
            'detail': "La construction de l'IA de cette application a échoué.",
            'manage_label': "Voir l'erreur et relancer"})
        self.assertEqual(data['message'], data['erreur_ia']['detail'])

    def test_budget_dans_la_synchro_lien_vers_mes_cles(self):
        self.reseau_ia(hub=[hub_409('budget_reached')])
        synchro, _ = self._synchroniser()
        self.assertEqual((synchro.code_erreur, synchro.etat_ia), ('ai_budget', ''))
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f'Bearer {jeton("alice")}')
        data = c.get(f'/api/synchros-catalogue/{synchro.pk}/').json()
        self.assertEqual((data['erreur_ia']['manage_url'], data['erreur_ia']['manage_label']),
                         (BUDGET_URL, 'Voir ma consommation Modal'))

    def test_modele_qui_demarre_code_warming(self):
        self.reseau_ia(modal=[Rep(503)])
        # L'attente du démarrage (10 min en service) est éprouvée dans test_robot_rattachement.
        with mock.patch('api.robot_fournisseur.ATTENTE_MODELE_S', 0):
            synchro, _ = self._synchroniser()
        self.assertEqual((synchro.statut, synchro.code_erreur), ('echec', 'ai_warming'))

    def test_paie_au_nom_de_la_personne_qui_a_lance(self):
        # 1er appel : obstacles (« aucun ») ; 2e : navigation, que le robot ne comprend pas.
        reseau = self.reseau_ia(modal=[modal_json({'obstacle': 'aucun'}),
                                       modal_json({'etat': 'perdu', 'raison': 'rien vu'})])
        synchro, pw = self._synchroniser('sub-alice')
        self.assertEqual(synchro.statut, 'echec')
        self.assertEqual(synchro.code_erreur, '')          # échec du robot, pas de l'IA
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f'Bearer {jeton("alice")}')
        data = c.get(f'/api/synchros-catalogue/{synchro.pk}/').json()
        self.assertIsNone(data['erreur_ia'])
        self.assertIsNone(data['manage_url'])
        self.assertEqual(synchro.appels_mistral, 2)
        appels = reseau.vers('hub')
        self.assertEqual(len(appels), 2)
        for _, url, kw in appels:
            self.assertEqual(url, URL_CLE)
            self.assertEqual(kw['json'], {'on_behalf_of': 'sub-alice'})
            self.assertEqual(kw['headers'], {'Authorization': 'Bearer jeton-du-service'})
        (_, _, kw), = reseau.vers('keycloak')
        self.assertEqual(kw['data']['grant_type'], 'client_credentials')
        self.assertEqual(kw['data']['client_id'], 'restauration-admin')
        # Le navigateur est lancé derrière le proxy de sortie (constat D9).
        options = pw.chromium.launch.call_args.kwargs
        self.assertTrue(options['proxy']['server'].startswith('http://127.0.0.1:'))
        self.assertEqual(options['proxy']['bypass'], '<-loopback>')

    def test_synchro_sans_sub_n_appelle_jamais_l_ia(self):
        reseau = self.reseau_ia(modal=[modal_json({'obstacle': 'aucun'})])
        synchro, _ = self._synchroniser(owner_sub='')
        self.assertEqual((synchro.statut, synchro.code_erreur), ('echec', 'ai_not_ready'))
        self.assertEqual(reseau.appels, [])


class MigrationPurgeTests(TransactionTestCase):
    """0029 vide la clé Mistral, 0030 retire la table : aucune clé ne reste en base."""

    AVANT = [('api', '0028_normaliser_statut_paye')]

    def _migrer(self, cible):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(cible)

    def _dernieres(self):
        return MigrationExecutor(connection).loader.graph.leaf_nodes()

    def test_purge_puis_retrait(self):
        self.addCleanup(lambda: self._migrer(self._dernieres()))
        self._migrer(self.AVANT)
        with connection.cursor() as cur:
            cur.execute("INSERT INTO configuration_mistral (id, actif, api_key, modele, updated_at)"
                        " VALUES (1, true, %s, %s, now())", ['gAAAAA-cle-chiffree', 'mistral-large-latest'])
            cur.execute("INSERT INTO prompt_mistral (usage, contenu, updated_at)"
                        " VALUES ('recette', 'Tu es un chef.', now())")

        self._migrer([('api', '0029_purger_cle_ia')])
        with connection.cursor() as cur:
            cur.execute('SELECT count(*) FROM configuration_mistral')
            self.assertEqual(cur.fetchone()[0], 0)

        self._migrer(self._dernieres())
        tables = connection.introspection.table_names()
        self.assertNotIn('configuration_mistral', tables)
        with connection.cursor() as cur:
            # Les prompts sont gardés (ce ne sont pas des secrets).
            cur.execute("SELECT contenu FROM prompt_mistral WHERE usage = 'recette'")
            self.assertEqual(cur.fetchone()[0], 'Tu es un chef.')
            colonnes = [c.name for c in connection.introspection.get_table_description(cur, 'synchro_catalogue')]
        self.assertIn('owner_sub', colonnes)
        self.assertIn('code_erreur', colonnes)
        self.assertIn('etat_ia', colonnes)
        # Aucune table de l'app ne garde une colonne de clé d'IA (la seule `api_key`
        # restante est celle de Météo-France, qui n'est pas une IA).
        with connection.cursor() as cur:
            for table in tables:
                noms = [c.name for c in connection.introspection.get_table_description(cur, table)]
                cles = [n for n in noms if 'api_key' in n or n == 'modele']
                if table == 'configuration_meteo':
                    cles = [n for n in cles if n != 'api_key']
                self.assertFalse(cles, table)
