"""Emails de l'app par oauth-hub : au nom de qui ils partent, et ce que rend un échec.

oauth-hub et Keycloak sont simulés sous le vrai `api.lab_mail.LabMailBackend` (`requests.post`) :
`self.envois` est la liste exhaustive de ce qui serait parti.
"""
import os
import runpy
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest import mock

import requests
from django.apps import apps
from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.core.management import CommandError, call_command
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APITestCase

from . import constants
from .authentication import KeycloakUser
from .models import (
    CanalCommande, Commande, Facture, LigneCommande, Paiement, Plat, StatutCommande, TableRestaurant,
)

KC = 'http://faux-keycloak/token'
JETON = 'jeton-de-la-personne'
LIEN = '/oauth-hub/email'
AUCUN_COMPTE = {'code': 'no_smtp', 'detail': "Aucun compte d'envoi.", 'manage_url': LIEN}


def _reponse(code, corps):
    return mock.Mock(status_code=code, json=mock.Mock(return_value=corps))


@override_settings(EMAIL_BACKEND='api.lab_mail.LabMailBackend', LAB_AI_OAUTH_HUB_URL='http://faux-hub:8000',
                   LAB_AI_SERVICE_CLIENT_ID='restauration-admin', LAB_AI_SERVICE_CLIENT_SECRET='svc-secret',
                   LAB_AI_KEYCLOAK_TOKEN_URL=KC, DEFAULT_FROM_EMAIL='"Chez Léa, bistrot" <rien@localhost>')
class _Base(APITestCase):
    def setUp(self):
        cache.clear()
        self.envois = []
        self.hub = _reponse(200, {'sent': True, 'source': 'user', 'refused': []})

        def post(url, **kwargs):
            if url == KC:
                return _reponse(200, {'access_token': 'jeton-service'})
            self.envois.append(kwargs)
            if isinstance(self.hub, Exception):
                raise self.hub
            return self.hub
        patch = mock.patch('api.lab_mail.requests.post', side_effect=post)
        patch.start()
        self.addCleanup(patch.stop)

    def connecter(self, role='manager'):
        self.client.force_authenticate(
            user=KeycloakUser({'sub': 'u-moi', 'email': 'm@r.fr', 'preferred_username': 'm', 'groups': [role]}),
            token=JETON)

    def commande(self):
        canal, _ = CanalCommande.objects.get_or_create(nom=constants.CANAL_SUR_PLACE)
        statut, _ = StatutCommande.objects.get_or_create(nom=constants.STATUT_CMD_EN_ATTENTE)
        plat = Plat.objects.create(nom='Tarte', prix_unitaire=Decimal('8.00'), actif=True)
        commande = Commande.objects.create(numero_table=4, canal=canal, statut=statut)
        LigneCommande.objects.create(commande=commande, plat=plat, quantite=1,
                                     prix_unitaire_snapshot=Decimal('8.00'))
        return commande

    def assertAuNomDeLaPersonne(self):
        self.assertEqual(len(self.envois), 1)
        self.assertEqual(self.envois[0]['headers'].get('X-Lab-User-Token'), JETON)


class EssaiEnvoiTest(_Base):
    def essayer(self, destinataire='dest@x.fr'):
        return self.client.post('/api/email/test/', {'destinataire': destinataire}, format='json')

    def test_part_avec_le_compte_de_la_personne_et_le_nom_du_restaurant(self):
        self.connecter()
        self.assertEqual(self.essayer().status_code, 200)
        self.assertAuNomDeLaPersonne()
        corps = self.envois[0]['json']
        self.assertEqual((corps['to'], corps['from_name']), (['dest@x.fr'], 'Chez Léa, bistrot'))

    def test_echec_rend_le_lien_de_reglage(self):
        self.connecter()
        self.hub = _reponse(409, AUCUN_COMPTE)
        r = self.essayer()
        self.assertEqual(r.status_code, 502)
        self.assertEqual(r.data, {'code': 'mail_error', 'detail': "Aucun compte d'envoi.",
                                  'manage_url': LIEN, 'manage_label': "Régler l'envoi d'emails"})

    def test_oauth_hub_trop_lent_504(self):
        self.connecter()
        self.hub = requests.ReadTimeout('http://faux-hub:8000/secret')
        r = self.essayer()
        self.assertEqual(r.status_code, 504)
        self.assertNotIn('faux-hub', r.content.decode())

    def test_adresse_absente_ou_invalide_400_sans_envoi(self):
        self.connecter()
        for adresse in ('', None, 'pas-une-adresse', 'a@x.fr\nBcc: b@x.fr', ['a@x.fr']):
            with self.subTest(adresse):
                self.assertEqual(self.essayer(adresse).status_code, 400)
        self.assertEqual(self.envois, [])

    def test_reserve_aux_managers(self):
        self.assertIn(self.essayer().status_code, (401, 403))
        for role in ('serveur', 'cuisinier'):
            self.connecter(role)
            self.assertEqual(self.essayer().status_code, 403)
        self.assertEqual(self.envois, [])

    def test_l_ancienne_route_de_reglage_n_existe_plus(self):
        self.connecter()
        self.assertEqual(self.client.get('/api/email/configuration/').status_code, 404)
        self.assertEqual(self.client.put('/api/email/configuration/', {}, format='json').status_code, 404)


class InvitationTest(_Base):
    def setUp(self):
        super().setUp()
        self.connecter()
        for nom, valeur in (('find_user', None), ('create_user', 'u1'), ('set_user_app_roles', None),
                            ('set_temporary_password', None),
                            ('list_app_users', [{'id': 'u1', 'email': 'a@b.fr', 'prenom': 'Alice',
                                                 'roles': ['serveur']}])):
            patch = mock.patch(f'api.views_users.kc.{nom}', return_value=valeur)
            setattr(self, nom, patch.start())
            self.addCleanup(patch.stop)

    def creer(self):
        return self.client.post('/api/utilisateurs/', {'email': 'a@b.fr', 'nom': 'Martin', 'roles': ['serveur']},
                                format='json')

    def test_creation_porte_le_jeton_de_la_personne(self):
        r = self.creer()
        self.assertEqual((r.status_code, r.data['invitation_envoyee']), (201, True))
        self.assertAuNomDeLaPersonne()

    def test_creation_reussie_malgre_l_email_en_echec(self):
        self.hub = _reponse(409, AUCUN_COMPTE)
        r = self.creer()
        self.assertEqual((r.status_code, r.data['invitation_envoyee'], r.data['id']), (201, False, 'u1'))
        self.assertEqual(r.data['detail'], "Le compte est prêt. Aucun compte d'envoi.")
        self.assertEqual(r.data['manage_url'], LIEN)
        self.create_user.assert_called_once()

    def test_renvoi_porte_le_jeton_et_rend_le_lien_en_echec(self):
        self.assertEqual(self.client.post('/api/utilisateurs/u1/inviter/').status_code, 200)
        self.assertAuNomDeLaPersonne()
        self.hub = _reponse(409, AUCUN_COMPTE)
        r = self.client.post('/api/utilisateurs/u1/inviter/')
        self.assertEqual((r.status_code, r.data['manage_url']), (502, LIEN))

    def test_erreur_inattendue_sans_mot_de_passe_ni_detail(self):
        with mock.patch('api.views_users.envoyer_email', side_effect=ValueError('texte interne')), \
                self.assertLogs('api.views_users', level='ERROR') as journal:
            r = self.creer()
        self.assertEqual((r.status_code, r.data['invitation_envoyee']), (201, False))
        mot_de_passe = self.set_temporary_password.call_args.args[1]
        for texte in (r.content.decode(), '\n'.join(journal.output)):
            self.assertNotIn('texte interne', texte)
            self.assertNotIn(mot_de_passe, texte)


class FactureTest(_Base):
    def test_facture_envoyee_par_un_serveur_avec_son_compte(self):
        self.connecter('serveur')
        r = self.client.post(f'/api/commandes/{self.commande().pk}/facture/', {'email': 'c@x.fr'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertAuNomDeLaPersonne()
        self.assertEqual(self.envois[0]['json']['attachments'][0]['type'], 'application/pdf')

    def test_echec_rend_le_lien_et_garde_la_facture_non_envoyee(self):
        self.connecter('serveur')
        self.hub = _reponse(409, AUCUN_COMPTE)
        commande = self.commande()
        r = self.client.post(f'/api/commandes/{commande.pk}/facture/', {'email': 'c@x.fr'}, format='json')
        self.assertEqual((r.status_code, r.data['manage_url']), (502, LIEN))
        self.assertIsNone(Facture.objects.get(commande=commande).envoyee_at)

    def payer_en_public(self):
        TableRestaurant.objects.create(numero=7, token_qr='tok7', actif=True)
        plat = Plat.objects.create(nom='Tarte', prix_unitaire=Decimal('8.00'), actif=True)
        r = self.client.post('/api/public/commandes/', {'numero_table': 7}, format='json')
        self.client.credentials(HTTP_X_COMMANDE_JETON=r.data['jeton'])
        url = f"/api/public/commandes/{r.data['id']}"
        self.client.post(f'{url}/lignes/', {'plat': plat.pk, 'quantite': 1}, format='json')
        return self.client.post(f'{url}/payer/', {'methode': 'espèces', 'email': 'c@x.fr'}, format='json')

    def test_commande_publique_sans_jeton_de_personne(self):
        # Même depuis le navigateur d'une personne connectée : la page est publique.
        self.connecter()
        self.assertEqual(self.payer_en_public().status_code, 201)
        self.assertEqual(len(self.envois), 1)
        self.assertNotIn('X-Lab-User-Token', self.envois[0]['headers'])

    def test_commande_publique_payee_malgre_l_email_en_echec(self):
        self.hub = _reponse(409, AUCUN_COMPTE)
        with self.assertLogs('api.invoices', level='ERROR'):
            r = self.payer_en_public()
        self.assertEqual(r.status_code, 201)
        self.assertNotIn('manage_url', r.data)
        self.assertEqual(Paiement.objects.count(), 1)
        self.assertIsNone(Facture.objects.get().envoyee_at)


class CommandeTestEmailTest(_Base):
    def test_envoi_puis_echec_avec_le_lien(self):
        sortie = StringIO()
        call_command('test_email', 'dest@x.fr', stdout=sortie)
        self.assertIn('Email envoyé à dest@x.fr', sortie.getvalue())
        self.assertNotIn('X-Lab-User-Token', self.envois[0]['headers'])
        self.hub = _reponse(409, AUCUN_COMPTE)
        with self.assertRaisesMessage(CommandError, LIEN):
            call_command('test_email', 'dest@x.fr', stdout=sortie)


class ReglagesTest(SimpleTestCase):
    """`config/settings.py` relu avec d'autres variables d'environnement."""

    def lire(self, **env):
        with mock.patch.dict(os.environ, env):
            return runpy.run_path(str(Path(settings.BASE_DIR) / 'config' / 'settings.py'))

    def test_nom_du_restaurant_lisible_par_le_destinataire(self):
        for nom, attendu in (('Chez Léa, "le" bistrot', 'Chez Léa, "le" bistrot'), ('', 'Restauration')):
            with self.subTest(nom), mock.patch('api.lab_mail._service_token', return_value='t'), \
                    mock.patch('api.lab_mail.requests.post',
                               return_value=_reponse(200, {'sent': True, 'refused': []})) as post, \
                    override_settings(EMAIL_BACKEND='api.lab_mail.LabMailBackend',
                                      DEFAULT_FROM_EMAIL=self.lire(RESTO_NOM=nom)['DEFAULT_FROM_EMAIL']):
                send_mail('S', 'T', None, ['a@x.fr'])
                self.assertEqual(post.call_args.kwargs['json']['from_name'], attendu)

    def test_transport(self):
        console = 'django.core.mail.backends.console.EmailBackend'
        for env, attendu in (({'LAB_MAIL_MODE': ''}, 'api.lab_mail.LabMailBackend'),
                             ({'LAB_MAIL_MODE': 'journal'}, console)):
            with self.subTest(env):
                self.assertEqual(self.lire(LAB_AI_SERVICE_CLIENT_ID='x-admin', **env)['EMAIL_BACKEND'], attendu)
        self.assertEqual(self.lire(LAB_AI_SERVICE_CLIENT_ID='', LAB_MAIL_MODE='')['EMAIL_BACKEND'], console)

    def test_aucun_reglage_smtp(self):
        reglages = self.lire(EMAIL_HOST='smtp.exemple.org', EMAIL_HOST_PASSWORD='x')
        self.assertEqual({c for c in reglages if c.startswith('EMAIL_')}, {'EMAIL_BACKEND'})


class AncienneTableTest(TestCase):
    def test_modele_retire_table_gardee(self):
        self.assertNotIn('configurationemail', apps.all_models['api'])
        self.assertIn('configuration_email', connection.introspection.table_names())
