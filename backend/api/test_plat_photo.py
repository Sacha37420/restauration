"""Lot 4 — photo d'un plat envoyée depuis l'interface (multipart), storage simulé."""
import io
from decimal import Decimal
from unittest import mock

import requests
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework import status
from rest_framework.test import APITestCase

from .authentication import KeycloakUser
from .models import Plat
from . import storage_client


def _png(nom='plat.png'):
    buf = io.BytesIO()
    Image.new('RGB', (4, 4), (200, 100, 50)).save(buf, format='PNG')
    return SimpleUploadedFile(nom, buf.getvalue(), content_type='image/png')


def _staff(role):
    return KeycloakUser({'email': f'{role}@resto.fr', 'preferred_username': role, 'groups': [role]})


def _formulaire(**extra):
    """Champs tels que les envoie la page Plats en FormData : tout est texte,
    une clé étrangère vide est une chaîne vide."""
    data = {
        'nom': 'Tarte', 'description': '', 'prix_unitaire': '8.50', 'taux_tva': '10',
        'sans_gluten': 'false', 'halal': 'false', 'vegetarien': 'true', 'actif': 'true',
        'recette': '', 'sous_categorie': '',
    }
    data.update(extra)
    return data


class PlatPhotoTest(APITestCase):

    def setUp(self):
        self.client.force_authenticate(user=_staff('manager'))
        p_up = mock.patch('api.views.storage_client.upload',
                          side_effect=lambda rel, *a, **k: {'relative_path': rel})
        p_del = mock.patch('api.views.storage_client.delete')
        self.upload = p_up.start()
        self.delete = p_del.start()
        self.addCleanup(mock.patch.stopall)

    def test_creation_multipart_comme_le_front(self):
        r = self.client.post('/api/plats/', _formulaire(photo_file=_png()), format='multipart')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        plat = Plat.objects.get(pk=r.data['id'])
        self.assertTrue(plat.photo_path.startswith('plats/'))
        self.assertTrue(plat.photo_path.endswith('plat.png'))
        self.assertIsNone(plat.recette)
        self.assertTrue(plat.vegetarien)
        self.assertFalse(plat.halal)
        self.upload.assert_called_once()
        self.assertTrue(r.data['photo'].endswith(f'/api/public/plats/{plat.pk}/photo/'))

    def test_creation_sans_photo(self):
        r = self.client.post('/api/plats/', _formulaire(), format='multipart')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.content)
        self.assertEqual(Plat.objects.get(pk=r.data['id']).photo_path, '')
        self.assertIsNone(r.data['photo'])
        self.upload.assert_not_called()

    def test_remplacement_par_patch_multipart(self):
        plat = Plat.objects.create(nom='Tarte', prix_unitaire=Decimal('8.50'),
                                   photo_path='plats/ancienne.png')
        r = self.client.patch(f'/api/plats/{plat.pk}/',
                              _formulaire(photo_file=_png('nouvelle.png')), format='multipart')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.content)
        plat.refresh_from_db()
        self.assertTrue(plat.photo_path.endswith('nouvelle.png'))
        self.delete.assert_called_once_with('plats/ancienne.png')

    def test_patch_json_actif_garde_la_photo(self):
        plat = Plat.objects.create(nom='Tarte', prix_unitaire=Decimal('8.50'),
                                   photo_path='plats/garde.png', actif=True)
        r = self.client.patch(f'/api/plats/{plat.pk}/', {'actif': False}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.content)
        plat.refresh_from_db()
        self.assertFalse(plat.actif)
        self.assertEqual(plat.photo_path, 'plats/garde.png')
        self.upload.assert_not_called()
        self.delete.assert_not_called()

    def test_storage_en_echec_502_base_inchangee(self):
        self.upload.side_effect = storage_client.StorageClientError('storage injoignable')
        r = self.client.post('/api/plats/', _formulaire(photo_file=_png()), format='multipart')
        self.assertEqual(r.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertIn('stockage', r.data['detail'])
        self.assertFalse(Plat.objects.exists())

        plat = Plat.objects.create(nom='Tarte', prix_unitaire=Decimal('8.50'),
                                   photo_path='plats/ancienne.png')
        r = self.client.patch(f'/api/plats/{plat.pk}/',
                              _formulaire(nom='Autre', photo_file=_png()), format='multipart')
        self.assertEqual(r.status_code, status.HTTP_502_BAD_GATEWAY)
        plat.refresh_from_db()
        self.assertEqual(plat.nom, 'Tarte')
        self.assertEqual(plat.photo_path, 'plats/ancienne.png')
        self.delete.assert_not_called()

    def test_purge_en_echec_ne_casse_pas_la_mise_a_jour(self):
        self.delete.side_effect = storage_client.StorageClientError('HTTP 500')
        plat = Plat.objects.create(nom='Tarte', prix_unitaire=Decimal('8.50'),
                                   photo_path='plats/ancienne.png')
        r = self.client.patch(f'/api/plats/{plat.pk}/', {'photo_file': _png()}, format='multipart')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.content)

    def test_serveur_et_cuisinier_refuses(self):
        for role in ('serveur', 'cuisinier'):
            self.client.force_authenticate(user=_staff(role))
            r = self.client.post('/api/plats/', _formulaire(photo_file=_png()), format='multipart')
            self.assertEqual(r.status_code, status.HTTP_403_FORBIDDEN, role)
        self.upload.assert_not_called()
        self.assertFalse(Plat.objects.exists())


class ErreurStorageSansDetailTest(APITestCase):
    """Rapport de sécurité du 2026-12-09 : une exception `requests` porte l'URL demandée ;
    elle n'est plus recopiée dans les messages (route publique des photos comprise)."""

    def setUp(self):
        cache.clear()   # throttling de la route publique

    def test_photo_publique_502_sans_detail_interne(self):
        plat = Plat.objects.create(nom='Tarte', prix_unitaire=Decimal('8.50'), photo_path='plats/p.png')
        panne = storage_client.StorageClientError('storage injoignable : http://storage-backend:8000/api/files/x')
        with mock.patch('api.views_public.storage_client.download', side_effect=panne):
            r = self.client.get(f'/api/public/plats/{plat.pk}/photo/')
        self.assertEqual(r.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertNotIn('storage-backend', r.data['detail'])

    def test_exception_requests_de_storage_non_recopiee(self):
        erreur = requests.ConnectionError('http://storage-backend:8000/api/files/restauration/content/p.png')
        with mock.patch.object(storage_client, '_headers', return_value={}), \
                mock.patch.object(storage_client.requests, 'get', side_effect=erreur):
            with self.assertRaises(storage_client.StorageClientError) as ctx:
                storage_client.download('plats/p.png')
        self.assertNotIn('storage-backend', str(ctx.exception))

    def test_exception_requests_de_keycloak_non_recopiee(self):
        from . import keycloak_admin as kc
        erreur = requests.ConnectionError('http://keycloak:8080/admin/realms/r/users/abc')
        with mock.patch.object(kc, '_token', return_value='x'), \
                mock.patch.object(kc, '_base_realm', return_value=('http://keycloak:8080', 'r')), \
                mock.patch.object(kc.requests, 'request', side_effect=erreur):
            with self.assertRaises(kc.KeycloakAdminError) as ctx:
                kc._req('GET', '/users/abc')
        self.assertNotIn('keycloak:8080', str(ctx.exception))


class PhotoPubliqueTypeTest(APITestCase):
    """Rapport de sécurité du 2026-12-30 : la route publique des photos recopiait le type
    déclaré à l'envoi ; un document HTML (ou SVG) aurait été rendu en ligne sous l'origine
    du lab. Seuls les types d'image matricielle passent désormais en ligne."""

    def setUp(self):
        cache.clear()   # throttling de la route publique
        self.plat = Plat.objects.create(nom='Tarte', prix_unitaire=Decimal('8.50'),
                                        photo_path='plats/abc-tarte.png')

    def _servir(self, content_type):
        amont = mock.Mock()
        amont.headers = {'Content-Type': content_type}
        amont.iter_content.return_value = iter([b'octets'])
        with mock.patch('api.views_public.storage_client.download', return_value=amont):
            return self.client.get(f'/api/public/plats/{self.plat.pk}/photo/')

    def test_image_servie_en_ligne(self):
        r = self._servir('image/png')
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertEqual(r['Content-Type'], 'image/png')
        self.assertTrue(r['Content-Disposition'].startswith('inline;'))
        self.assertEqual(r['X-Content-Type-Options'], 'nosniff')

    def test_html_et_svg_jamais_en_ligne(self):
        for declare in ('text/html', 'image/svg+xml', 'text/html; charset=utf-8', ''):
            r = self._servir(declare)
            self.assertEqual(r.status_code, status.HTTP_200_OK, declare)
            self.assertEqual(r['Content-Type'], 'application/octet-stream', declare)
            self.assertTrue(r['Content-Disposition'].startswith('attachment;'), declare)
            self.assertEqual(r['X-Content-Type-Options'], 'nosniff', declare)
