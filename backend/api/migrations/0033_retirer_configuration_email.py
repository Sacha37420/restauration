"""Le compte d'envoi d'emails n'est plus réglé dans l'app : il l'est dans oauth-hub (« Mon email »).

Le modèle `ConfigurationEmail` disparaît du code, mais **sa table `configuration_email` reste en
base, volontairement** (`state_operations` seulement, aucun SQL) : elle contient un mot de passe
et un nom affiché que le propriétaire n'a pas demandé de supprimer. Plus rien ne la lit ; il
décidera de la retirer. Le retour arrière retrouve la table telle quelle.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0032_synchro_etat_ia'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[migrations.DeleteModel(name='ConfigurationEmail')],
            database_operations=[],
        ),
    ]
