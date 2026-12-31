"""Relecture métier du 2026-12-24 : invariants de caisse, de ventes et de saisie."""
from datetime import date, datetime, timedelta, timezone as tz
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from rest_framework import status
from rest_framework.test import APITestCase

from .authentication import KeycloakUser
from .models import (
    CanalCommande, CategoriePlat, Commande, Employe, Evenement, Ingredient, LigneCommande,
    LigneRecette, MouvementStock, Paiement, PlageTravail, Plat, Recette, SousCategoriePlat,
    StatutCommande, StatutPaiement, Unite, VenteAgregee,
)
from . import caisse, constants, ventes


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
        cat = CategoriePlat.objects.create(nom='Plats')
        self.sc = SousCategoriePlat.objects.create(categorie=cat, nom='Chauds')
        self.plat = Plat.objects.create(nom='Burger', prix_unitaire=Decimal('11.00'),
                                        taux_tva=Decimal('10'), sous_categorie=self.sc, actif=True)

    def _commande(self, quantite=2, created_at=None):
        c = Commande.objects.create(numero_table=1, canal=self.canal, statut=self.statut_cmd,
                                    created_at=created_at or datetime.now(tz.utc))
        LigneCommande.objects.create(commande=c, plat=self.plat, quantite=quantite,
                                     prix_unitaire_snapshot=self.plat.prix_unitaire)
        return c


class VentesSansEncaissementAnnuleTest(_Base):
    """Une commande dont l'encaissement a reçu son écriture inverse n'est plus une vente."""

    def _encaisser(self, commande):
        statut_paye, _ = StatutPaiement.objects.get_or_create(
            nom=constants.STATUT_PAIEMENT_PAYE, defaults={'description': 'x'})
        paiement = Paiement.objects.create(commande=commande, statut=statut_paye,
                                           montant=Decimal('22.00'), methode='espèces')
        caisse.enregistrer_encaissement(paiement, 'serveur')
        return paiement

    def test_encaissement_annule_exclu_des_ventes(self):
        quand = datetime(2026, 6, 15, 12, tzinfo=tz.utc)
        gardee = self._commande(created_at=quand)
        annulee = self._commande(created_at=quand)
        self._encaisser(gardee)
        self._encaisser(annulee)
        caisse.annuler_encaissement(annulee, 'manager', 'erreur de saisie')

        ventes.recalculer_depuis_commandes(2026, 6)

        globale = VenteAgregee.objects.get(source='commandes', categorie__isnull=True)
        self.assertEqual(globale.montant_ttc, Decimal('22.00'))
        self.assertEqual(globale.quantite, 2)


class LignesCommandeEnAttenteDeReglementTest(_Base):
    """Le montant d'un paiement en attente est figé : les lignes ne bougent plus."""

    def setUp(self):
        super().setUp()
        self.commande = self._commande()
        attente, _ = StatutPaiement.objects.get_or_create(
            nom=constants.STATUT_PAIEMENT_EN_ATTENTE, defaults={'description': 'x'})
        Paiement.objects.create(commande=self.commande, statut=attente,
                                montant=Decimal('22.00'), methode='espèces')
        self.client.force_authenticate(user=_staff('serveur'))

    def test_ajout_et_retrait_refuses(self):
        ligne = self.commande.lignes_commande.get()
        r = self.client.post(f'/api/commandes/{self.commande.pk}/lignes/',
                             {'plat': self.plat.pk, 'quantite': 1}, format='json')
        self.assertEqual(r.status_code, status.HTTP_409_CONFLICT)
        r = self.client.delete(f'/api/commandes/{self.commande.pk}/lignes/{ligne.pk}/')
        self.assertEqual(r.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(list(self.commande.lignes_commande.values_list('pk', flat=True)), [ligne.pk])

    def test_encaissement_au_montant_des_lignes(self):
        r = self.client.post(f'/api/commandes/{self.commande.pk}/confirmer-paiement/',
                             {'methode': 'espèces'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.content)
        self.assertEqual(caisse.verifier_chaine()['ok'], True)
        ecriture = self.commande.ecritures_caisse.get()
        total_lignes = sum(Decimal(l['total_ttc']) for l in ecriture.lignes)
        self.assertEqual(ecriture.montant_ttc, total_lignes)

    def test_commande_sans_paiement_reste_modifiable(self):
        autre = self._commande()
        r = self.client.post(f'/api/commandes/{autre.pk}/lignes/',
                             {'plat': self.plat.pk, 'quantite': 1}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)


class LigneRecetteTest(_Base):

    def setUp(self):
        super().setUp()
        unite, _ = Unite.objects.get_or_create(nom='kg')
        self.ingredient = Ingredient.objects.create(nom='Farine', unite=unite)
        self.recette = Recette.objects.create(nom='Pâte', instructions_html='', temps_preparation=10,
                                              nb_portions=4)
        self.url = f'/api/recettes/{self.recette.pk}/lignes/'
        self.client.force_authenticate(user=_staff('cuisinier'))

    def test_doublon_refuse_sans_erreur_500(self):
        r = self.client.post(self.url, {'ingredient': self.ingredient.pk, 'quantite': '0.5'},
                             format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        r = self.client.post(self.url, {'ingredient': self.ingredient.pk, 'quantite': '0.2'},
                             format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('ingredient', r.data)
        self.assertEqual(LigneRecette.objects.get(recette=self.recette).quantite, Decimal('0.500'))

    def test_quantite_nulle_ou_negative_refusee(self):
        for quantite in ('0', '-1'):
            r = self.client.post(self.url, {'ingredient': self.ingredient.pk, 'quantite': quantite},
                                 format='json')
            self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, quantite)
        self.assertFalse(LigneRecette.objects.filter(recette=self.recette).exists())


class PlatBornesTest(_Base):

    def setUp(self):
        super().setUp()
        self.client.force_authenticate(user=_staff('manager'))

    def test_prix_negatif_refuse(self):
        r = self.client.post('/api/plats/', {'nom': 'Soupe', 'prix_unitaire': '-1.00',
                                             'taux_tva': '10'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('prix_unitaire', r.data)
        r = self.client.patch(f'/api/plats/{self.plat.pk}/', {'prix_unitaire': '-5'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.plat.refresh_from_db()
        self.assertEqual(self.plat.prix_unitaire, Decimal('11.00'))

    def test_taux_tva_hors_pourcentage_refuse(self):
        for taux in ('-5', '150'):
            r = self.client.patch(f'/api/plats/{self.plat.pk}/', {'taux_tva': taux}, format='json')
            self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, taux)
        r = self.client.patch(f'/api/plats/{self.plat.pk}/', {'taux_tva': '5.5'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.content)


class MouvementStockBornesTest(_Base):

    def setUp(self):
        super().setUp()
        unite, _ = Unite.objects.get_or_create(nom='kg')
        self.ingredient = Ingredient.objects.create(nom='Sucre', quantite_stock=Decimal('10'),
                                                    unite=unite)
        self.client.force_authenticate(user=_staff('cuisinier'))

    def _poster(self, type_, quantite):
        return self.client.post('/api/mouvements-stock/', {
            'ingredient': self.ingredient.pk, 'type': type_, 'quantite': quantite}, format='json')

    def test_entree_ou_sortie_non_positive_refusee(self):
        for type_, quantite in (('entree', '-5'), ('entree', '0'), ('sortie', '-2'), ('sortie', '0')):
            r = self._poster(type_, quantite)
            self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, (type_, quantite))
        self.ingredient.refresh_from_db()
        self.assertEqual(self.ingredient.quantite_stock, Decimal('10.000'))
        self.assertFalse(MouvementStock.objects.exists())

    def test_ajustement_negatif_refuse_ajustement_a_zero_accepte(self):
        self.assertEqual(self._poster('ajustement', '-1').status_code, status.HTTP_400_BAD_REQUEST)
        r = self._poster('ajustement', '0')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        self.ingredient.refresh_from_db()
        self.assertEqual(self.ingredient.quantite_stock, Decimal('0.000'))

    def test_sortie_positive_acceptee(self):
        r = self._poster('sortie', '4')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        self.ingredient.refresh_from_db()
        self.assertEqual(self.ingredient.quantite_stock, Decimal('6.000'))


class PlageTravailBornesTest(_Base):

    def setUp(self):
        super().setUp()
        user = User.objects.create(username='equipier')
        self.employe = Employe.objects.create(user=user, role='serveur')
        self.debut = datetime(2026, 7, 1, 10, tzinfo=tz.utc)
        self.client.force_authenticate(user=_staff('manager'))

    def test_fin_avant_debut_refusee(self):
        for fin in (self.debut, self.debut - timedelta(hours=2)):
            r = self.client.post('/api/plages-travail/', {
                'employe': self.employe.pk, 'debut': self.debut.isoformat(),
                'fin': fin.isoformat()}, format='json')
            self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, fin)
            self.assertIn('fin', r.data)
        self.assertFalse(PlageTravail.objects.exists())

    def test_modification_partielle_controlee(self):
        plage = PlageTravail.objects.create(employe=self.employe, debut=self.debut,
                                            fin=self.debut + timedelta(hours=4))
        r = self.client.patch(f'/api/plages-travail/{plage.pk}/', {
            'fin': (self.debut - timedelta(hours=1)).isoformat()}, format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        r = self.client.patch(f'/api/plages-travail/{plage.pk}/', {
            'fin': (self.debut + timedelta(hours=6)).isoformat()}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.content)


class EvenementBornesTest(_Base):

    def setUp(self):
        super().setUp()
        self.client.force_authenticate(user=_staff('manager'))

    def test_fin_avant_debut_refusee(self):
        r = self.client.post('/api/analyse/evenements/', {
            'ville': 'Tours', 'titre': 'Festival', 'date_debut': '2026-07-10',
            'date_fin': '2026-07-09'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('date_fin', r.data)
        self.assertFalse(Evenement.objects.exists())

    def test_evenement_d_un_jour_accepte(self):
        r = self.client.post('/api/analyse/evenements/', {
            'ville': 'Tours', 'titre': 'Marché', 'date_debut': '2026-07-10',
            'date_fin': '2026-07-10'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        self.assertEqual(Evenement.objects.get().date_fin, date(2026, 7, 10))


class CoutMatiereUniteTest(_Base):
    """Le prix d'un article n'est comparable que s'il est exprimé dans l'unité de l'ingrédient."""

    def setUp(self):
        super().setUp()
        from .models import ArticleFournisseur, Fournisseur, PrixArticle
        self.g, _ = Unite.objects.get_or_create(nom='g')
        self.kg, _ = Unite.objects.get_or_create(nom='kg')
        self.ingredient = Ingredient.objects.create(nom='Tomate', unite=self.g)
        fournisseur = Fournisseur.objects.create(nom='Grossiste')

        def article(unite, contenu, prix):
            a = ArticleFournisseur.objects.create(
                fournisseur=fournisseur, ingredient=self.ingredient, libelle='Tomate',
                unite=unite, quantite_conditionnement=Decimal(contenu))
            PrixArticle.objects.create(article=a, quantite_min=1, prix_ht=Decimal(prix))
            return a
        self.article = article

    def test_article_d_une_autre_unite_ignore(self):
        # Carton de 5 kg à 10 € : 2 €/kg, soit 0,002 €/g — mais « 2 » s'il était pris pour des g.
        self.article(self.kg, '5', '10.00')
        self.assertIsNone(self.ingredient.meilleur_prix_unitaire)
        recette = Recette.objects.create(nom='Sauce', instructions_html='', temps_preparation=5,
                                         nb_portions=2)
        LigneRecette.objects.create(recette=recette, ingredient=self.ingredient,
                                    quantite=Decimal('500'))
        self.assertIsNone(recette.cout_matiere)

    def test_article_de_la_meme_unite_retenu(self):
        self.article(self.kg, '5', '0.01')          # 0,002 « par unité » : moins cher en apparence, mais au kg
        self.article(self.g, '5000', '12.50')       # 0,0025 €/g
        self.assertEqual(self.ingredient.meilleur_prix_unitaire, Decimal('0.0025'))


class StripeSurCommandeDejaRegleeTest(_Base):
    """Une commande encaissée n'ouvre plus de paiement par carte : le webhook l'ignorerait
    (commande déjà payée) et la carte serait débitée sans écriture de caisse."""

    def setUp(self):
        super().setUp()
        from unittest import mock
        from .models import ConfigurationStripe, TableRestaurant
        from rest_framework.test import APIClient
        cfg = ConfigurationStripe.get()
        cfg.stripe_secret_key = 'sk_test_x'
        cfg.save()
        TableRestaurant.objects.create(numero=5, token_qr='t5', actif=True)
        self.anonyme = APIClient()
        r = self.anonyme.post('/api/public/commandes/', {'numero_table': 5}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        self.commande = Commande.objects.get(pk=r.data['id'])
        self.anonyme.credentials(HTTP_X_COMMANDE_JETON=r.data['jeton'])
        r = self.anonyme.post(f'/api/public/commandes/{self.commande.pk}/lignes/',
                              {'plat': self.plat.pk, 'quantite': 1}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        self.client.force_authenticate(user=_staff('serveur'))
        r = self.client.post(f'/api/commandes/{self.commande.pk}/confirmer-paiement/',
                             {'methode': 'espèces'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.content)
        self.session = mock.patch('stripe.checkout.Session.create')
        self.create = self.session.start()
        self.create.return_value = type('Session', (), {'url': 'https://checkout.example/s'})()
        self.addCleanup(self.session.stop)

    def test_page_publique_refuse(self):
        r = self.anonyme.post(f'/api/public/commandes/{self.commande.pk}/stripe-checkout/', {},
                              format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.create.assert_not_called()

    def test_personnel_refuse(self):
        r = self.client.post('/api/stripe/checkout/', {'commande_id': self.commande.pk},
                             format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.create.assert_not_called()

    def test_commande_non_reglee_ouvre_le_paiement(self):
        autre = self._commande()
        r = self.client.post('/api/stripe/checkout/', {'commande_id': autre.pk}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.content)
        self.create.assert_called_once()


class MessagesSansDetailTechniqueTest(_Base):
    """Les réponses ne recopient pas le texte d'une exception (serveur d'envoi, Stripe…)."""

    def test_envoi_de_facture_en_echec_message_fixe(self):
        from unittest import mock
        commande = self._commande()
        self.client.force_authenticate(user=_staff('serveur'))
        with mock.patch('api.invoices.envoyer_facture',
                        side_effect=Exception('smtp.interne:587 535 identifiants refusés')):
            r = self.client.post(f'/api/commandes/{commande.pk}/facture/',
                                 {'email': 'client@example.org'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertNotIn('smtp.interne', r.data['detail'])
        self.assertNotIn('identifiants', r.data['detail'])

    def test_webhook_stripe_erreur_inattendue_message_fixe(self):
        from unittest import mock
        from rest_framework.test import APIClient
        from .models import ConfigurationStripe
        cfg = ConfigurationStripe.get()
        cfg.stripe_secret_key = 'sk_test_x'
        cfg.stripe_webhook_secret = 'whsec_x'
        cfg.save()
        with mock.patch('api.views_stripe.stripe.Webhook.construct_event',
                        side_effect=RuntimeError('détail interne de la bibliothèque')):
            r = APIClient().post('/api/stripe/webhook/', b'{}', content_type='application/json',
                                 HTTP_STRIPE_SIGNATURE='t=1,v1=x')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertNotIn('interne', r.data['detail'])


class EnregistrerGenereeBornesTest(_Base):
    """Une recette générée vient d'un texte libre : refus (400) plutôt qu'une erreur 500."""

    def setUp(self):
        super().setUp()
        self.client.force_authenticate(user=_staff('manager'))

    def _enregistrer(self, **extra):
        payload = {'nom': 'Tarte', 'ingredients': [], **extra}
        return self.client.post('/api/recettes/enregistrer-generee/', payload, format='json')

    def test_temps_non_numerique_refuse(self):
        r = self._enregistrer(temps_preparation='une demi-heure')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Recette.objects.filter(nom='Tarte').exists())

    def test_temps_negatif_refuse(self):
        r = self._enregistrer(temps_preparation=-5)
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Recette.objects.filter(nom='Tarte').exists())

    def test_prix_negatif_refuse(self):
        r = self._enregistrer(plat={'creer': True, 'prix_unitaire': -3})
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Recette.objects.filter(nom='Tarte').exists())
        self.assertFalse(Plat.objects.filter(nom='Tarte').exists())

    def test_valeurs_valides_acceptees(self):
        r = self._enregistrer(temps_preparation='25',
                              plat={'creer': True, 'prix_unitaire': '9.5'})
        self.assertEqual(r.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Recette.objects.get(nom='Tarte').temps_preparation, 25)
        self.assertTrue(Plat.objects.get(nom='Tarte').actif)
