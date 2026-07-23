from django.db import migrations


ROLES_WITHOUT_EXAM_CARDS = ['it_center', 'warehouse_staff', 'user']
ROLES_WITH_EXAM_CARDS = ['admin', 'tb_manager', 'warehouse_manager']


def restrict_exam_cards(apps, schema_editor):
    RolePageAccess = apps.get_model('users', 'RolePageAccess')
    RolePageAccess.objects.filter(role__in=ROLES_WITHOUT_EXAM_CARDS).update(can_view_dashboard_exam_cards=False)
    RolePageAccess.objects.filter(role__in=ROLES_WITH_EXAM_CARDS).update(can_view_dashboard_exam_cards=True)


def revert_exam_cards(apps, schema_editor):
    RolePageAccess = apps.get_model('users', 'RolePageAccess')
    RolePageAccess.objects.filter(role__in=ROLES_WITHOUT_EXAM_CARDS).update(can_view_dashboard_exam_cards=True)


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0015_rolepageaccess_dashboard_exam_cards'),
    ]

    operations = [
        migrations.RunPython(restrict_exam_cards, revert_exam_cards),
    ]
