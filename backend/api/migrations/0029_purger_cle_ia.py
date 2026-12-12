"""Efface la clé Mistral saisie dans l'app (chantier « modal-ia », D6).

L'IA de restauration passe désormais par l'IA du lab (Modal, par oauth-hub), avec le
compte de la personne qui agit : plus aucune clé de fournisseur n'est gardée ici. La
ligne de `configuration_mistral` (clé, modèle, activation — un singleton) est supprimée
AVANT que la migration 0030 ne retire la table, pour qu'aucune clé ne survive dans une
sauvegarde prise entre les deux. Le titulaire est prévenu à part pour révoquer sa clé
chez Mistral.

Les prompts (`prompt_mistral`, modèle PromptMistral) sont gardés : ce ne sont pas des
secrets, et la page Paramétrage continue de les modifier.

Sans retour arrière possible : une clé effacée ne se reconstitue pas (le retour arrière
ne fait rien, la table recréée par 0030 reste vide).
"""
from django.db import migrations


def purger(apps, schema_editor):
    # Suppression directe (aucun signal, aucune cascade) : la valeur chiffrée n'est
    # jamais lue ni déchiffrée.
    apps.get_model('api', 'ConfigurationMistral')._base_manager.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0028_normaliser_statut_paye'),
    ]

    operations = [
        migrations.RunPython(purger, migrations.RunPython.noop),
    ]
