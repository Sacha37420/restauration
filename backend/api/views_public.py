import hashlib
import hmac
import secrets

import stripe
from django.conf import settings
from django.http import StreamingHttpResponse
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.throttling import AnonRateThrottle
from rest_framework.response import Response
from rest_framework import status
from django.shortcuts import get_object_or_404

from .models import (
    Plat, Commande, LigneCommande, CanalCommande, StatutCommande,
    StatutPaiement, Paiement, ConfigurationStripe, TableRestaurant,
)
from .serializers import PlatSerializer, CommandeDetailSerializer, LigneCommandeCreateSerializer, PaiementSerializer
from . import caisse
from . import constants
from . import storage_client


class PublicReadThrottle(AnonRateThrottle):
    scope = 'public'


class PublicWriteThrottle(AnonRateThrottle):
    scope = 'public-write'


# ── Jeton de commande publique ──────────────────────────────────────────────
# La page /commander n'a pas de compte : c'est la possession du jeton rendu à la
# création qui désigne « sa » commande. L'id, séquentiel, ne suffit plus — avant, toute
# personne pouvait lire, remplir, vider ou marquer « payée » la commande d'une autre
# table en changeant un nombre dans l'URL. Le jeton voyage dans un en-tête, jamais dans
# l'URL (les journaux d'accès écrivent les URL). Seule son empreinte est gardée en base.
EN_TETE_JETON = 'X-Commande-Jeton'
_JETON_MAX = 128     # un jeton émis fait 43 caractères ; au-delà, inutile de hacher


def _empreinte(jeton: str) -> str:
    return hashlib.sha256(jeton.encode()).hexdigest()


def _nouveau_jeton() -> tuple[str, str]:
    jeton = secrets.token_urlsafe(32)
    return jeton, _empreinte(jeton)


def _commande_du_jeton(request, commande_id, queryset=None):
    """La commande `commande_id` si la requête présente SON jeton, sinon None.

    Commande inconnue, sans jeton (créée par le personnel, ou avant le jeton), en-tête
    absent, mauvais jeton, jeton d'une autre commande : même réponse (404), pour ne
    rien apprendre de l'existence d'une commande. Comparaison en temps constant."""
    jeton = request.headers.get(EN_TETE_JETON, '')
    commande = (queryset if queryset is not None else Commande.objects).filter(pk=commande_id).first()
    attendu = commande.jeton_public_empreinte if commande is not None else None
    presente = _empreinte(jeton) if jeton and len(jeton) <= _JETON_MAX else ''
    # compare_digest sur deux chaînes de même nature (hexadécimal) ; `attendu` vide ou
    # NULL refuse toujours, même face à une empreinte vide.
    if not attendu or not hmac.compare_digest(presente, attendu):
        return None
    return commande


# Types servis en ligne par la route publique des photos (jamais SVG : il porte du script).
_TYPES_PHOTO = frozenset({'image/jpeg', 'image/png', 'image/gif', 'image/webp'})


def _introuvable():
    return Response({'detail': 'Commande introuvable.'}, status=status.HTTP_404_NOT_FOUND)


def _commande_modifiable(commande):
    """Une commande publique n'est modifiable que tant qu'aucun paiement
    n'est enregistré (sinon n'importe qui pourrait altérer une commande payée)."""
    return not Paiement.objects.filter(commande=commande).exists()


@api_view(['GET'])
@permission_classes([AllowAny])
@throttle_classes([PublicReadThrottle])
def public_plats(request):
    plats = Plat.objects.filter(actif=True).select_related('sous_categorie__categorie')
    return Response(PlatSerializer(plats, many=True, context={'request': request}).data)


@api_view(['GET'])
@permission_classes([AllowAny])
@throttle_classes([PublicReadThrottle])
def public_plat_photo(request, plat_id):
    """GET /api/public/plats/<id>/photo/ — proxie la photo depuis storage.

    Volontairement public : c'est la carte du restaurant, affichée par la page
    « commander » sans authentification. storage n'a aucun chemin de lecture
    anonyme (et ne doit pas en avoir) — la décision de republier ces octets à
    tout visiteur est prise ici, dans l'app qui porte la règle métier, et le
    compte de service reste le seul à parler à storage (cf. storage_client.py).

    Sert la photo de n'importe quel plat, actif ou non — contrairement à
    `public_plats` qui filtre `actif=True`. Le frontend d'administration a
    besoin des photos des plats inactifs, et une photo de plat n'est pas une
    donnée sensible : la carte publique expose déjà nom, description et prix de
    tous les plats actifs. Deux endpoints (l'un public filtré, l'autre
    authentifié) obligeraient le serializer à calculer une URL différente selon
    l'appelant, pour un gain de confidentialité nul.
    """
    plat = get_object_or_404(Plat, pk=plat_id)
    if not plat.photo_path:
        return Response({'detail': 'Ce plat n\'a pas de photo.'}, status=status.HTTP_404_NOT_FOUND)

    try:
        upstream = storage_client.download(plat.photo_path)
    except storage_client.StorageClientError:
        # Route publique : jamais le détail de l'erreur (adresses internes, réponse de Keycloak).
        return Response({'detail': 'Photo momentanément indisponible.'}, status=status.HTTP_502_BAD_GATEWAY)

    # Le type rendu par storage est celui déclaré à l'envoi (en-tête multipart, choisi
    # par le navigateur du manager). Route publique, servie sous l'origine du lab : seuls
    # des types d'image matricielle passent ; tout le reste (HTML, SVG…) part en
    # octet-stream, en pièce jointe, sans interprétation possible par le navigateur.
    content_type = (upstream.headers.get('Content-Type') or '').split(';', 1)[0].strip().lower()
    en_ligne = content_type in _TYPES_PHOTO
    response = StreamingHttpResponse(
        upstream.iter_content(chunk_size=8192),
        content_type=content_type if en_ligne else 'application/octet-stream',
    )
    filename = plat.photo_path.rsplit('/', 1)[-1]
    filename = ''.join(c for c in filename if (c.isascii() and c.isalnum()) or c in '._-') or 'photo'
    response['Content-Disposition'] = f'{"inline" if en_ligne else "attachment"}; filename="{filename}"'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([PublicWriteThrottle])
def public_create_commande(request):
    numero_table = request.data.get('numero_table')
    if not numero_table:
        return Response({'detail': 'numero_table requis.'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        numero_table = int(numero_table)
    except (ValueError, TypeError):
        return Response({'detail': 'numero_table invalide.'}, status=status.HTTP_400_BAD_REQUEST)

    # La table doit exister et être active (évite la création de commandes
    # sur des numéros arbitraires).
    if not TableRestaurant.objects.filter(numero=numero_table, actif=True).exists():
        return Response({'detail': 'Table inconnue ou inactive.'}, status=status.HTTP_404_NOT_FOUND)

    canal, _ = CanalCommande.objects.get_or_create(
        nom=constants.CANAL_SUR_PLACE,
        defaults={'description': constants.DESC_CANAL_SUR_PLACE},
    )
    statut_cmd, _ = StatutCommande.objects.get_or_create(
        nom=constants.STATUT_CMD_EN_ATTENTE,
        defaults={'description': constants.DESC_CMD_EN_ATTENTE},
    )
    jeton, empreinte = _nouveau_jeton()
    commande = Commande.objects.create(
        numero_table=numero_table,
        canal=canal,
        statut=statut_cmd,
        email_client=(request.data.get('email') or '').strip(),
        jeton_public_empreinte=empreinte,
    )
    data = CommandeDetailSerializer(commande).data
    # Rendu cette fois seulement : la page le garde et le présente ensuite dans
    # l'en-tête X-Commande-Jeton.
    data['jeton'] = jeton
    return Response(data, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([AllowAny])
@throttle_classes([PublicReadThrottle])
def public_commande_detail(request, commande_id):
    commande = _commande_du_jeton(
        request, commande_id,
        Commande.objects.select_related('canal', 'statut').prefetch_related(
            'lignes_commande__plat', 'paiement__statut'
        ),
    )
    if commande is None:
        return _introuvable()
    data = CommandeDetailSerializer(commande).data
    if data.get('paiement'):
        # Route anonyme : l'identifiant de l'employé qui a encaissé ne sort pas.
        data['paiement']['confirme_par'] = ''
    return Response(data)


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([PublicWriteThrottle])
def public_add_ligne(request, commande_id):
    commande = _commande_du_jeton(request, commande_id)
    if commande is None:
        return _introuvable()
    if not _commande_modifiable(commande):
        return Response(
            {'detail': 'Cette commande est déjà payée et ne peut plus être modifiée.'},
            status=status.HTTP_409_CONFLICT,
        )
    serializer = LigneCommandeCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    plat = serializer.validated_data['plat']
    # La carte publique ne montre que les plats actifs : un plat retiré ne se commande
    # pas en changeant son id dans la requête.
    if not plat.actif:
        return Response({'plat': ["Ce plat n'est pas disponible."]}, status=status.HTTP_400_BAD_REQUEST)
    serializer.save(commande=commande, prix_unitaire_snapshot=plat.prix_unitaire)
    return Response(serializer.data, status=status.HTTP_201_CREATED)


@api_view(['DELETE'])
@permission_classes([AllowAny])
@throttle_classes([PublicWriteThrottle])
def public_delete_ligne(request, commande_id, ligne_id):
    commande = _commande_du_jeton(request, commande_id)
    if commande is None:
        return _introuvable()
    if not _commande_modifiable(commande):
        return Response(
            {'detail': 'Cette commande est déjà payée et ne peut plus être modifiée.'},
            status=status.HTTP_409_CONFLICT,
        )
    ligne = get_object_or_404(LigneCommande, pk=ligne_id, commande=commande)
    ligne.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([PublicWriteThrottle])
def public_payer(request, commande_id):
    commande = _commande_du_jeton(
        request, commande_id, Commande.objects.prefetch_related('lignes_commande'))
    if commande is None:
        return _introuvable()
    if Paiement.objects.filter(commande=commande).exists():
        return Response({'detail': 'Cette commande a déjà été payée.'}, status=status.HTTP_400_BAD_REQUEST)

    methode = request.data.get('methode', 'espèces')
    # Le paiement par carte passe obligatoirement par Stripe : on n'accepte ici
    # que les méthodes encaissées sur place. Le serveur ne peut pas confirmer
    # un encaissement physique, donc le paiement est enregistré « en attente ».
    if methode not in constants.METHODES_SUR_PLACE:
        return Response(
            {'detail': 'Méthode de paiement non autorisée pour ce canal. Utilisez le paiement en ligne.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    montant = sum(
        l.quantite * l.prix_unitaire_snapshot
        for l in commande.lignes_commande.all()
    )
    if not montant:
        return Response(
            {'detail': 'La commande ne contient aucun article.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    statut_attente, _ = StatutPaiement.objects.get_or_create(
        nom=constants.STATUT_PAIEMENT_EN_ATTENTE,
        defaults={'description': constants.DESC_PAIEMENT_EN_ATTENTE},
    )
    paiement = Paiement.objects.create(
        commande=commande,
        statut=statut_attente,
        montant=montant,
        methode=methode,
    )

    statut_prep, _ = StatutCommande.objects.get_or_create(
        nom=constants.STATUT_CMD_EN_PREPARATION,
        defaults={'description': constants.DESC_CMD_EN_PREPARATION},
    )
    commande.statut = statut_prep
    commande.save(update_fields=['statut'])

    # Envoi automatique de la facture si un email a été fourni (best effort).
    email = (request.data.get('email') or commande.email_client or '').strip()
    if email:
        if email != commande.email_client:
            commande.email_client = email
            commande.save(update_fields=['email_client'])
        from .invoices import envoyer_facture_auto
        envoyer_facture_auto(commande, email)

    return Response(PaiementSerializer(paiement).data, status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([PublicWriteThrottle])
def public_stripe_checkout(request, commande_id):
    commande = _commande_du_jeton(
        request, commande_id, Commande.objects.prefetch_related('lignes_commande__plat'))
    if commande is None:
        return _introuvable()

    if Paiement.objects.filter(commande=commande, methode='stripe').exists():
        return Response({'detail': 'Un paiement Stripe est déjà en cours pour cette commande.'}, status=status.HTTP_400_BAD_REQUEST)
    # Réglée sur place puis confirmée : le webhook ignorerait le paiement par carte
    # (commande déjà payée), qui serait débité sans écriture de caisse.
    if caisse.est_close(commande):
        return Response({'detail': 'Cette commande est déjà réglée.'}, status=status.HTTP_400_BAD_REQUEST)

    config = ConfigurationStripe.get()
    if not config.stripe_secret_key:
        return Response(
            {'detail': 'Le paiement en ligne n\'est pas disponible pour le moment.'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    stripe.api_key = config.stripe_secret_key

    frontend_url = getattr(settings, 'FRONTEND_URL', 'http://localhost:4200').rstrip('/')

    line_items = [
        {
            'price_data': {
                'currency': 'eur',
                'product_data': {'name': ligne.plat.nom},
                'unit_amount': int(ligne.prix_unitaire_snapshot * 100),
            },
            'quantity': ligne.quantite,
        }
        for ligne in commande.lignes_commande.all()
    ]

    if not line_items:
        return Response({'detail': 'La commande ne contient aucun article.'}, status=status.HTTP_400_BAD_REQUEST)

    email = (request.data.get('email') or '').strip()
    if email and email != commande.email_client:
        commande.email_client = email
        commande.save(update_fields=['email_client'])

    session_kwargs = dict(
        payment_method_types=['card'],
        line_items=line_items,
        mode='payment',
        metadata={'commande_id': str(commande.pk)},
        success_url=f'{frontend_url}/commander?paiement=succes&commande={commande.pk}',
        cancel_url=f'{frontend_url}/commander?paiement=annule&commande={commande.pk}&table={commande.numero_table}',
    )
    if email:
        session_kwargs['customer_email'] = email
    session = stripe.checkout.Session.create(**session_kwargs)

    return Response({'checkout_url': session.url})
