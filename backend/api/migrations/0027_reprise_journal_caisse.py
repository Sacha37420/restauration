"""Reprise de l'existant : une écriture d'encaissement par paiement déjà
« payé » (libellé 'paye' ou ancien 'payé') avant l'ouverture du journal (lot 5), dans l'ordre chronologique des
paiements, horodatée à la reprise et marquée comme telle dans `motif`.

Sans elle, `verifier_chaine_caisse` signalerait chaque ancien paiement comme
« payé sans écriture ». Rejouable : un paiement déjà repris est sauté.
Retour arrière : aucun (le journal ne se vide pas) — la migration inverse ne
fait rien.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db import migrations
from django.utils import timezone

MOTIF = "reprise de l'existant à l'ouverture du journal (lot 5)"
AUTEUR = 'reprise'


def reprendre(apps, schema_editor):
    from api.caisse import GENESE, empreinte_de

    Paiement = apps.get_model('api', 'Paiement')
    EcritureCaisse = apps.get_model('api', 'EcritureCaisse')
    LigneCommande = apps.get_model('api', 'LigneCommande')
    cent = Decimal('0.01')

    def q(v):
        return Decimal(v).quantize(cent, rounding=ROUND_HALF_UP)

    deja = set(EcritureCaisse.objects.filter(type='encaissement')
               .values_list('paiement_id', flat=True))
    derniere = EcritureCaisse.objects.order_by('-sequence').first()
    sequence = derniere.sequence if derniere else 0
    precedente = derniere.empreinte if derniere else GENESE
    maintenant = timezone.now()

    for p in Paiement.objects.filter(statut__nom__in=('paye', 'payé')).order_by('created_at', 'pk'):
        if p.pk in deja:
            continue
        lignes = []
        for l in LigneCommande.objects.filter(commande_id=p.commande_id).select_related('plat').order_by('pk'):
            taux = Decimal(l.plat.taux_tva)
            total = q(l.quantite * l.prix_unitaire_snapshot)
            lignes.append({
                'plat_id': l.plat_id, 'plat': l.plat.nom, 'quantite': l.quantite,
                'prix_unitaire_ttc': f'{q(l.prix_unitaire_snapshot)}', 'taux_tva': f'{q(taux)}',
                'total_ttc': f'{total}', 'tva': f'{q(total * taux / (Decimal(100) + taux))}',
            })
        total = sum((Decimal(l['total_ttc']) for l in lignes), Decimal(0))
        tva = sum((Decimal(l['tva']) for l in lignes), Decimal(0))
        montant = q(p.montant)
        sequence += 1
        v = {
            'sequence': sequence, 'type': 'encaissement', 'commande_id': p.commande_id,
            'paiement_id': p.pk, 'ecriture_annulee_id': None,
            'montant_ttc': montant, 'montant_tva': q(tva * montant / total) if total else Decimal('0.00'),
            'methode': p.methode, 'auteur': AUTEUR, 'motif': MOTIF, 'lignes': lignes,
            'horodatage': maintenant, 'empreinte_precedente': precedente,
        }
        empreinte = empreinte_de(v)
        # Modèle historique : ni save() ni manager personnalisés, insertion directe.
        EcritureCaisse.objects.create(
            sequence=sequence, type='encaissement', commande_id=p.commande_id, paiement_id=p.pk,
            montant_ttc=v['montant_ttc'], montant_tva=v['montant_tva'], methode=p.methode,
            auteur=AUTEUR, motif=MOTIF, lignes=lignes, horodatage=maintenant,
            empreinte_precedente=precedente, empreinte=empreinte,
        )
        precedente = empreinte


class Migration(migrations.Migration):
    dependencies = [('api', '0026_journal_caisse')]
    operations = [migrations.RunPython(reprendre, migrations.RunPython.noop)]
