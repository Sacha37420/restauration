"""Passage à l'IA du lab (chantier « modal-ia », I4) — schéma.

- `ConfigurationMistral` (table `configuration_mistral` : clé, modèle, activation) :
  retirée, après avoir été vidée par 0029. `PromptMistral` est gardé.
- `SynchroCatalogue.owner_sub` : `sub` Keycloak de la personne qui lance la
  synchronisation, au nom de laquelle le robot fournisseur paie l'IA (`on_behalf_of`).
  Vide pour les synchronisations antérieures.
- `SynchroCatalogue.code_erreur` : `ai_<code>` quand l'IA a fait échouer la
  synchronisation, vide sinon.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0029_purger_cle_ia'),
    ]

    operations = [
        migrations.DeleteModel(name='ConfigurationMistral'),
        migrations.AddField(
            model_name='synchrocatalogue',
            name='owner_sub',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
        migrations.AddField(
            model_name='synchrocatalogue',
            name='code_erreur',
            field=models.CharField(blank=True, default='', max_length=40),
        ),
    ]
