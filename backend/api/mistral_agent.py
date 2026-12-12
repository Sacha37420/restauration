"""Appel à l'IA du lab pour proposer les événements impactant la
fréquentation d'une ville sur un mois/une année. Renvoie une liste de dicts
(non enregistrés — l'utilisateur valide avant sauvegarde).

Passe par le client partagé (`robot_mistral.completer` → `lab_ai.chat`, chantier
« modal-ia ») avec le jeton de la personne qui demande, et par le prompt modifiable
en Paramétrage. Une erreur de l'IA remonte telle quelle (`lab_ai.LabAIError`) ; une
réponse dont la forme n'est pas celle attendue devient `bad_response`.
"""
from . import lab_ai, prompts
from .models import PromptMistral
from .robot_mistral import completer


def proposer_evenements(ville: str, mois, annee: int, *, user_token) -> list[dict]:
    periode = f'mois {mois} année {annee}' if mois else f'année {annee}'
    message = f'Ville: {ville}\nPériode: {periode}'

    data = completer(PromptMistral.texte(prompts.EVENEMENTS), message, user_token=user_token)
    try:
        return _lire(data, ville)
    except (AttributeError, TypeError, ValueError):
        raise lab_ai.LabAIError('bad_response') from None


def _lire(data, ville):
    if not isinstance(data.get('evenements', []), list):
        raise ValueError('evenements')
    evenements = []
    for e in data.get('evenements', []):
        evenements.append({
            'ville': ville,
            'titre': e.get('titre', ''),
            'date_debut': e.get('date_debut'),
            'date_fin': e.get('date_fin') or e.get('date_debut'),
            'surplus_frequentation': int(e.get('surplus_frequentation') or 0),
            'confiance': e.get('confiance', ''),
            'source': 'mistral',
        })
    return evenements
