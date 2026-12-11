import re

from django.db import migrations


# 0044 matched product names literally, so a variant typed slightly differently
# (other separator instead of "|", extra spaces, Latin look-alike letters...) stayed
# ungrouped. Match again on the letters only, ignoring the ИТР / рабочий variant.
GROUP_BY_BASE_KEY = {
    'мужскойкостюмсбрюками': 'Мужской костюм с брюками',
    'обувьмужская': 'Обувь мужская',
}

_LATIN_LOOKALIKES = str.maketrans('aceopxykmthb', 'асеорхукмтнв')
_VARIANT_RE = re.compile(r'итр|рабоч[а-я]*')


def base_key(name):
    """'Обувь (мужская | ИТР)' -> 'обувьмужская'; None when no ИТР/рабочий variant."""
    text = str(name or '').lower().replace('ё', 'е').translate(_LATIN_LOOKALIKES)
    if not _VARIANT_RE.search(text):
        return None
    return re.sub(r'[^а-я0-9]+', '', _VARIANT_RE.sub(' ', text))


def assign_issue_groups_loosely(apps, schema_editor):
    PPEProduct = apps.get_model('base', 'PPEProduct')
    for product in PPEProduct.objects.filter(issue_group='').only('id', 'name'):
        group = GROUP_BY_BASE_KEY.get(base_key(product.name))
        if group:
            PPEProduct.objects.filter(pk=product.pk).update(issue_group=group)


class Migration(migrations.Migration):

    dependencies = [
        ('base', '0044_ppeproduct_issue_group'),
    ]

    operations = [
        migrations.RunPython(assign_issue_groups_loosely, migrations.RunPython.noop),
    ]
