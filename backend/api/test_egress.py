"""Sortie réseau du robot fournisseur — constat « haute » du chantier « modal-ia » (D9).

- filtre d'adresses : privées, boucle locale, lien local, ULA, `0.0.0.0`, IPv4 mappées
  en IPv6… refusées ; noms sans point, `localhost`, schémas autres que http(s) refusés
  sans DNS ;
- résolution simulée : un nom qui résout (même en partie) vers une adresse privée est
  refusé ; échec ou lenteur du DNS ⇒ refus ;
- proxy de sortie réel (sockets locales) : requête directe, saut de redirection,
  tunnel CONNECT (HTTPS, WebSocket) vers une adresse privée refusés ; la connexion part
  vers l'adresse vérifiée, sans nouvelle résolution (pas de rebinding DNS).

Pour les tests de plomberie, l'amont est un serveur sur 127.0.0.1 : la garde y reçoit
un prédicat qui n'autorise que cette adresse-là (tout le reste suit la vraie règle).
"""
import http.server
import socket
import threading
import time
import urllib.error
import urllib.request
from unittest import mock

from django.test import SimpleTestCase

from . import egress


class AdressesTest(SimpleTestCase):

    def test_adresses_non_publiques_refusees(self):
        for ip in ('127.0.0.1', '127.8.9.10', '10.0.0.5', '172.16.0.1', '172.31.255.254',
                   '192.168.1.136', '169.254.169.254', '100.64.0.1', '0.0.0.0', '0.1.2.3',
                   '192.0.0.8', '198.18.0.1', '224.0.0.1', '255.255.255.255',
                   '::', '::1', 'fe80::1', 'fe80::1%eth0', 'fd00::1', 'fc12::5', 'ff02::1',
                   '::ffff:127.0.0.1', '::ffff:10.0.0.1', '::ffff:8.8.8.8', '::127.0.0.1',
                   '64:ff9b::a00:1', '2002:a00:1::', '2001::1', '[::1]', 'pas-une-ip', ''):
            with self.subTest(ip=ip):
                self.assertTrue(egress.adresse_interdite(ip))

    def test_adresses_publiques_acceptees(self):
        for ip in ('8.8.8.8', '1.1.1.1', '93.184.216.34', '2a00:1450:4007:80e::200e',
                   '2606:4700::6810:84e5'):
            with self.subTest(ip=ip):
                self.assertFalse(egress.adresse_interdite(ip))

    def test_controle_sans_dns(self):
        refusees = ['file:///etc/passwd', 'chrome://settings', 'view-source:https://a.fr/',
                    'ftp://a.example/', 'http://localhost:8000/', 'http://api.localhost/',
                    'http://keycloak:8080/realms/ssolab', 'http://dev-postgres/',
                    'http://2130706433/', 'http://127.0.0.1/', 'http://[::1]:8000/',
                    'http://[::ffff:7f00:1]/', 'http://10.0.0.5/', 'http://169.254.169.254/latest',
                    'http://user:mdp@fournisseur.example/', 'http://fournisseur.example:99999/',
                    'https:///chemin']
        for url in refusees:
            with self.subTest(url=url):
                self.assertTrue(egress.verifier_navigable(url))
        for url in ('https://fournisseur.example/', 'http://www.metro.fr/catalogue?p=2',
                    'https://8.8.8.8/'):
            with self.subTest(url=url):
                self.assertEqual(egress.verifier_navigable(url), '')


def _resolveur(table, appels=None):
    def resoudre(hote):
        if appels is not None:
            appels.append(hote)
        if hote not in table:
            raise socket.gaierror('inconnu')
        valeur = table[hote]
        if callable(valeur):
            return valeur()
        return valeur
    return resoudre


class GardeDNSTest(SimpleTestCase):

    def setUp(self):
        self.appels = []
        self.garde = egress.Garde(resoudre=_resolveur({
            'fournisseur.example': ['93.184.216.34'],
            'interne.example': ['10.0.0.5'],
            'mixte.example': ['93.184.216.34', '192.168.1.1'],
            'mappee.example': ['::ffff:172.18.0.3'],
            'v6local.example': ['fd12:3456::1'],
            'vide.example': [],
            'lent.example': lambda: time.sleep(1) or ['93.184.216.34'],
        }, self.appels), delai_dns_s=0.2)
        self.addCleanup(self.garde.fermer)

    def test_nom_public_accepte_avec_l_adresse_verifiee(self):
        v = self.garde.verifier('https://fournisseur.example/catalogue')
        self.assertEqual((v.ok, v.adresse), (True, '93.184.216.34'))

    def test_nom_qui_resout_vers_une_adresse_privee_refuse(self):
        for hote in ('interne.example', 'mixte.example', 'mappee.example', 'v6local.example'):
            with self.subTest(hote=hote):
                v = self.garde.verifier(f'https://{hote}/')
                self.assertFalse(v.ok)
                self.assertIn('adresse interne', v.raison)

    def test_echec_de_resolution_refuse(self):
        for hote in ('inconnu.example', 'vide.example', 'lent.example'):
            with self.subTest(hote=hote):
                self.assertFalse(self.garde.verifier(f'https://{hote}/').ok)

    def test_refus_statique_sans_appel_dns(self):
        for url in ('http://keycloak:8080/', 'http://localhost/', 'http://10.1.2.3/'):
            self.assertFalse(self.garde.verifier(url).ok)
        self.assertEqual(self.appels, [])


class _Amont(http.server.BaseHTTPRequestHandler):
    """Serveur « Internet » simulé, sur la boucle locale."""
    recus = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        _Amont.recus.append((self.path, self.headers.get('Host')))
        if self.path == '/redirige':
            self.send_response(302)
            self.send_header('Location', 'http://interne.example/secret')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        corps = b'bonjour'
        self.send_response(200)
        self.send_header('Content-Length', str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)


class ProxySortieTest(SimpleTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.amont = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Amont)
        cls.port = cls.amont.server_address[1]
        threading.Thread(target=cls.amont.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.amont.shutdown()
        cls.amont.server_close()
        super().tearDownClass()

    def setUp(self):
        _Amont.recus = []
        self.appels = []
        # Seule exception à la vraie règle : 127.0.0.1, où écoute l'amont simulé.
        interdite = lambda ip: ip != '127.0.0.1' and egress.adresse_interdite(ip)  # noqa: E731
        self.garde = egress.Garde(resoudre=_resolveur({
            'fournisseur.example': ['127.0.0.1'],
            'interne.example': ['10.0.0.5'],
        }, self.appels), interdite=interdite)
        self.proxy = egress.ProxySortie(self.garde).__enter__()
        self.addCleanup(self.garde.fermer)
        self.addCleanup(self.proxy.fermer)
        self.ouvrir = urllib.request.build_opener(
            urllib.request.ProxyHandler({'http': self.proxy.serveur})).open

    def _connect(self, cible, puis=b''):
        with socket.create_connection(('127.0.0.1', self.proxy.port), timeout=5) as s:
            s.sendall(f'CONNECT {cible} HTTP/1.1\r\nHost: {cible}\r\n\r\n'.encode())
            reponse = s.recv(4096)
            if puis and reponse.startswith(b'HTTP/1.1 200'):
                s.sendall(puis)
                reponse += b'||'
                while True:   # jusqu'à la fermeture par l'amont (Connection: close)
                    morceau = s.recv(4096)
                    if not morceau:
                        break
                    reponse += morceau
            return reponse

    def test_options_chromium_tout_par_le_proxy(self):
        options = egress.options_chromium(self.proxy)
        self.assertEqual(options['proxy'], {'server': self.proxy.serveur, 'bypass': '<-loopback>'})
        self.assertIn('--force-webrtc-ip-handling-policy=disable_non_proxied_udp', options['args'])

    def test_requete_publique_relayee_vers_l_adresse_verifiee(self):
        with self.ouvrir(f'http://fournisseur.example:{self.port}/page', timeout=5) as r:
            self.assertEqual(r.read(), b'bonjour')
        self.assertEqual(_Amont.recus, [('/page', f'fournisseur.example:{self.port}')])

    def test_requete_directe_vers_une_adresse_privee_refusee(self):
        for url in ('http://interne.example/', 'http://10.0.0.5:8000/', 'http://keycloak:8080/',
                    'http://localhost:8000/', 'http://127.0.0.2/'):
            with self.subTest(url=url):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    self.ouvrir(url, timeout=5)
                self.assertEqual(ctx.exception.code, 403)
        self.assertEqual(_Amont.recus, [])

    def test_redirection_vers_une_adresse_privee_refusee(self):
        """Chaque saut de redirection repasse par le proxy, donc par le filtre."""
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.ouvrir(f'http://fournisseur.example:{self.port}/redirige', timeout=5)
        self.assertEqual(ctx.exception.code, 403)
        self.assertEqual([p for p, _ in _Amont.recus], ['/redirige'])
        self.assertIn('http://interne.example/secret', [u for u, _ in self.proxy.refus])

    def test_tunnel_connect_vers_une_adresse_privee_refuse(self):
        for cible in ('interne.example:443', '10.0.0.5:5432', 'keycloak:8080', '[::1]:443',
                      '[fd00::1]:443', '169.254.169.254:80', 'n_importe_quoi'):
            with self.subTest(cible=cible):
                self.assertTrue(self._connect(cible).startswith(b'HTTP/1.1 403'))

    def test_tunnel_connect_public_ouvert(self):
        reponse = self._connect(
            f'fournisseur.example:{self.port}',
            f'GET /tunnel HTTP/1.1\r\nHost: fournisseur.example\r\nConnection: close\r\n\r\n'.encode())
        self.assertTrue(reponse.startswith(b'HTTP/1.1 200 Connection Established'), reponse)
        self.assertIn(b'bonjour', reponse)

    def test_websocket_hors_tunnel_refuse(self):
        with socket.create_connection(('127.0.0.1', self.proxy.port), timeout=5) as s:
            s.sendall(f'GET http://fournisseur.example:{self.port}/ws HTTP/1.1\r\n'
                      f'Host: fournisseur.example\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n'.encode())
            self.assertTrue(s.recv(4096).startswith(b'HTTP/1.1 403'))
        self.assertEqual(_Amont.recus, [])

    def test_pas_de_seconde_resolution_rebinding(self):
        """Le nom n'est résolu qu'une fois, par la garde ; la connexion part vers
        l'adresse vérifiée (aucune résolution d'un nom par la pile réseau)."""
        vraie = socket.getaddrinfo

        def getaddrinfo(hote, *a, **kw):
            try:
                socket.inet_pton(socket.AF_INET6 if ':' in str(hote) else socket.AF_INET, str(hote))
            except OSError:
                raise AssertionError(f'résolution hors garde : {hote}')
            return vraie(hote, *a, **kw)

        with mock.patch('socket.getaddrinfo', getaddrinfo):
            with self.ouvrir(f'http://fournisseur.example:{self.port}/', timeout=5) as r:
                self.assertEqual(r.read(), b'bonjour')
            reponse = self._connect(
                f'fournisseur.example:{self.port}',
                b'GET / HTTP/1.1\r\nHost: fournisseur.example\r\nConnection: close\r\n\r\n')
            self.assertIn(b'bonjour', reponse)
        self.assertEqual(self.appels, ['fournisseur.example'])   # cache : une seule résolution
