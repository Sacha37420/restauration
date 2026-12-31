from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated

from . import lab_mail
from .emails import envoyer_email
from .permissions import IsManager


class TestEmailView(APIView):
    """Email d'essai, avec le compte d'envoi de la personne connectée (réglé dans oauth-hub)."""
    permission_classes = [IsAuthenticated, IsManager]

    def post(self, request):
        destinataire = str(request.data.get('destinataire') or '').strip()
        if not destinataire:
            return Response({'detail': 'Adresse destinataire requise.'},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            validate_email(destinataire)
        except ValidationError:
            return Response({'detail': 'Adresse destinataire invalide.'},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            with lab_mail.au_nom_de(request):
                envoyer_email(
                    subject="Test d'envoi — Restauration",
                    body="Si vous lisez ceci, l'envoi d'emails fonctionne. 🎉",
                    to=[destinataire],
                )
        except lab_mail.LabMailError as exc:
            return Response(exc.as_dict(), status=exc.status_code)
        return Response({'detail': f'Email de test envoyé à {destinataire}.'})
