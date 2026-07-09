from django.db import migrations, models


def split_tb_manager_dashboard_cards(apps, schema_editor):
    RolePageAccess = apps.get_model('users', 'RolePageAccess')

    RolePageAccess.objects.update_or_create(
        role='tb_manager',
        defaults={
            'can_view_dashboard': True,
            'can_view_ppe_arrival': False,
            'can_view_statistics': False,
            'can_view_settings': True,
            'can_view_dashboard_due_cards': False,
            'can_view_dashboard_exam_cards': True,
            'can_export_dashboard_excel': True,
            'can_delete_employee': False,
            'can_view_employee_ppe_tab': True,
            'can_manage_face_id_control': False,
            'can_submit_ppe_arrival': False,
        },
    )


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0014_customtoken_last_seen'),
    ]

    operations = [
        migrations.AddField(
            model_name='rolepageaccess',
            name='can_view_dashboard_exam_cards',
            field=models.BooleanField(default=True),
        ),
        migrations.RunPython(split_tb_manager_dashboard_cards, noop),
    ]
