"""Lot 5 — caisse : inaltérabilité, annulation par écriture inverse, journal chaîné."""
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from .authentication import KeycloakUser
from .models import (
    CanalCommande, Commande, ConfigurationStripe, EcritureCaisse, LigneCommande,
    Paiement, Plat, StatutCommande, StatutPaiement, TableRestaurant,
)
from . import caisse, constants


def _staff(role, nom=None):
    nom = nom or role
    return KeycloakUser({'email': f'{nom}@resto.fr', 'preferred_username': nom, 'groups': [role]})


class _Base(APITestCase):

    def setUp(self):
        cache.clear()
        self.canal, _ = CanalCommande.objects.get_or_create(
            nom=constants.CANAL_SUR_PLACE, defaults={'description': 'x'})
        self.statut_cmd, _ = StatutCommande.objects.get_or_create(
            nom=constants.STATUT_CMD_EN_ATTENTE, defaults={'description': 'x'})
        self.plat = Plat.objects.create(nom='Burger', prix_unitaire=Decimal('11.00'),
                                        taux_tva=Decimal('10'), actif=True)

    def _commande(self, quantite=2, prix='11.00'):
        c = Commande.objects.create(numero_table=1, canal=self.canal, statut=self.statut_cmd)
        LigneCommande.objects.create(commande=c, plat=self.plat, quantite=quantite,
                                     prix_unitaire_snapshot=Decimal(prix))
        return c

    def _encaisser(self, commande, role='serveur', methode='espèces'):
        self.client.force_authenticate(user=_staff(role))
        r = self.client.post(f'/api/commandes/{commande.pk}/confirmer-paiement/',
                             {'methode': methode}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.content)
        return Paiement.objects.get(commande=commande)


class CaisseInalterableTest(_Base):

    def setUp(self):
        super().setUp()
        self.commande = self._commande()
        self.paiement = self._encaisser(self.commande)
        self.ligne = self.commande.lignes_commande.first()
        self.client.force_authenticate(user=_staff('manager'))

    def _etat(self):
        p = Paiement.objects.get(pk=self.paiement.pk)
        return (p.montant, p.methode, p.statut_id, Commande.objects.filter(pk=self.commande.pk).count(),
                list(self.commande.lignes_commande.values_list('pk', 'quantite', 'prix_unitaire_snapshot')))

    def test_paiement_en_lecture_seule(self):
        avant = self._etat()
        url = f'/api/paiements/{self.paiement.pk}/'
        for verbe in ('put', 'patch', 'delete'):
            r = getattr(self.client, verbe)(url, {'montant': '1.00'}, format='json')
            self.assertIn(r.status_code, (status.HTTP_405_METHOD_NOT_ALLOWED, status.HTTP_409_CONFLICT), verbe)
        r = self.client.post('/api/paiements/', {'commande': self.commande.pk, 'montant': '1.00',
                                                 'methode': 'espèces', 'statut': self.paiement.statut_id},
                             format='json')
        self.assertEqual(r.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        self.assertEqual(self._etat(), avant)

    def test_commande_close_refuse_modification_et_suppression(self):
        avant = self._etat()
        url = f'/api/commandes/{self.commande.pk}/'
        r = self.client.put(url, {'canal': self.canal.pk, 'statut': self.statut_cmd.pk,
                                  'numero_table': 9}, format='json')
        self.assertEqual(r.status_code, status.HTTP_409_CONFLICT)
        r = self.client.patch(url, {'numero_table': 9}, format='json')
        self.assertEqual(r.status_code, status.HTTP_409_CONFLICT)
        r = self.client.delete(url)
        self.assertEqual(r.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(self._etat(), avant)
        self.assertEqual(Commande.objects.get(pk=self.commande.pk).numero_table, 1)

    def test_lignes_d_une_commande_close(self):
        avant = self._etat()
        r = self.client.post(f'/api/commandes/{self.commande.pk}/lignes/',
                             {'plat': self.plat.pk, 'quantite': 5}, format='json')
        self.assertEqual(r.status_code, status.HTTP_409_CONFLICT)
        r = self.client.delete(f'/api/commandes/{self.commande.pk}/lignes/{self.ligne.pk}/')
        self.assertEqual(r.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(self._etat(), avant)

    def test_statut_de_service_reste_modifiable(self):
        prep, _ = StatutCommande.objects.get_or_create(
            nom=constants.STATUT_CMD_EN_PREPARATION, defaults={'description': 'x'})
        r = self.client.patch(f'/api/commandes/{self.commande.pk}/', {'statut': prep.pk}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.content)

    def test_commande_ouverte_reste_libre(self):
        c = self._commande()
        r = self.client.patch(f'/api/commandes/{c.pk}/', {'numero_table': 4}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        r = self.client.delete(f'/api/commandes/{c.pk}/')
        self.assertEqual(r.status_code, status.HTTP_204_NO_CONTENT)

    def test_journal_inalterable_par_l_orm(self):
        e = EcritureCaisse.objects.get()
        e.montant_ttc = Decimal('1.00')
        with self.assertRaises(PermissionError):
            e.save()
        with self.assertRaises(PermissionError):
            e.delete()
        with self.assertRaises(PermissionError):
            EcritureCaisse.objects.all().update(montant_ttc=0)
        with self.assertRaises(PermissionError):
            EcritureCaisse.objects.all().delete()


class CaisseQuantiteTest(_Base):
    """Rapport de sécurité du 2026-12-09 : une ligne de quantité négative rendait le total
    encaissé (et l'écriture de caisse) faux, voire négatif."""

    def test_ligne_de_quantite_negative_refusee_au_personnel(self):
        commande = Commande.objects.create(numero_table=1, canal=self.canal, statut=self.statut_cmd)
        self.client.force_authenticate(user=_staff('serveur'))
        for quantite in (0, -3):
            r = self.client.post(f'/api/commandes/{commande.pk}/lignes/',
                                 {'plat': self.plat.pk, 'quantite': quantite}, format='json')
            self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, quantite)
        self.assertFalse(commande.lignes_commande.exists())


class CommandePubliqueSansEmployeTest(_Base):
    """Rapport de sécurité du 2026-12-09 : le détail public d'une commande rendait
    l'identifiant de l'employé qui l'avait encaissée."""

    def test_detail_public_masque_l_employe(self):
        commande = self._commande()
        self._encaisser(commande, role='serveur')
        self.assertEqual(Paiement.objects.get(commande=commande).confirme_par, 'serveur')
        from .views_public import _nouveau_jeton
        jeton, empreinte = _nouveau_jeton()
        Commande.objects.filter(pk=commande.pk).update(jeton_public_empreinte=empreinte)
        r = APIClient().get(f'/api/public/commandes/{commande.pk}/', HTTP_X_COMMANDE_JETON=jeton)
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertEqual(r.data['paiement']['confirme_par'], '')
        self.assertTrue(r.data['encaissement']['close'])


class EnTeteNosniffTest(_Base):
    """Rapport de sécurité du 2026-12-09 : pas de SecurityMiddleware, donc pas de nosniff."""

    def test_reponse_api_porte_nosniff(self):
        r = APIClient().get('/api/public/commandes/0/')
        self.assertEqual(r.headers.get('X-Content-Type-Options'), 'nosniff')


class CaisseAnnulationTest(_Base):

    def setUp(self):
        super().setUp()
        self.commande = self._commande()
        self.paiement = self._encaisser(self.commande)
        self.origine = EcritureCaisse.objects.get()

    def _annuler(self, role='manager', motif='erreur de table'):
        self.client.force_authenticate(user=_staff(role, 'bob'))
        return self.client.post(f'/api/commandes/{self.commande.pk}/annuler/', {'motif': motif}, format='json')

    def test_ecriture_inverse_sans_toucher_l_original(self):
        r = self._annuler()
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        inverse = EcritureCaisse.objects.get(type=EcritureCaisse.TYPE_ANNULATION)
        self.assertEqual(inverse.montant_ttc, Decimal('-22.00'))
        self.assertEqual(inverse.montant_tva, -self.origine.montant_tva)
        self.assertEqual(inverse.ecriture_annulee_id, self.origine.pk)
        self.assertEqual(inverse.auteur, 'bob')
        self.assertEqual(inverse.motif, 'erreur de table')
        self.assertEqual(inverse.sequence, self.origine.sequence + 1)
        origine = EcritureCaisse.objects.get(pk=self.origine.pk)
        self.assertEqual((origine.montant_ttc, origine.empreinte),
                         (self.origine.montant_ttc, self.origine.empreinte))
        self.assertTrue(Paiement.objects.filter(pk=self.paiement.pk).exists())
        self.assertTrue(caisse.verifier_chaine()['ok'])
        detail = self.client.get(f'/api/commandes/{self.commande.pk}/').data['encaissement']
        self.assertEqual(detail, {'close': True, 'annule': True,
                                  'sequences': [self.origine.sequence, inverse.sequence]})

    def test_double_annulation_refusee(self):
        self.assertEqual(self._annuler().status_code, status.HTTP_201_CREATED)
        self.assertEqual(self._annuler().status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(EcritureCaisse.objects.count(), 2)

    def test_motif_obligatoire(self):
        self.assertEqual(self._annuler(motif='  ').status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(EcritureCaisse.objects.count(), 1)

    def test_non_manager_refuse(self):
        for role in ('serveur', 'cuisinier'):
            self.assertEqual(self._annuler(role=role).status_code, status.HTTP_403_FORBIDDEN, role)
        self.assertEqual(EcritureCaisse.objects.count(), 1)

    def test_commande_non_encaissee(self):
        self.commande = self._commande()
        self.assertEqual(self._annuler().status_code, status.HTTP_400_BAD_REQUEST)


def _evenement_stripe(commande_id, montant_centimes=2200, intent='pi_123'):
    session = SimpleNamespace(metadata=SimpleNamespace(commande_id=str(commande_id)),
                              amount_total=montant_centimes, payment_intent=intent)
    return SimpleNamespace(type='checkout.session.completed', data=SimpleNamespace(object=session))


class _StripeMixin:

    def _configurer_stripe(self):
        cfg = ConfigurationStripe.get()
        cfg.stripe_secret_key = 'sk_test_x'
        cfg.stripe_webhook_secret = 'whsec_x'
        cfg.save()

    def _webhook(self, commande):
        with mock.patch('api.views_stripe.stripe.Webhook.construct_event',
                        return_value=_evenement_stripe(commande.pk)):
            return APIClient().post('/api/stripe/webhook/', b'{}', content_type='application/json',
                                    HTTP_STRIPE_SIGNATURE='t=1,v1=x')


class CaisseChaineTest(_StripeMixin, _Base):

    def _trois_encaissements(self):
        """Sur place, libre-service (paiement public en attente puis confirmé), Stripe."""
        self._encaisser(self._commande())

        TableRestaurant.objects.create(numero=7, actif=True)
        anonyme = APIClient()
        r = anonyme.post('/api/public/commandes/', {'numero_table': 7}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        libre = Commande.objects.get(pk=r.data['id'])
        anonyme.credentials(HTTP_X_COMMANDE_JETON=r.data['jeton'])
        r = anonyme.post(f'/api/public/commandes/{libre.pk}/lignes/',
                             {'plat': self.plat.pk, 'quantite': 1}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        r = anonyme.post(f'/api/public/commandes/{libre.pk}/payer/', {'methode': 'espèces'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        self.assertEqual(EcritureCaisse.objects.count(), 1, 'un paiement en attente n\'est pas un encaissement')
        self._encaisser(libre)

        self._configurer_stripe()
        r = self._webhook(self._commande())
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.content)

    def test_chaque_encaissement_ajoute_une_ecriture_chainee(self):
        self._trois_encaissements()
        ecritures = list(EcritureCaisse.objects.order_by('sequence'))
        self.assertEqual([e.sequence for e in ecritures], [1, 2, 3])
        self.assertEqual([e.methode for e in ecritures], ['espèces', 'espèces', 'stripe'])
        self.assertEqual([e.montant_ttc for e in ecritures],
                         [Decimal('22.00'), Decimal('11.00'), Decimal('22.00')])
        self.assertEqual(ecritures[0].montant_tva, Decimal('2.00'))  # 22 × 10 / 110
        self.assertEqual(ecritures[0].empreinte_precedente, caisse.GENESE)
        for avant, apres in zip(ecritures, ecritures[1:]):
            self.assertEqual(apres.empreinte_precedente, avant.empreinte)
        self.assertEqual(caisse.verifier_chaine(), {'ok': True, 'nb_ecritures': 3, 'rupture': None})

        self.client.force_authenticate(user=_staff('manager'))
        r = self.client.get('/api/caisse/ecritures/verifier/')
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertTrue(r.data['ok'])
        self.client.force_authenticate(user=_staff('serveur'))
        self.assertEqual(self.client.get('/api/caisse/ecritures/verifier/').status_code,
                         status.HTTP_403_FORBIDDEN)

    def _sql(self, requete, *params):
        with connection.cursor() as cur:
            cur.execute(requete, params)

    def test_alteration_du_montant_detectee(self):
        self._trois_encaissements()
        self._sql('UPDATE ecriture_caisse SET montant_ttc = %s WHERE sequence = 2', '1.00')
        r = caisse.verifier_chaine()
        self.assertFalse(r['ok'])
        self.assertEqual(r['rupture']['sequence'], 2)
        self.assertIn('altéré', r['rupture']['raison'])

    def test_permutation_detectee(self):
        self._trois_encaissements()
        self._sql('UPDATE ecriture_caisse SET sequence = 99 WHERE sequence = 1')
        self._sql('UPDATE ecriture_caisse SET sequence = 1 WHERE sequence = 2')
        self._sql('UPDATE ecriture_caisse SET sequence = 2 WHERE sequence = 99')
        self.assertFalse(caisse.verifier_chaine()['ok'])

    def test_suppression_au_milieu_detectee(self):
        self._trois_encaissements()
        self._sql('DELETE FROM ecriture_caisse WHERE sequence = 2')
        r = caisse.verifier_chaine()
        self.assertFalse(r['ok'])
        self.assertIn('séquence 2 manquante', r['rupture']['raison'])

    def test_suppression_de_la_derniere_detectee(self):
        self._trois_encaissements()
        self._sql('DELETE FROM ecriture_caisse WHERE sequence = 3')
        r = caisse.verifier_chaine()
        self.assertFalse(r['ok'])
        self.assertIn('sans écriture', r['rupture']['raison'])

    def test_commande_de_gestion(self):
        self._trois_encaissements()
        out = StringIO()
        call_command('verifier_chaine_caisse', stdout=out)
        self.assertIn('3 écriture(s)', out.getvalue())
        self._sql('UPDATE ecriture_caisse SET auteur = %s WHERE sequence = 1', 'quelqu\'un')
        with self.assertRaises(SystemExit) as ctx:
            call_command('verifier_chaine_caisse', stdout=StringIO(), stderr=StringIO())
        self.assertEqual(ctx.exception.code, 1)


class StripeWebhookIdempotentTest(_StripeMixin, _Base):

    def test_deux_evenements_une_seule_ecriture(self):
        self._configurer_stripe()
        commande = self._commande()
        self.assertEqual(self._webhook(commande).status_code, status.HTTP_200_OK)
        paiement = Paiement.objects.get(commande=commande)
        self.assertEqual(self._webhook(commande).status_code, status.HTTP_200_OK)
        self.assertEqual(EcritureCaisse.objects.filter(commande=commande).count(), 1)
        p2 = Paiement.objects.get(commande=commande)
        self.assertEqual((p2.pk, p2.montant, p2.transaction_id),
                         (paiement.pk, paiement.montant, paiement.transaction_id))
        self.assertTrue(caisse.verifier_chaine()['ok'])

    def test_paiement_en_attente_puis_stripe(self):
        """Un paiement « en attente » (libre-service) réglé finalement par Stripe :
        il passe à payé et reçoit son écriture."""
        self._configurer_stripe()
        commande = self._commande()
        attente, _ = StatutPaiement.objects.get_or_create(
            nom=constants.STATUT_PAIEMENT_EN_ATTENTE, defaults={'description': 'x'})
        Paiement.objects.create(commande=commande, statut=attente, montant=Decimal('22.00'), methode='espèces')
        self.assertEqual(self._webhook(commande).status_code, status.HTTP_200_OK)
        e = EcritureCaisse.objects.get(commande=commande)
        self.assertEqual(e.methode, 'stripe')
        self.assertTrue(caisse.verifier_chaine()['ok'])


from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class RepriseJournalCaisseTest(TransactionTestCase):
    """Migration 0027 : les paiements déjà payés reçoivent une écriture de reprise
    chaînée ; les paiements en attente n'en reçoivent pas ; rejouable."""

    avant = [('api', '0026_journal_caisse')]
    apres = [('api', '0027_reprise_journal_caisse')]

    def tearDown(self):
        MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())

    def test_reprise(self):
        ex = MigrationExecutor(connection)
        ex.migrate(self.avant)
        apps = ex.loader.project_state(self.avant).apps
        Canal = apps.get_model('api', 'CanalCommande')
        StatutC = apps.get_model('api', 'StatutCommande')
        StatutP = apps.get_model('api', 'StatutPaiement')
        PlatH = apps.get_model('api', 'Plat')
        CommandeH = apps.get_model('api', 'Commande')
        LigneH = apps.get_model('api', 'LigneCommande')
        PaiementH = apps.get_model('api', 'Paiement')
        canal = Canal.objects.create(nom='sur_place_r', description='x')
        sc = StatutC.objects.create(nom='en_attente_r', description='x')
        paye, _ = StatutP.objects.get_or_create(nom='paye', defaults={'description': 'x'})
        attente, _ = StatutP.objects.get_or_create(nom='en_attente', defaults={'description': 'x'})
        plat = PlatH.objects.create(nom='Soupe', prix_unitaire=Decimal('5.50'), taux_tva=Decimal('10'))
        paye_accent, _ = StatutP.objects.get_or_create(nom='payé', defaults={'description': 'x'})
        payees = []
        for i, st in enumerate([paye, attente, paye_accent, paye]):
            c = CommandeH.objects.create(canal=canal, statut=sc, numero_table=i)
            LigneH.objects.create(commande=c, plat=plat, quantite=2, prix_unitaire_snapshot=Decimal('5.50'))
            PaiementH.objects.create(commande=c, statut=st, montant=Decimal('11.00'), methode='espèces')
            if st in (paye, paye_accent):
                payees.append(c.pk)

        ex = MigrationExecutor(connection)
        ex.migrate(self.apres)
        self.assertEqual(sorted(EcritureCaisse.objects.values_list('commande_id', flat=True)), payees)
        self.assertEqual(list(EcritureCaisse.objects.values_list('sequence', flat=True)), [1, 2, 3])
        self.assertTrue(all(e.auteur == 'reprise' for e in EcritureCaisse.objects.all()))
        self.assertEqual(caisse.verifier_chaine(), {'ok': True, 'nb_ecritures': 3, 'rupture': None})

        # Rejouable : revenir avant 0027 ne vide rien (noop) et la rejouer n'ajoute rien.
        ex = MigrationExecutor(connection)
        ex.migrate(self.avant)
        ex = MigrationExecutor(connection)
        ex.migrate(self.apres)
        self.assertEqual(EcritureCaisse.objects.count(), 3)

    def test_normalisation_du_statut_paye(self):
        ex = MigrationExecutor(connection)
        ex.migrate(self.apres)
        apps = ex.loader.project_state(self.apres).apps
        StatutP = apps.get_model('api', 'StatutPaiement')
        canal = apps.get_model('api', 'CanalCommande').objects.create(nom='c_n', description='x')
        sc = apps.get_model('api', 'StatutCommande').objects.create(nom='s_n', description='x')
        CommandeH = apps.get_model('api', 'Commande')
        PaiementH = apps.get_model('api', 'Paiement')
        accent, _ = StatutP.objects.get_or_create(nom='payé', defaults={'description': 'x'})
        c = CommandeH.objects.create(canal=canal, statut=sc)
        p = PaiementH.objects.create(commande=c, statut=accent, montant=Decimal('5.00'), methode='espèces')

        ex = MigrationExecutor(connection)
        ex.migrate([('api', '0028_normaliser_statut_paye')])
        paiement = Paiement.objects.get(pk=p.pk)
        self.assertEqual(paiement.statut.nom, 'paye')
        self.assertEqual(paiement.montant, Decimal('5.00'))
        self.assertFalse(StatutPaiement.objects.filter(nom='payé').exists())
