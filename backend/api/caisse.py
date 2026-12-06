"""Journal de caisse chaîné (lot 5 — auto-attestation, conditions I et S).

Chaque encaissement (paiement passé à « payé ») et chaque annulation ajoute
une `EcritureCaisse` :

- numéro de séquence continu (1, 2, 3…) ;
- contenu figé (montants, TVA, méthode, auteur, motif, lignes, horodatage) ;
- empreinte SHA-256 de ce contenu ET de l'empreinte de l'écriture précédente
  (`GENESE` pour la première).

Modifier, réordonner ou supprimer une écriture en base casse la chaîne :
`verifier_chaine()` rend la première rupture. Une annulation n'efface rien :
c'est une écriture inverse (montants négatifs) qui pointe l'encaissement annulé.

`empreinte_de()` ne dépend que d'un dict de valeurs : la migration de reprise
de l'existant l'appelle avec les modèles historiques.
"""
from __future__ import annotations

import hashlib
import json
from datetime import timezone as dt_timezone
from decimal import Decimal, ROUND_HALF_UP

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import constants

GENESE = '0' * 64
_CENT = Decimal('0.01')


def _q(valeur) -> Decimal:
    return Decimal(valeur).quantize(_CENT, rounding=ROUND_HALF_UP)


# ── Empreinte ────────────────────────────────────────────────────────────────

def contenu_canonique(v: dict) -> str:
    """Sérialisation stable : clés triées, montants en texte à 2 décimales,
    horodatage ISO 8601 UTC à la microseconde."""
    horodatage = v['horodatage']
    if hasattr(horodatage, 'astimezone'):
        horodatage = horodatage.astimezone(dt_timezone.utc).isoformat(timespec='microseconds')
    donnees = {
        'sequence': int(v['sequence']),
        'type': v['type'],
        'commande_id': int(v['commande_id']),
        'paiement_id': int(v['paiement_id']) if v.get('paiement_id') else None,
        'ecriture_annulee_id': int(v['ecriture_annulee_id']) if v.get('ecriture_annulee_id') else None,
        'montant_ttc': f"{_q(v['montant_ttc'])}",
        'montant_tva': f"{_q(v['montant_tva'])}",
        'methode': v.get('methode') or '',
        'auteur': v.get('auteur') or '',
        'motif': v.get('motif') or '',
        'lignes': v.get('lignes') or [],
        'horodatage': horodatage,
        'empreinte_precedente': v['empreinte_precedente'],
    }
    return json.dumps(donnees, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def empreinte_de(v: dict) -> str:
    return hashlib.sha256(contenu_canonique(v).encode('utf-8')).hexdigest()


def _valeurs(e) -> dict:
    return {
        'sequence': e.sequence, 'type': e.type, 'commande_id': e.commande_id,
        'paiement_id': e.paiement_id, 'ecriture_annulee_id': e.ecriture_annulee_id,
        'montant_ttc': e.montant_ttc, 'montant_tva': e.montant_tva,
        'methode': e.methode, 'auteur': e.auteur, 'motif': e.motif,
        'lignes': e.lignes, 'horodatage': e.horodatage,
        'empreinte_precedente': e.empreinte_precedente,
    }


# ── Lignes et TVA ────────────────────────────────────────────────────────────

def lignes_figees(commande) -> list[dict]:
    """Détail des lignes au moment de l'encaissement. Prix TTC ; la TVA de
    chaque ligne vient du taux du plat (TTC × t / (100 + t))."""
    lignes = []
    for l in commande.lignes_commande.select_related('plat').order_by('pk'):
        taux = Decimal(l.plat.taux_tva)
        total = _q(l.quantite * l.prix_unitaire_snapshot)
        tva = _q(total * taux / (Decimal(100) + taux))
        lignes.append({
            'plat_id': l.plat_id, 'plat': l.plat.nom, 'quantite': l.quantite,
            'prix_unitaire_ttc': f'{_q(l.prix_unitaire_snapshot)}',
            'taux_tva': f'{_q(taux)}', 'total_ttc': f'{total}', 'tva': f'{tva}',
        })
    return lignes


def _tva_au_prorata(lignes: list[dict], montant_ttc: Decimal) -> Decimal:
    """TVA des lignes, ramenée au montant réellement encaissé s'il diffère."""
    total = sum((Decimal(l['total_ttc']) for l in lignes), Decimal(0))
    tva = sum((Decimal(l['tva']) for l in lignes), Decimal(0))
    if not total:
        return Decimal('0.00')
    return _q(tva * montant_ttc / total)


# ── Ajout ────────────────────────────────────────────────────────────────────

def _ajouter(**champs):
    from .models import EcritureCaisse
    for tentative in range(3):
        try:
            with transaction.atomic():
                derniere = (EcritureCaisse.objects.select_for_update()
                            .order_by('-sequence').first())
                e = EcritureCaisse(
                    sequence=(derniere.sequence + 1) if derniere else 1,
                    empreinte_precedente=derniere.empreinte if derniere else GENESE,
                    horodatage=champs.pop('horodatage', None) or timezone.now(),
                    **champs,
                )
                e.empreinte = empreinte_de(_valeurs(e))
                e.save(force_insert=True)
                return e
        except IntegrityError:
            # Deux encaissements simultanés sur une chaîne vide (rien à
            # verrouiller) : la contrainte unique a tranché, on recommence.
            if tentative == 2:
                raise


def enregistrer_encaissement(paiement, auteur: str):
    """Écriture d'encaissement d'un paiement « payé ». Idempotent : un
    paiement n'a jamais qu'une écriture d'encaissement."""
    from .models import EcritureCaisse
    existante = EcritureCaisse.objects.filter(
        paiement=paiement, type=EcritureCaisse.TYPE_ENCAISSEMENT).first()
    if existante:
        return existante
    lignes = lignes_figees(paiement.commande)
    montant = _q(paiement.montant)
    return _ajouter(
        type=EcritureCaisse.TYPE_ENCAISSEMENT, commande_id=paiement.commande_id,
        paiement=paiement, montant_ttc=montant,
        montant_tva=_tva_au_prorata(lignes, montant),
        methode=paiement.methode, auteur=auteur or '', lignes=lignes,
    )


class AnnulationImpossible(Exception):
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


def annuler_encaissement(commande, auteur: str, motif: str):
    """Écriture inverse de l'encaissement de `commande` ; l'original reste."""
    from .models import EcritureCaisse
    with transaction.atomic():
        origine = (EcritureCaisse.objects.select_for_update()
                   .filter(commande=commande, type=EcritureCaisse.TYPE_ENCAISSEMENT)
                   .order_by('-sequence').first())
        if origine is None:
            raise AnnulationImpossible('Aucun encaissement à annuler pour cette commande.', 'absent')
        if EcritureCaisse.objects.filter(ecriture_annulee=origine).exists():
            raise AnnulationImpossible('Cet encaissement est déjà annulé.', 'deja_annule')
        lignes = [
            {**l, 'quantite': -l['quantite'], 'total_ttc': f"{-Decimal(l['total_ttc'])}",
             'tva': f"{-Decimal(l['tva'])}"}
            for l in origine.lignes
        ]
        return _ajouter(
            type=EcritureCaisse.TYPE_ANNULATION, commande_id=origine.commande_id,
            paiement=origine.paiement, ecriture_annulee=origine,
            montant_ttc=-origine.montant_ttc, montant_tva=-origine.montant_tva,
            methode=origine.methode, auteur=auteur or '', motif=motif, lignes=lignes,
        )


def est_close(commande) -> bool:
    """Close = encaissée (écriture au journal, ou paiement « payé »)."""
    from .models import EcritureCaisse, Paiement
    return (EcritureCaisse.objects.filter(commande=commande).exists()
            or Paiement.objects.filter(commande=commande,
                                       statut__nom__in=constants.STATUTS_PAIEMENT_PAYE).exists())


# ── Vérification ─────────────────────────────────────────────────────────────

def verifier_chaine() -> dict:
    """Parcourt le journal dans l'ordre des séquences. Rend
    {'ok', 'nb_ecritures', 'rupture'} ; `rupture` décrit la première anomalie."""
    from .models import EcritureCaisse, Paiement
    precedente = GENESE
    attendu = 1
    nb = 0
    for e in EcritureCaisse.objects.order_by('sequence').iterator():
        nb += 1
        if e.sequence != attendu:
            return _rupture(nb - 1, e.sequence,
                            f'séquence {attendu} manquante (trouvé {e.sequence})')
        if e.empreinte_precedente != precedente:
            return _rupture(nb - 1, e.sequence,
                            "chaînage rompu : l'empreinte précédente ne correspond pas")
        if empreinte_de(_valeurs(e)) != e.empreinte:
            return _rupture(nb - 1, e.sequence, 'contenu altéré : empreinte recalculée différente')
        precedente = e.empreinte
        attendu += 1

    # Un encaissement sans écriture : écriture supprimée (y compris la dernière
    # de la chaîne, que le chaînage seul ne voit pas) ou paiement forcé à « payé ».
    orphelin = (Paiement.objects.filter(statut__nom__in=constants.STATUTS_PAIEMENT_PAYE)
                .exclude(ecritures_caisse__type=EcritureCaisse.TYPE_ENCAISSEMENT)
                .order_by('pk').first())
    if orphelin:
        return _rupture(nb, None, f'paiement n° {orphelin.pk} payé sans écriture d\'encaissement')
    return {'ok': True, 'nb_ecritures': nb, 'rupture': None}


def _rupture(nb_valides: int, sequence, raison: str) -> dict:
    return {'ok': False, 'nb_ecritures': nb_valides,
            'rupture': {'sequence': sequence, 'raison': raison}}
