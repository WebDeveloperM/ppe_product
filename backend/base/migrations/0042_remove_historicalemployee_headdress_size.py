# Completes migration 0028: headdress_size was dropped from base.Employee but
# left on base_historicalemployee (NOT NULL, no default), which crashes any
# write that records Employee history. Same bug class as the item ppe_quantities
# NOT NULL crash. base_historicalemployee.headdress_size exists in every DB that
# ran 0001, so an unconditional RemoveField is safe.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('base', '0041_ppe_quantities_nullable'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='historicalemployee',
            name='headdress_size',
        ),
    ]
