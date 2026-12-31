"""Vérifie l'envoi d'emails de l'app (par oauth-hub) en envoyant un email de test.

Personne n'est connecté : c'est le compte d'envoi du propriétaire de l'app qui sert, sinon le
compte de repli du lab.

Usage : python manage.py test_email destinataire@exemple.fr
"""
from django.core.management.base import BaseCommand, CommandError

from api.emails import envoyer_email
from api.lab_mail import LabMailError


class Command(BaseCommand):
    help = "Envoie un email de test par oauth-hub (compte du propriétaire de l'app, sinon repli du lab)."

    def add_arguments(self, parser):
        parser.add_argument('destinataire', help="Adresse email de destination")

    def handle(self, *args, **options):
        dest = options['destinataire']
        try:
            envoyes = envoyer_email(
                subject="Test d'envoi — Restauration",
                body="Si vous lisez ceci, l'envoi d'emails fonctionne. 🎉",
                to=[dest],
            )
        except LabMailError as exc:
            aide = f'\n{exc.as_dict()["manage_label"]} : {exc.manage_url}' if exc.manage_url else ''
            raise CommandError(f'{exc}{aide}')

        if envoyes:
            self.stdout.write(self.style.SUCCESS(f'\n✅ Email envoyé à {dest}.'))
        else:
            self.stdout.write(self.style.WARNING('\nAucun email envoyé (0 message accepté).'))
