"""Robot fournisseur : volumes calculés, attente du modèle, unité préservée, couleurs."""
from decimal import Decimal
from unittest import mock

from django.test import SimpleTestCase, TestCase

from . import lab_ai, robot_fournisseur as robot
from .contenu import contenu
from .models import ArticleFournisseur, Fournisseur, Ingredient, SynchroCatalogue, Unite


class ContenuTest(SimpleTestCase):
    def test_lecture(self):
        cas = [
            ('Vin', '75cl', 'cL', '75'), ('Vin', '0,75l', 'cL', '75'), ('Vin', '1.5l', 'cL', '150'),
            ('Coffret 3 bouteilles brut', '2,25L', 'cL', '225'), ('Cubi', '5L', 'L', '5'),
            ('Bière', '12x33cl', 'cL', '396'), ('Bière', '33 cl x 6', 'cL', '198'),
            ('Tomate', 'Carton 5 kg', 'g', '5000'), ('Beurre doux 250 g', '', 'kg', '0.25'),
            ('Vin rouge 2019 13,5% 75cl', '', 'cL', '75'), ('Vin', '18.75cl', 'cL', '18.75'),
        ]
        for libelle, cond, unite, attendu in cas:
            with self.subTest(libelle=libelle, cond=cond):
                self.assertEqual(contenu(libelle, cond, unite), Decimal(attendu))

    def test_doute_aucune_quantite(self):
        cas = [
            ('Beurre 250 g', 'Colis de 10', 'g'), ('Bière 33cl', 'pack de 6', 'cL'),
            ('Bière 33cl pack de 6', '', 'cL'), ('Lait', '6 bouteilles 1L', 'cL'),
            ('Beurre', '250 g ou 500 g', 'g'), ('Huile', '1L', 'g'), ('Vin', '75cl', 'pièce'),
            ('Tomate', '', 'g'), ('Sirop 5 g/l', '', 'g'), ('Vin', '0cl', 'cL'),
        ]
        for libelle, cond, unite in cas:
            with self.subTest(libelle=libelle, cond=cond):
                self.assertIsNone(contenu(libelle, cond, unite))


class RobotTest(TestCase):
    def setUp(self):
        self.cl, _ = Unite.objects.get_or_create(nom='cL')
        self.piece, _ = Unite.objects.get_or_create(nom='pièce')
        self.rouge = Ingredient.objects.create(nom='Vin rouge', unite=self.cl)
        self.fournisseur = Fournisseur.objects.create(nom='Cave', url='https://cave.example')
        self.synchro = SynchroCatalogue.objects.create(fournisseur=self.fournisseur, owner_sub='s')

    def _article(self, libelle, **k):
        return ArticleFournisseur.objects.create(**{
            'fournisseur': self.fournisseur, 'libelle': libelle, 'conditionnement': '75cl',
            'unite': self.piece, 'quantite_conditionnement': 1, 'source': 'robot', **k})

    def test_erreur_de_conversion_de_l_ia_ignoree(self):
        a = self._article('Pinot Noir rouge')
        robot._appliquer_rattachements([a], {'rattachements': [
            {'id': a.id, 'ingredient': 'Vin rouge', 'quantite': 750, 'preuve': '75cl'}]}, self.synchro)
        a.refresh_from_db()
        self.assertEqual((a.ingredient, a.quantite_conditionnement, a.unite),
                         (self.rouge, Decimal('75'), self.cl))

    def test_couleur_contraire_non_rattachee(self):
        blanc, bourgueil = self._article('AOP Aligoté blanc'), self._article('Saint-Nicolas-de-Bourgueil')
        robot._appliquer_rattachements([blanc, bourgueil], {'rattachements': [
            {'id': a.id, 'ingredient': 'Vin rouge (cL)'} for a in (blanc, bourgueil)]}, self.synchro)
        blanc.refresh_from_db(), bourgueil.refresh_from_db()
        self.assertIsNone(blanc.ingredient)
        self.assertEqual(bourgueil.ingredient, self.rouge)

    def test_reponses_reelles_du_modele(self):
        """Libellés du 2026-12-31, tous rendus « Vin rouge » par le modèle malgré la consigne."""
        faux = ['AOP Jurançon Fruité Réserve Royale blanc', 'MASCHIO DOC Prosecco Treviso Extra dry',
                'AROMES & VIN Boisson à base de vin et arômes cerise',
                'FREIXENET Vin effervescent Cava Cordon Negro', 'WOLFBERGER AOP Crémant d\'Alsace brut',
                'NICOLAS FEUILLATTE AOP Champagne coffret 3 bouteilles brut']
        justes = ['CLASSWINE AOP Vin rouge coffret prestige', 'RIUNITE Lambrusco Italie IGT rouge',
                  'AOP Médoc Cru Bourgeois Château Plagnac rouge', 'AOP Saint-Nicolas-de-Bourgueil Le Vendangeoir']
        for libelles, attendu in ((faux, True), (justes, False)):
            for libelle in libelles:
                with self.subTest(libelle):
                    self.assertEqual(robot._contredit(self._article(libelle), 'Vin rouge'), attendu)
        self.assertFalse(robot._contredit(self._article(faux[-1]), 'Champagne'))

    def test_nouvelle_synchro_garde_l_unite_d_un_article_rattache(self):
        a = self._article('Merlot rouge', ingredient=self.rouge, unite=self.cl, quantite_conditionnement=75)
        robot._enregistrer(self.fournisseur, {'libelle': 'Merlot rouge', 'conditionnement': '75cl'},
                           self.piece, self.synchro)
        a.refresh_from_db()
        self.assertEqual((self.synchro.articles_maj, a.unite, a.quantite_conditionnement),
                         (1, self.cl, Decimal('75')))

    def _appeler(self, effets):
        fonction = mock.Mock(side_effect=effets)
        db = lambda f, *a, **k: f(*a, **k)      # noqa: E731
        with mock.patch.object(robot.time, 'sleep') as pause:
            try:
                return robot._appeler_ia(db, self.synchro, fonction, 1), fonction, pause
            except lab_ai.LabAIError as exc:
                return exc.code, fonction, pause

    def test_attend_que_le_modele_demarre(self):
        chaud = lab_ai.LabAIError('warming')
        resultat, fonction, pause = self._appeler([chaud, chaud, {'ok': 1}])
        self.assertEqual((resultat, pause.call_count), ({'ok': 1}, 2))
        fonction.assert_called_with(1, on_behalf_of='s')
        self.synchro.refresh_from_db()
        self.assertEqual(sum('patiente' in str(l) for l in self.synchro.journal), 1)

    def test_autre_erreur_remonte_aussitot(self):
        resultat, fonction, _ = self._appeler([lab_ai.LabAIError('budget')])
        self.assertEqual((resultat, fonction.call_count), ('budget', 1))

    def test_attente_bornee(self):
        with mock.patch.object(robot, 'ATTENTE_MODELE_S', 0):
            resultat, fonction, _ = self._appeler([lab_ai.LabAIError('warming')])
        self.assertEqual((resultat, fonction.call_count), ('warming', 1))
