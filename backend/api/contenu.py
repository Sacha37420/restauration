"""Contenu d'un conditionnement, lu dans le texte du produit (« 75cl », « 12x33cl », « Carton 5 kg »).

Le robot ne demande plus à l'IA de convertir : elle notait 75 cl « 750 cL » une fois sur deux.
Une quantité fausse est pire qu'une quantité absente : au moindre doute, on rend None.
"""
import re
from decimal import Decimal

# unité → (grandeur, facteur vers l'unité de référence : g ou mL)
MESURES = {
    'kg': ('masse', Decimal(1000)), 'g': ('masse', Decimal(1)), 'mg': ('masse', Decimal('0.001')),
    'l': ('volume', Decimal(1000)), 'cl': ('volume', Decimal(10)), 'ml': ('volume', Decimal(1)),
}

_RE_MESURE = re.compile(
    r'(?<![\d.,])(?:(?P<avant>\d+)\s*[x×*]\s*)?'
    r'(?P<nombre>\d+(?:[.,]\d+)?)\s*(?P<unite>kg|mg|g|cl|ml|l)(?![a-zà-ÿ0-9/])'
    r'(?:\s*[x×*]\s*(?P<apres>\d+)(?![\d.,]|\s*(?:kg|mg|g|cl|ml|l)\b))?',
    re.IGNORECASE)

# « pack de 6 », « x12 », « lot 3 » : un nombre d'unités que la mesure n'inclut pas.
_RE_COMPTE = re.compile(
    r'(?:\b(?:pack|lot|colis|carton|caisse|coffret|plateau|par)\b\D{0,4}|[x×*]\s*)\d+'
    r'|\b\d+\s*(?:[x×*]|bouteilles?|canettes?|sachets?|pi[eè]ces?|plaquettes?|bo[iî]tes?|unit[eé]s?)',
    re.IGNORECASE)


def mesurable(unite_nom):
    return (unite_nom or '').lower() in MESURES


def _lire(texte):
    """(mesures distinctes, reste du texte) — chaque mesure : (grandeur, quantité de référence)."""
    trouvees = set()
    for m in _RE_MESURE.finditer(texte):
        grandeur, facteur = MESURES[m['unite'].lower()]
        total = Decimal(m['nombre'].replace(',', '.')) * facteur
        total *= int(m['avant'] or 1) * int(m['apres'] or 1)
        trouvees.add((grandeur, total))
    return trouvees, _RE_MESURE.sub(' ', texte)


def contenu(libelle, conditionnement, unite_nom):
    """Quantité d'UN conditionnement dans l'unité `unite_nom` (masse ou volume), ou None.

    Le conditionnement fait foi ; le libellé ne sert que s'il ne porte aucun nombre. Plusieurs
    mesures différentes, un nombre d'unités à part ou une autre grandeur : on ne tranche pas.
    """
    if not mesurable(unite_nom):
        return None
    mesures, reste = _lire(conditionnement or '')
    if mesures:
        if re.search(r'\d', reste):
            return None
    else:
        if re.search(r'\d', reste):
            return None
        mesures, reste = _lire(libelle or '')
        if _RE_COMPTE.search(reste):
            return None
    if len(mesures) != 1:
        return None
    grandeur, total = mesures.pop()
    voulue, facteur = MESURES[unite_nom.lower()]
    if grandeur != voulue or total <= 0:
        return None
    return total / facteur
