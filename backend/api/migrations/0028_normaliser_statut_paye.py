"""Un seul statut « payé » : les paiements rattachés à l'ancien libellé
accentué 'payé' passent au statut canonique 'paye' (constants.py, seed 0004),
puis l'ancien statut est retiré s'il ne sert plus.

Seul le rattachement au statut change : montants, méthodes et dates des
paiements restent tels quels, et le journal de caisse (qui ne contient pas le
statut) n'est pas touché. Sans cette migration, les analyses de ventes et les
factures ne comptaient pas ces paiements comme payés.
Retour arrière : aucun (on ne sait plus quels paiements portaient l'ancien libellé).
"""
from django.db import migrations


def normaliser(apps, schema_editor):
    StatutPaiement = apps.get_model('api', 'StatutPaiement')
    Paiement = apps.get_model('api', 'Paiement')
    ancien = StatutPaiement.objects.filter(nom='payé').first()
    if ancien is None:
        return
    canonique, _ = StatutPaiement.objects.get_or_create(
        nom='paye', defaults={'description': 'Paiement validé'})
    Paiement.objects.filter(statut=ancien).update(statut=canonique)
    if not Paiement.objects.filter(statut=ancien).exists():
        ancien.delete()


class Migration(migrations.Migration):
    dependencies = [('api', '0027_reprise_journal_caisse')]
    operations = [migrations.RunPython(normaliser, migrations.RunPython.noop)]
