"""Envoi d'emails de l'app : du Django ordinaire, transporté par oauth-hub (`api/lab_mail.py`).

Aucun compte d'envoi ici. L'appelant qui agit pour une personne connectée entoure l'appel de
`lab_mail.au_nom_de(request)` ; sans lui (page publique, commande), c'est le compte du
propriétaire de l'app, sinon le compte de repli du lab. Un échec lève `lab_mail.LabMailError`.
"""
from django.core.mail import EmailMessage


def envoyer_email(subject, body, to, attachments=None):
    """Envoie un email (avec PJ optionnelles : liste de (nom, contenu, mimetype))."""
    message = EmailMessage(subject=subject, body=body, to=to)
    for nom, contenu, mimetype in (attachments or []):
        message.attach(nom, contenu, mimetype)
    return message.send()
