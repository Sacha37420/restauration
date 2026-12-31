"""Gestion des utilisateurs de l'app par les managers.

Toutes les routes sont réservées aux managers (IsManager). Le backend agit en
admin Keycloak via le service account (cf. keycloak_admin) : création d'un compte
(écrit dans le LDAP), mot de passe provisoire, gestion des rôles applicatifs
{manager, cuisinier, serveur}, et envoi d'une invitation par email.
"""
from __future__ import annotations

import logging
import re

from django.conf import settings
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import keycloak_admin as kc
from . import lab_mail
from .constants import ROLES_RESTAURATION
from .emails import envoyer_email
from .invitations import generer_mot_de_passe, sujet_et_corps
from .keycloak_admin import KeycloakAdminError
from .permissions import IsManager

logger = logging.getLogger(__name__)


def _valider_roles(roles) -> tuple[list[str] | None, str | None]:
    if not isinstance(roles, list) or not roles:
        return None, "Au moins un rôle est requis."
    inconnus = [r for r in roles if r not in ROLES_RESTAURATION]
    if inconnus:
        return None, f"Rôle(s) invalide(s) : {', '.join(map(str, inconnus))}."
    # Dédup en conservant l'ordre canonique.
    return [r for r in ROLES_RESTAURATION if r in roles], None


def _username_depuis_email(email: str) -> str:
    base = re.sub(r'[^a-z0-9._-]', '', email.split('@', 1)[0].lower())
    return base or 'user'


def _envoyer_invitation(request, user_id: str, email: str, prenom: str,
                        roles: list[str]) -> tuple[dict | None, int]:
    """Régénère un mot de passe provisoire, le pose sur ``user_id``, et envoie l'invitation.

    L'email part avec le compte d'envoi de la personne connectée. Renvoie (None, 200), ou le
    corps d'erreur à rendre et son code HTTP : le compte, lui, est prêt. Le compte doit déjà
    exister ; l'appelant a déjà vérifié qu'il relève de l'app (création, ou présence dans
    list_app_users()).
    """
    mot_de_passe = generer_mot_de_passe()
    kc.set_temporary_password(user_id, mot_de_passe)
    sujet, corps = sujet_et_corps(roles, prenom, settings.INVITATION_URL, mot_de_passe)
    try:
        with lab_mail.au_nom_de(request):
            envoyer_email(subject=sujet, body=corps, to=[email])
    except lab_mail.LabMailError as exc:
        return {**exc.as_dict(), 'detail': f'Le compte est prêt. {exc}'}, exc.status_code
    except Exception as exc:
        # Le type seulement : le message contient le mot de passe provisoire.
        logger.error("Envoi d'une invitation échoué (%s)", type(exc).__name__)
        return ({'detail': "Le compte est prêt, mais l'email n'a pas pu être envoyé."},
                status.HTTP_502_BAD_GATEWAY)
    return None, status.HTTP_200_OK


def _membre_de_l_app(user_id: str) -> dict | None:
    """Fiche du compte ``user_id`` s'il est membre d'un groupe de l'app, sinon None.

    Seule porte vers les actions d'administration sur un compte existant : un compte
    absent de list_app_users() (autre app, superutilisateur…) n'est jamais touché.
    Lève KeycloakAdminError si la liste ne peut être lue.
    """
    for entry in kc.list_app_users():
        if entry.get('id') == user_id:
            return entry
    return None


def _est_soi_meme(request, entry: dict) -> bool:
    """Le compte visé est-il celui de l'appelant ? (``sub`` du jeton, ou email)."""
    claims = getattr(request.user, 'claims', {}) or {}
    if claims.get('sub') and claims.get('sub') == entry.get('id'):
        return True
    mine = (getattr(request.user, 'email', '') or '').strip().lower()
    return bool(mine) and mine == (entry.get('email') or '').strip().lower()


def _cible(request, user_id: str) -> tuple[dict | None, Response | None]:
    """(fiche, None) si le compte relève de l'app, sinon (None, réponse 404/502)."""
    try:
        entry = _membre_de_l_app(user_id)
    except KeycloakAdminError as exc:
        return None, Response({'detail': str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
    if entry is None:
        return None, Response({'detail': 'Utilisateur introuvable.'},
                              status=status.HTTP_404_NOT_FOUND)
    return entry, None


class UtilisateursView(APIView):
    permission_classes = [IsAuthenticated, IsManager]

    def get(self, request):
        try:
            return Response(kc.list_app_users())
        except KeycloakAdminError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

    def post(self, request):
        data = request.data
        email = (data.get('email') or '').strip().lower()
        prenom = (data.get('prenom') or '').strip()
        nom = (data.get('nom') or '').strip()
        roles, err = _valider_roles(data.get('roles'))
        if not email or '@' not in email:
            return Response({'detail': 'Email valide requis.'}, status=status.HTTP_400_BAD_REQUEST)
        if not nom:
            return Response({'detail': 'Nom requis.'}, status=status.HTTP_400_BAD_REQUEST)
        if err:
            return Response({'detail': err}, status=status.HTTP_400_BAD_REQUEST)

        try:
            if kc.find_user(email):
                return Response({'detail': 'Un utilisateur avec cet email existe déjà.'},
                                status=status.HTTP_409_CONFLICT)
            user_id = kc.create_user(
                email=email, username=_username_depuis_email(email),
                first_name=prenom, last_name=nom,
            )
            kc.set_user_app_roles(user_id, roles)
        except KeycloakAdminError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

        try:
            echec, _ = _envoyer_invitation(request, user_id, email, prenom, roles)
        except KeycloakAdminError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        corps = {
            'id': user_id, 'email': email, 'prenom': prenom, 'nom': nom,
            'roles': roles, 'enabled': True, 'invitation_envoyee': echec is None,
            **(echec or {}),
        }
        return Response(corps, status=status.HTTP_201_CREATED)


class UtilisateurRolesView(APIView):
    permission_classes = [IsAuthenticated, IsManager]

    def put(self, request, user_id: str):
        roles, err = _valider_roles(request.data.get('roles'))
        if err:
            return Response({'detail': err}, status=status.HTTP_400_BAD_REQUEST)
        entry, refus = _cible(request, user_id)
        if refus:
            return refus
        if 'manager' not in roles and _est_soi_meme(request, entry):
            return Response({'detail': 'Vous ne pouvez pas vous retirer le rôle manager.'},
                            status=status.HTTP_403_FORBIDDEN)
        try:
            kc.set_user_app_roles(user_id, roles)
            return Response({'id': user_id, 'roles': kc.user_app_roles(user_id)})
        except KeycloakAdminError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_502_BAD_GATEWAY)


class UtilisateurInvitationView(APIView):
    permission_classes = [IsAuthenticated, IsManager]

    def post(self, request, user_id: str):
        entry, refus = _cible(request, user_id)
        if refus:
            return refus
        email = entry.get('email', '')
        if not email:
            return Response({'detail': "Cet utilisateur n'a pas d'email."},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            echec, code = _envoyer_invitation(
                request, user_id, email, entry.get('prenom', ''), entry.get('roles', []))
        except KeycloakAdminError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        if echec:
            return Response(echec, status=code)
        return Response({'detail': f'Invitation renvoyée à {email}.'})


class UtilisateurEtatView(APIView):
    permission_classes = [IsAuthenticated, IsManager]

    def post(self, request, user_id: str):
        enabled = request.data.get('enabled')
        if not isinstance(enabled, bool):
            return Response({'detail': "Champ 'enabled' (booléen) requis."},
                            status=status.HTTP_400_BAD_REQUEST)
        entry, refus = _cible(request, user_id)
        if refus:
            return refus
        if not enabled and _est_soi_meme(request, entry):
            return Response({'detail': 'Vous ne pouvez pas désactiver votre propre compte.'},
                            status=status.HTTP_403_FORBIDDEN)
        try:
            kc.set_enabled(user_id, enabled)
            return Response({'id': user_id, 'enabled': enabled})
        except KeycloakAdminError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
