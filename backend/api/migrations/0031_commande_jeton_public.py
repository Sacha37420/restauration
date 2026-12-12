"""Jeton des commandes publiques (constat critique du chantier « modal-ia », D9).

Les routes /api/public/commandes/<id>/… agissaient sur n'importe quelle commande
désignée par son id séquentiel, sans secret. Désormais la création rend un jeton
non devinable, dont seule l'empreinte sha256 est gardée ici ; chaque route publique
suivante l'exige.

Les commandes existantes n'ont pas de jeton (NULL) : elles ne sont plus lisibles ni
modifiables par les routes publiques. Le personnel les gère comme avant.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0030_lab_ai'),
    ]

    operations = [
        migrations.AddField(
            model_name='commande',
            name='jeton_public_empreinte',
            field=models.CharField(blank=True, editable=False, max_length=64, null=True, unique=True),
        ),
    ]
