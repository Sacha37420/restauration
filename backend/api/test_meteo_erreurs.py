"""Les routes Météo-France ne recopient pas le texte d'une exception inattendue au client."""
from unittest import mock

from rest_framework import status
from rest_framework.test import APITestCase

from .authentication import KeycloakUser
from . import meteofrance


def _manager():
    return KeycloakUser({'email': 'manager@resto.fr', 'preferred_username': 'manager',
                         'groups': ['manager']})


class MeteoErreursTest(APITestCase):

    def setUp(self):
        self.client.force_authenticate(user=_manager())

    def test_recuperer_exception_inattendue_message_fixe(self):
        with mock.patch('api.meteofrance.recuperer',
                        side_effect=RuntimeError('http://interne/secret?k=abc')):
            r = self.client.post('/api/analyse/meteo-horaire/recuperer/',
                                 {'ville': 'Chinon', 'annee': 2026}, format='json')
        self.assertEqual(r.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertNotIn('secret', r.data['detail'])

    def test_recuperer_erreur_meteo_message_conserve(self):
        with mock.patch('api.meteofrance.recuperer',
                        side_effect=meteofrance.MeteoErreur('catalogue vide')):
            r = self.client.post('/api/analyse/meteo-horaire/recuperer/',
                                 {'ville': 'Chinon', 'annee': 2026}, format='json')
        self.assertEqual(r.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertIn('catalogue vide', r.data['detail'])

    def test_stations_exception_inattendue_message_fixe(self):
        with mock.patch('api.meteofrance.geocoder',
                        side_effect=RuntimeError('http://interne/secret?k=abc')):
            r = self.client.get('/api/analyse/meteo-horaire/stations/', {'ville': 'Chinon'})
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertNotIn('secret', r.data['detail'])

    def test_synchroniser_exception_inattendue_message_fixe(self):
        with mock.patch('api.meteofrance.synchroniser_stations',
                        side_effect=RuntimeError('http://interne/secret?k=abc')):
            r = self.client.post('/api/analyse/meteo-horaire/stations/synchroniser/')
        self.assertEqual(r.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertNotIn('secret', r.data['detail'])
