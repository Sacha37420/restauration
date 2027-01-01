"""Jeton des commandes publiques — constat critique du chantier « modal-ia » (D9).

Avant : `/api/public/commandes/<id>/…` agissait sur n'importe quelle commande désignée
par son id séquentiel. Désormais la création rend un jeton (une seule fois), que la page
/commander présente dans l'en-tête `X-Commande-Jeton` ; sans lui — id seul, mauvais
jeton, jeton d'une autre commande, commande sans jeton — la réponse est 404 et rien ne
change. Le parcours « commander » complet passe avec le jeton.
"""
from decimal import Decimal

from django.core.cache import cache
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from . import constants
from .models import (
    CanalCommande, Commande, LigneCommande, Paiement, Plat, StatutCommande, TableRestaurant,
)
from .views_public import _empreinte


class JetonCommandePubliqueTest(APITestCase):

    def setUp(self):
        cache.clear()
        TableRestaurant.objects.create(numero=3, token_qr='tok3', actif=True)
        TableRestaurant.objects.create(numero=4, token_qr='tok4', actif=True)
        self.plat = Plat.objects.create(nom='Pizza', prix_unitaire=Decimal('12.00'), actif=True)

    def _creer(self, table=3):
        r = APIClient().post('/api/public/commandes/', {'numero_table': table}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        return r.data['id'], r.data['jeton']

    def _client(self, jeton=None):
        c = APIClient()
        if jeton is not None:
            c.credentials(HTTP_X_COMMANDE_JETON=jeton)
        return c

    def _toutes_les_routes(self, c, cid, ligne_id):
        return {
            'détail': lambda: c.get(f'/api/public/commandes/{cid}/'),
            'ajout': lambda: c.post(f'/api/public/commandes/{cid}/lignes/',
                                    {'plat': self.plat.id, 'quantite': 1}, format='json'),
            'retrait': lambda: c.delete(f'/api/public/commandes/{cid}/lignes/{ligne_id}/'),
            'payer': lambda: c.post(f'/api/public/commandes/{cid}/payer/',
                                    {'methode': 'espèces'}, format='json'),
            'stripe': lambda: c.post(f'/api/public/commandes/{cid}/stripe-checkout/', {}, format='json'),
        }

    def test_jeton_non_devinable_rendu_a_la_creation_seulement(self):
        cid, jeton = self._creer()
        self.assertGreaterEqual(len(jeton), 43)          # token_urlsafe(32) : 256 bits
        commande = Commande.objects.get(pk=cid)
        # Seule l'empreinte est gardée, jamais le jeton.
        self.assertEqual(commande.jeton_public_empreinte, _empreinte(jeton))
        self.assertNotEqual(commande.jeton_public_empreinte, jeton)
        autre_id, autre = self._creer()
        self.assertNotEqual(jeton, autre)
        # Le détail ne le rend plus.
        r = self._client(jeton).get(f'/api/public/commandes/{cid}/')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('jeton', r.data)
        self.assertNotIn('jeton_public_empreinte', r.data)
        self.assertNotIn(jeton, r.content.decode())

    def test_id_seul_mauvais_jeton_ou_jeton_d_une_autre_commande_refuses(self):
        cid, jeton = self._creer(3)
        autre_id, autre_jeton = self._creer(4)
        ligne = LigneCommande.objects.create(commande_id=cid, plat=self.plat, quantite=2,
                                             prix_unitaire_snapshot=Decimal('12.00'))
        intrus = {
            'id seul': self._client(),
            'jeton vide': self._client(''),
            'mauvais jeton': self._client('x' * 43),
            'jeton trop long': self._client(jeton + 'x' * 200),
            'jeton d’une autre commande': self._client(autre_jeton),
            'empreinte présentée comme jeton': self._client(_empreinte(jeton)),
        }
        for nom, c in intrus.items():
            for route, appel in self._toutes_les_routes(c, cid, ligne.id).items():
                with self.subTest(intrus=nom, route=route):
                    cache.clear()
                    r = appel()
                    self.assertEqual(r.status_code, status.HTTP_404_NOT_FOUND, r.content)
                    self.assertNotIn('Pizza', r.content.decode())
        # Rien n'a changé.
        self.assertEqual(list(LigneCommande.objects.filter(commande_id=cid)), [ligne])
        self.assertFalse(Paiement.objects.exists())
        self.assertEqual(Commande.objects.get(pk=cid).statut.nom, constants.STATUT_CMD_EN_ATTENTE)

    def test_le_jeton_dans_l_url_ne_compte_pas(self):
        cid, jeton = self._creer()
        r = APIClient().get(f'/api/public/commandes/{cid}/?jeton={jeton}')
        self.assertEqual(r.status_code, status.HTTP_404_NOT_FOUND)

    def test_commande_sans_jeton_plus_accessible_publiquement(self):
        """Commande du personnel, ou publique créée avant le jeton : NULL ⇒ refusée."""
        canal, _ = CanalCommande.objects.get_or_create(nom=constants.CANAL_SUR_PLACE,
                                                       defaults={'description': 'x'})
        statut, _ = StatutCommande.objects.get_or_create(nom=constants.STATUT_CMD_EN_ATTENTE,
                                                         defaults={'description': 'x'})
        ancienne = Commande.objects.create(numero_table=3, canal=canal, statut=statut)
        self.assertIsNone(ancienne.jeton_public_empreinte)
        for c in (self._client(), self._client(''), self._client('nimporte')):
            for route, appel in self._toutes_les_routes(c, ancienne.pk, 0).items():
                with self.subTest(route=route):
                    cache.clear()
                    self.assertEqual(appel().status_code, status.HTTP_404_NOT_FOUND)

    def test_commande_inexistante_meme_reponse(self):
        _, jeton = self._creer()
        r = self._client(jeton).get('/api/public/commandes/999999/')
        self.assertEqual(r.status_code, status.HTTP_404_NOT_FOUND)

    def test_parcours_commander_complet_avec_le_jeton(self):
        cid, jeton = self._creer()
        c = self._client(jeton)
        r = c.post(f'/api/public/commandes/{cid}/lignes/', {'plat': self.plat.id, 'quantite': 2},
                   format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        r = c.post(f'/api/public/commandes/{cid}/lignes/', {'plat': self.plat.id, 'quantite': 1},
                   format='json')
        ligne_en_trop = LigneCommande.objects.filter(commande_id=cid, quantite=1).get()
        r = c.delete(f'/api/public/commandes/{cid}/lignes/{ligne_en_trop.id}/')
        self.assertEqual(r.status_code, status.HTTP_204_NO_CONTENT)
        r = c.get(f'/api/public/commandes/{cid}/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.data['lignes_commande']), 1)
        # Paiement en ligne indisponible (Stripe non configuré) : 503, pas 404.
        r = c.post(f'/api/public/commandes/{cid}/stripe-checkout/', {}, format='json')
        self.assertEqual(r.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        r = c.post(f'/api/public/commandes/{cid}/payer/', {'methode': 'espèces'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        self.assertEqual(Paiement.objects.get(commande_id=cid).montant, Decimal('24.00'))
        r = c.get(f'/api/public/commandes/{cid}/')
        self.assertEqual(r.status_code, 200)
        self.assertIsNotNone(r.data['paiement'])

    def test_le_personnel_ne_voit_pas_l_empreinte(self):
        cid, _ = self._creer()
        from .serializers import CommandeDetailSerializer, CommandeSerializer
        for s in (CommandeSerializer, CommandeDetailSerializer):
            self.assertNotIn('jeton_public_empreinte', s(Commande.objects.get(pk=cid)).data)

    def test_plat_inactif_refuse_sur_la_page_publique(self):
        # Rapport de sécurité du 2026-12-30 : la carte publique ne montre que les plats
        # actifs, la route d'ajout acceptait pourtant n'importe quel id de plat.
        retire = Plat.objects.create(nom='Ancien', prix_unitaire=Decimal('1.00'), actif=False)
        cid, jeton = self._creer()
        r = self._client(jeton).post(f'/api/public/commandes/{cid}/lignes/',
                                     {'plat': retire.id, 'quantite': 1}, format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(LigneCommande.objects.filter(commande_id=cid).exists())
