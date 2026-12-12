"""Sortie réseau du navigateur du robot fournisseur : Internet seulement, jamais le lab.

Constat « haute » du chantier « modal-ia » (D9) : `restauration-backend` est sur
`dev-net` et `sso-net`. Le Chromium du robot ouvrait l'URL d'un fournisseur, puis
suivait redirections, sous-ressources, WebSocket et workers : une page (ou un nom DNS
qui résout vers une adresse privée) pouvait lui faire joindre `dev-postgres`,
`keycloak`, `oauth-hub-backend`, `lab-mcp`…, et le robot en rapportait le contenu.

Même règle et même architecture que `robot-lab/engine/url-guard.js` et
`egress-proxy.js` (garder alignés) :

- `Garde.verifier(url)` : schéma http/https (ws/wss pour un tunnel) ; nom sans point,
  `localhost`, `*.localhost` refusés sans résolution ; sinon le nom est résolu (toutes
  ses adresses) et refusé si UNE SEULE est interdite : privée, boucle locale, lien
  local, CGNAT, réservée, multicast, `0.0.0.0/8`, ULA, IPv6 portant une IPv4 (mappée,
  NAT64, 6to4, Teredo…). Échec ou délai de résolution ⇒ refus (échec fermé).
- `ProxySortie` : proxy HTTP local (127.0.0.1, port choisi par le système, un par
  synchronisation) par lequel Chromium fait passer TOUT son trafic (`--proxy-server`,
  boucle locale comprise : `<-loopback>`). Chaque connexion — navigation, chaque saut
  de redirection, sous-ressource, worker, WebSocket (Chromium les passe par CONNECT) —
  est vérifiée, puis ouverte vers l'adresse VÉRIFIÉE, jamais vers une nouvelle
  résolution : pas de rebinding DNS entre le contrôle et la connexion.
- `installer_garde_routes` : seconde couche, même filtre, dans Playwright
  (`context.route`) : une requête refusée échoue net au lieu de recevoir la page 403
  du proxy. Seule, elle ne suffirait pas (ni redirections, ni WebSocket, ni rebinding).

Ce module n'appelle jamais `str()` d'une exception réseau dans un message rendu : les
raisons de refus sont des phrases fixes, avec l'hôte demandé (pas d'adresse interne
résolue ailleurs que dans le journal de la synchronisation, réservé aux gérants).
"""
from __future__ import annotations

import ipaddress
import select
import socket
import socketserver
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturTimeout
from dataclasses import dataclass
from urllib.parse import urlsplit

_V4_REFUSES = [ipaddress.ip_network(n) for n in (
    '0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8', '169.254.0.0/16',
    '172.16.0.0/12', '192.0.0.0/24', '192.0.2.0/24', '192.88.99.0/24', '192.168.0.0/16',
    '198.18.0.0/15', '198.51.100.0/24', '203.0.113.0/24', '224.0.0.0/4', '240.0.0.0/4',
)]
_V6_REFUSES = [ipaddress.ip_network(n) for n in (
    '::/96',            # non spécifiée, boucle locale ::1, IPv4 « compatible »
    '::ffff:0:0/96',    # IPv4 mappée — toutes refusées, publiques comprises
    '64:ff9b::/96',     # NAT64
    '64:ff9b:1::/48',
    '100::/64',         # discard
    '2001::/23',        # IETF, dont Teredo
    '2001:db8::/32',    # documentation
    '2002::/16',        # 6to4
    'fc00::/7',         # ULA
    'fe80::/10',        # lien local
    'fec0::/10',        # site local
    'ff00::/8',         # multicast
)]

SCHEMAS_HTTP = ('http', 'https')
SCHEMAS_TUNNEL = ('http', 'https', 'ws', 'wss')


def adresse_interdite(ip) -> bool:
    """Vrai pour toute adresse qui n'est pas une adresse publique d'Internet."""
    texte = str(ip or '').strip().strip('[]').split('%')[0]
    try:
        adresse = ipaddress.ip_address(texte)
    except ValueError:
        return True   # illisible : refusé
    reseaux = _V4_REFUSES if adresse.version == 4 else _V6_REFUSES
    return any(adresse in reseau for reseau in reseaux)


def _est_ip(texte: str) -> bool:
    try:
        ipaddress.ip_address(texte)
        return True
    except ValueError:
        return False


@dataclass(frozen=True)
class Verdict:
    ok: bool
    adresse: str = ''     # adresse à laquelle se connecter (vérifiée)
    raison: str = ''


def controle_statique(url: str, schemas=SCHEMAS_HTTP):
    """Refus visible dans l'URL seule, sans DNS : `(hote, litteral)` ou `Verdict` refusé."""
    try:
        parties = urlsplit(url)
        hote = parties.hostname or ''     # en minuscules, sans crochets
        parties.port                      # noqa: B018 — lève ValueError si le port est illisible
    except ValueError:
        return Verdict(False, raison='URL illisible')
    if parties.scheme not in schemas:
        return Verdict(False, raison=f'schéma « {parties.scheme} » refusé')
    if parties.username or parties.password:
        return Verdict(False, raison='identifiants dans l’adresse refusés')
    hote = hote.rstrip('.')
    if not hote:
        return Verdict(False, raison='hôte absent')
    if _est_ip(hote):
        if adresse_interdite(hote):
            return Verdict(False, raison=f'adresse {hote} interne')
        return hote, True
    if hote == 'localhost' or hote.endswith('.localhost'):
        return Verdict(False, raison='localhost refusé')
    if '.' not in hote:
        # Un nom sans point est un nom de conteneur ou de machine locale (`keycloak`,
        # `dev-postgres`) ; un nombre seul (2130706433) est une adresse déguisée.
        return Verdict(False, raison=f'nom sans point (« {hote} ») refusé')
    return hote, False


def _resolution_systeme(hote: str) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(hote, None, type=socket.SOCK_STREAM)]


class Garde:
    """Filtre avec résolution DNS. `resoudre(hote) -> [adresses]` et `interdite(ip)`
    sont injectables (tests : DNS simulé ; plomberie du proxy sur la boucle locale)."""

    def __init__(self, resoudre=None, interdite=adresse_interdite,
                 cache_s: float = 30, delai_dns_s: float = 5):
        self._resoudre = resoudre or _resolution_systeme
        self._interdite = interdite
        self._cache_s = cache_s
        self._delai_dns_s = delai_dns_s
        self._cache: dict[str, tuple[float, Verdict]] = {}
        self._verrou = threading.Lock()
        self._dns = ThreadPoolExecutor(max_workers=4, thread_name_prefix='robot-dns')

    def fermer(self):
        self._dns.shutdown(wait=False, cancel_futures=True)

    def _resoudre_hote(self, hote: str) -> Verdict:
        try:
            adresses = self._dns.submit(self._resoudre, hote).result(timeout=self._delai_dns_s)
        except FuturTimeout:
            return Verdict(False, raison=f'résolution de {hote} trop lente')
        except Exception:   # noqa: BLE001 — échec fermé, sans recopier l'exception
            return Verdict(False, raison=f'résolution de {hote} impossible')
        adresses = [str(a) for a in (adresses or [])]
        if not adresses:
            return Verdict(False, raison=f'aucune adresse pour {hote}')
        for adresse in adresses:
            if self._interdite(adresse):
                return Verdict(False, raison=f'{hote} résout vers une adresse interne ({adresse})')
        return Verdict(True, adresse=adresses[0])

    def verifier(self, url: str, schemas=SCHEMAS_HTTP) -> Verdict:
        statique = controle_statique(url, schemas)
        if isinstance(statique, Verdict):
            return statique
        hote, litteral = statique
        if litteral:
            if self._interdite(hote):
                return Verdict(False, raison=f'adresse {hote} interne')
            return Verdict(True, adresse=hote)
        maintenant = time.monotonic()
        with self._verrou:
            connu = self._cache.get(hote)
        if connu and maintenant - connu[0] < self._cache_s:
            return connu[1]
        verdict = self._resoudre_hote(hote)
        with self._verrou:
            self._cache[hote] = (maintenant, verdict)
        return verdict


# ── Proxy de sortie ─────────────────────────────────────────────────────────

_DELAI_CONNEXION_S = 15
_DELAI_INACTIVITE_S = 120
_TETE_MAX = 64 * 1024
_HOP_BY_HOP = {
    'proxy-connection', 'proxy-authorization', 'proxy-authenticate', 'keep-alive',
    'connection', 'te', 'trailer', 'transfer-encoding', 'upgrade',
}


def _refuser(sock, raison: str):
    corps = f'restauration : destination refusée — {raison}\n'.encode()
    try:
        sock.sendall(b'HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain; charset=utf-8\r\n'
                     + f'Content-Length: {len(corps)}\r\nConnection: close\r\n\r\n'.encode()
                     + corps)
    except OSError:
        pass


def _hote_port(valeur: str):
    """« host:port », « [v6]:port » → (host, port) ; (None, None) si illisible."""
    valeur = valeur or ''
    if valeur.startswith('['):
        fin = valeur.find(']:')
        hote, port = (valeur[1:fin], valeur[fin + 2:]) if fin > 0 else (None, None)
    else:
        hote, _, port = valeur.rpartition(':')
        if ':' in hote:
            return None, None
    if not hote or not port or not port.isdigit() or not 1 <= int(port) <= 65535:
        return None, None
    return hote, int(port)


def _relayer(a, b):
    """Recopie dans les deux sens jusqu'à la fermeture de l'un, ou l'inactivité."""
    socks = [a, b]
    while True:
        lisibles, _, _ = select.select(socks, [], [], _DELAI_INACTIVITE_S)
        if not lisibles:
            return
        for s in lisibles:
            try:
                donnees = s.recv(65536)
            except OSError:
                return
            if not donnees:
                return
            try:
                (b if s is a else a).sendall(donnees)
            except OSError:
                return


class _Gestionnaire(socketserver.BaseRequestHandler):

    def handle(self):
        proxy: ProxySortie = self.server.proxy
        client = self.request
        client.settimeout(_DELAI_CONNEXION_S)
        tete = b''
        try:
            while b'\r\n\r\n' not in tete and len(tete) < _TETE_MAX:
                morceau = client.recv(65536)
                if not morceau:
                    return
                tete += morceau
        except OSError:
            return
        if b'\r\n\r\n' not in tete:
            _refuser(client, 'requête illisible')
            return
        brute, reste = tete.split(b'\r\n\r\n', 1)
        lignes = brute.decode('latin-1').split('\r\n')
        try:
            methode, cible, version = lignes[0].split(' ', 2)
        except ValueError:
            _refuser(client, 'requête illisible')
            return
        if methode.upper() == 'CONNECT':
            self._tunnel(proxy, client, cible, reste)
        else:
            self._http(proxy, client, methode, cible, version, lignes[1:], reste)

    def _ouvrir(self, adresse, port):
        return socket.create_connection((adresse, port), timeout=_DELAI_CONNEXION_S)

    def _tunnel(self, proxy, client, cible, reste):
        hote, port = _hote_port(cible)
        if hote is None:
            _refuser(client, 'cible CONNECT illisible')
            return
        affiche = f'[{hote}]' if ':' in hote else hote
        url = f'{"http" if port == 80 else "https"}://{affiche}:{port}/'
        verdict = proxy.garde.verifier(url, SCHEMAS_TUNNEL)
        if not verdict.ok:
            proxy._noter_refus(url, verdict.raison)
            _refuser(client, verdict.raison)
            return
        try:
            amont = self._ouvrir(verdict.adresse, port)
        except OSError:
            client.sendall(b'HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n')
            return
        with amont:
            amont.settimeout(None)
            client.settimeout(None)
            client.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
            if reste:
                amont.sendall(reste)
            _relayer(client, amont)

    def _http(self, proxy, client, methode, cible, version, entetes, reste):
        # Requête de proxy en clair : la cible est une URI absolue.
        verdict = proxy.garde.verifier(cible)
        if not verdict.ok:
            proxy._noter_refus(cible, verdict.raison)
            _refuser(client, verdict.raison)
            return
        noms = [e.split(':', 1)[0].strip().lower() for e in entetes if ':' in e]
        if 'upgrade' in noms:
            # WebSocket en clair hors tunnel (Chromium passe par CONNECT) : refusé.
            proxy._noter_refus(cible, 'WebSocket hors tunnel refusé')
            _refuser(client, 'WebSocket hors tunnel refusé')
            return
        parties = urlsplit(cible)
        chemin = (parties.path or '/') + (f'?{parties.query}' if parties.query else '')
        gardes = [e for e in entetes
                  if ':' in e and e.split(':', 1)[0].strip().lower() not in _HOP_BY_HOP | {'host'}]
        # L'URI absolue fait foi (RFC 9112 § 3.2.2), pas l'en-tête Host reçu. Une seule
        # requête par connexion : la suivante, vers un autre hôte, repasse par le filtre.
        nouvelle = '\r\n'.join([f'{methode} {chemin} {version}', f'Host: {parties.netloc}',
                                *gardes, 'Connection: close', '', ''])
        try:
            amont = self._ouvrir(verdict.adresse, parties.port or 80)
        except OSError:
            client.sendall(b'HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n')
            return
        with amont:
            amont.settimeout(None)
            client.settimeout(None)
            amont.sendall(nouvelle.encode('latin-1') + reste)
            _relayer(client, amont)


class _Serveur(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


class ProxySortie:
    """Proxy de sortie local d'une synchronisation : `with ProxySortie(garde) as p:`,
    puis `chromium.launch(**options_chromium(p))`. `refus` : [(url, raison)]."""

    def __init__(self, garde: Garde):
        self.garde = garde
        self.refus: list[tuple[str, str]] = []
        self._verrou = threading.Lock()
        self._serveur = _Serveur(('127.0.0.1', 0), _Gestionnaire)
        self._serveur.proxy = self
        self.port = self._serveur.server_address[1]
        self.serveur = f'http://127.0.0.1:{self.port}'
        self._fil = threading.Thread(target=self._serveur.serve_forever,
                                     name='robot-egress', daemon=True)

    def _noter_refus(self, url, raison):
        with self._verrou:
            if len(self.refus) < 200:
                self.refus.append((url, raison))

    def __enter__(self):
        self._fil.start()
        return self

    def __exit__(self, *exc):
        self.fermer()

    def fermer(self):
        self._serveur.shutdown()
        self._serveur.server_close()


def options_chromium(proxy: ProxySortie) -> dict:
    """Options de `chromium.launch` qui font passer tout le trafic par le proxy."""
    return {
        'headless': True,
        # `<-loopback>` : la boucle locale passe aussi par le proxy (donc refusée).
        'proxy': {'server': proxy.serveur, 'bypass': '<-loopback>'},
        # WebRTC n'utilise jamais d'UDP hors proxy : pas de sonde UDP du réseau.
        'args': ['--force-webrtc-ip-handling-policy=disable_non_proxied_udp'],
    }


def installer_garde_routes(contexte, garde: Garde, proxy: ProxySortie | None = None):
    """Seconde couche dans Playwright : une requête refusée échoue (ERR_BLOCKED_BY_CLIENT)."""
    def filtrer(route):
        url = route.request.url
        try:
            if url.startswith(('data:', 'blob:')):
                route.continue_()
                return
            verdict = garde.verifier(url)
            if verdict.ok:
                route.continue_()
                return
            if proxy is not None:
                proxy._noter_refus(url, verdict.raison)
            route.abort('blockedbyclient')
        except Exception:   # noqa: BLE001 — page fermée entre-temps : rien à faire
            pass

    contexte.route('**/*', filtrer)


def verifier_navigable(url: str):
    """À appeler avant tout `page.goto` : `context.route` ne voit pas `file:`, `chrome:`,
    `view-source:`… Renvoie la raison du refus, ou '' si rien ne s'y oppose sans DNS."""
    statique = controle_statique(url)
    return statique.raison if isinstance(statique, Verdict) else ''
