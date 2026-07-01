from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0013_add_it_center_role'),
    ]

    operations = [
        migrations.AddField(
            model_name='customtoken',
            name='last_seen',
            field=models.DateTimeField(blank=True, null=True, verbose_name='Последняя активность'),
        ),
    ]
