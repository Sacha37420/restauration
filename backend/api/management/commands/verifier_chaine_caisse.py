"""Vérifie le journal de caisse (séquence, chaînage, empreintes, paiements
payés sans écriture). Code de sortie 1 à la première rupture."""
import sys

from django.core.management.base import BaseCommand

from api.caisse import verifier_chaine


class Command(BaseCommand):
    help = 'Vérifie la chaîne du journal de caisse (lot 5).'

    def handle(self, *args, **options):
        r = verifier_chaine()
        if r['ok']:
            self.stdout.write(self.style.SUCCESS(
                f"Journal de caisse intègre : {r['nb_ecritures']} écriture(s)."))
            return
        rup = r['rupture']
        where = f"écriture n° {rup['sequence']}" if rup['sequence'] else 'hors chaîne'
        self.stderr.write(self.style.ERROR(
            f"Rupture ({where}) après {r['nb_ecritures']} écriture(s) valide(s) : {rup['raison']}"))
        sys.exit(1)
