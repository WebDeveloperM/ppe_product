from django.db import migrations, models


# Interchangeable products requested by the warehouse: an employee who got either
# variant must wait for the next issue of the whole group.
INITIAL_ISSUE_GROUPS = {
    'Мужской костюм с брюками': [
        'Мужской костюм с брюками (ИТР)',
        'Мужской костюм с брюками (рабочий)',
    ],
    'Обувь мужская': [
        'Обувь (мужская | ИТР)',
        'Обувь (мужская | рабочий)',
    ],
}


def _name_key(value):
    return ' '.join(str(value or '').replace('|', ' | ').lower().split())


def assign_initial_issue_groups(apps, schema_editor):
    PPEProduct = apps.get_model('base', 'PPEProduct')
    group_by_name = {
        _name_key(name): group
        for group, names in INITIAL_ISSUE_GROUPS.items()
        for name in names
    }
    for product in PPEProduct.objects.filter(issue_group='').only('id', 'name'):
        group = group_by_name.get(_name_key(product.name))
        if group:
            PPEProduct.objects.filter(pk=product.pk).update(issue_group=group)


class Migration(migrations.Migration):

    dependencies = [
        ('base', '0043_employeeppecard'),
    ]

    operations = [
        migrations.AddField(
            model_name='ppeproduct',
            name='issue_group',
            field=models.CharField(
                blank=True,
                db_index=True,
                default='',
                help_text='СИЗ с одинаковой группой взаимозаменяемы: следующая выдача любого из них считается от последней выдачи любого СИЗ этой группы.',
                max_length=255,
                verbose_name='Группа выдачи',
            ),
        ),
        migrations.RunPython(assign_initial_issue_groups, migrations.RunPython.noop),
    ]
