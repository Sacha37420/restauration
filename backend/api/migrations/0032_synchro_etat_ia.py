"""IA du lab, contrat « modal-ia » I3 v7 : état de l'activation (`building`, `error`,
`stopping`, `outdated`) gardé avec `code_erreur` quand une synchronisation échoue sur
`ai_not_ready` — pour afficher la bonne phrase et le bon lien. Ajout seul."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0031_commande_jeton_public'),
    ]

    operations = [
        migrations.AddField(
            model_name='synchrocatalogue',
            name='etat_ia',
            field=models.CharField(blank=True, default='', max_length=20),
        ),
    ]
