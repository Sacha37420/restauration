"""Appels à l'IA du robot de catalogue, et client partagé par tous les usages.

Depuis le chantier « modal-ia » (I3, I4), tous les usages (robot fournisseur, génération
de recettes, événements) passent par le client commun `lab_ai.chat` : l'IA du lab
(Modal, par oauth-hub), avec le compte de la personne qui agit. Plus aucune clé de
fournisseur n'est saisie, stockée ni déchiffrée dans restauration. Le nom du module
reste, comme celui de `PromptMistral` : les prompts gardés en base y sont rattachés.

Qui paie (D1) — exactement l'un des deux, passé tel quel à `lab_ai.chat` :
- `user_token`   : jeton Keycloak brut de la requête (vue appelée par la personne) ;
- `on_behalf_of` : `sub` de la personne qui a lancé la synchronisation (robot
  fournisseur, qui tourne dans un thread après la fin de la requête).

Les prompts ne sont pas écrits ici : ils vivent dans prompts.py (valeurs par défaut)
et peuvent être surchargés depuis la page Paramétrage (modèle PromptMistral). On les
relit à CHAQUE appel : une modification du prompt prend effet immédiatement.

Toute erreur de l'IA est une `lab_ai.LabAIError` (une réponse qui n'est pas un objet
JSON, ou tronquée, devient `bad_response`) ; une vue la rend par
`Response(exc.as_dict(), status=exc.status)`, le robot en garde code et état
dans sa synchronisation (`code_erreur`, `etat_ia`).
"""
import json

from . import lab_ai, prompts
from .models import PromptMistral

# Une recette, ou le rattachement d'un lot de 25 produits, tient largement là-dedans.
MAX_TOKENS = 4096

# Le modèle doit rendre un objet JSON ; la forme détaillée est décrite dans chaque prompt
# (modifiable), et relue par l'appelant.
FORMAT_OBJET = {
    'type': 'json_schema',
    'json_schema': {'name': 'reponse', 'schema': {'type': 'object'}},
}


class RobotErreur(Exception):
    """Échec du robot qui n'est pas une erreur de l'IA (site, sélecteurs, navigation)."""


def completer(prompt_systeme, message, *, user_token=None, on_behalf_of=None):
    """Appelle le modèle `chat` de l'app et renvoie l'objet JSON de sa réponse."""
    reponse = lab_ai.chat(
        [
            {'role': 'system',
             'content': f'{prompt_systeme}\n\nRéponds uniquement par un objet JSON.'},
            {'role': 'user', 'content': message},
        ],
        response_format=FORMAT_OBJET,
        max_tokens=MAX_TOKENS,
        temperature=0,      # on veut un comportement reproductible, pas créatif
        user_token=user_token,
        on_behalf_of=on_behalf_of,
    )
    # Tronquée : le JSON est incomplet, inutile d'essayer de le lire.
    if reponse['finish_reason'] == 'length':
        raise lab_ai.LabAIError('bad_response')
    try:
        data = json.loads(reponse['content'] or '')
    except (TypeError, ValueError):
        raise lab_ai.LabAIError('bad_response') from None
    if not isinstance(data, dict):
        raise lab_ai.LabAIError('bad_response')
    return data


def _demander(usage, url, html_elague, indice='', **qui):
    message = f'URL : {url}\n'
    if indice:
        message += f'Remarque : {indice}\n'
    message += f'\nHTML de la page (élagué) :\n{html_elague}'
    return completer(PromptMistral.texte(usage), message, **qui)


def analyser_obstacles(url, html_elague, indice='', **qui):
    """Étape 0 — qu'est-ce qui empêche de lire la page (cookies, magasin, âge, modale) ?"""
    return _demander(prompts.ROBOT_OBSTACLES, url, html_elague, indice, **qui)


def analyser_connexion(url, html_elague, indice='', **qui):
    """Étape 1 — où et comment se connecter ?"""
    return _demander(prompts.ROBOT_CONNEXION, url, html_elague, indice, **qui)


def analyser_navigation(url, html_elague, indice='', **qui):
    """Étape 2 — comment atteindre la liste des produits ?"""
    return _demander(prompts.ROBOT_NAVIGATION, url, html_elague, indice, **qui)


def analyser_extraction(url, html_elague, indice='', **qui):
    """Étape 3 — comment extraire les produits et passer à la page suivante ?"""
    return _demander(prompts.ROBOT_EXTRACTION, url, html_elague, indice, **qui)


def rapprocher_produits(produits, ingredients, unites, **qui):
    """Étape 4 — à quel ingrédient rattacher chaque produit rapporté ?

    `produits` : [{'id', 'libelle', 'marque', 'conditionnement'}]
    `ingredients` : ['Tomate (g)', 'Oeuf (pièce)', …] — la nomenclature à imiter
    `unites` : ['g', 'kg', 'L', 'pièce', …]
    """
    message = (
        f'Ingrédients existants : {json.dumps(ingredients, ensure_ascii=False)}\n'
        f'Unités autorisées : {json.dumps(unites, ensure_ascii=False)}\n\n'
        f'Produits à rattacher :\n{json.dumps(produits, ensure_ascii=False, indent=1)}'
    )
    return completer(PromptMistral.texte(prompts.ROBOT_RAPPROCHEMENT), message, **qui)
