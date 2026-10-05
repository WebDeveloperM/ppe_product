from django.utils.timezone import now
from rest_framework.authtoken.models import Token
from datetime import timedelta
from django.db import models
from django.conf import settings



WAREHOUSE_PRESENCE_SECONDS = 60

class CustomToken(Token):
    expires_at = models.DateTimeField(null=True, blank=True)
    last_seen = models.DateTimeField(null=True, blank=True, verbose_name='Последняя активность')

    @staticmethod
    def get_session_ttl():
        ttl_seconds = int(getattr(settings, 'TOKEN_SESSION_TTL_SECONDS', 7200) or 7200)
        return timedelta(seconds=ttl_seconds)

    def save(self, *args, **kwargs):
        if not self.expires_at:
            self.expires_at = now() + self.get_session_ttl()
        return super().save(*args, **kwargs)

    def is_expired(self):
        session_deadline = self.created + self.get_session_ttl()
        if self.expires_at:
            session_deadline = min(session_deadline, self.expires_at)
        return now() > session_deadline


class Role(models.Model):
    """Admin-editable catalogue of roles.

    The six built-in roles are seeded as is_system=True by migration 0017 and
    stay referenced by name from the UserRole.* constants below, so they can be
    renamed but never deleted. Everything a role is actually allowed to do lives
    in RolePageAccess, which is why a role created at runtime needs no code
    change to become useful.
    """
    code = models.CharField(max_length=32, unique=True, verbose_name='Код роли')
    label = models.CharField(max_length=100, verbose_name='Название')
    is_system = models.BooleanField(default=False, verbose_name='Системная роль')
    sort_order = models.PositiveIntegerField(default=100, verbose_name='Порядок сортировки')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Роль'
        verbose_name_plural = 'Роли'
        ordering = ['sort_order', 'label']

    def __str__(self):
        return f'{self.label} ({self.code})'


class UserRole(models.Model):
    ADMIN = 'admin'
    IT_CENTER = 'it_center'
    WAREHOUSE_MANAGER = 'warehouse_manager'
    WAREHOUSE_STAFF = 'warehouse_staff'
    TB_MANAGER = 'tb_manager'
    USER = 'user'

    # Seed data for the Role table and the fallback used before it is populated.
    ROLE_CHOICES = (
        (ADMIN, 'Админ'),
        (IT_CENTER, 'IT Center'),
        (WAREHOUSE_MANAGER, 'Складской менеджер'),
        (WAREHOUSE_STAFF, 'Складской рабочий'),
        (TB_MANAGER, 'ТБ менеджер'),
        (USER, 'Обычный пользователь'),
    )

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='role_profile')
    role = models.CharField(max_length=32, default=USER)
    base_avatar = models.ImageField(upload_to='user_avatars/', null=True, blank=True, verbose_name='Базовый аватар')
    employee_slug = models.CharField(max_length=255, null=True, blank=True, verbose_name='Slug сотрудника из employee_service')
    face_id_required = models.BooleanField(default=True, verbose_name='Требуется Face ID при входе')

    def __str__(self):
        return f"{self.user.username}: {self.role}"

    def get_role_display(self):
        """Replaces the accessor Django generated while `role` had `choices`.

        Reads the label from the Role catalogue so roles added at runtime show
        their name too, and falls back to the raw code for anything unknown.
        """
        return get_role_labels().get(normalize_role_code(self.role), self.role)


def normalize_role_code(value):
    return str(value or '').strip().lower()


def get_role_choices():
    """(code, label) pairs for forms and serializers.

    Falls back to the built-ins while the Role table does not exist yet (initial
    migrate) or has not been seeded, so importing this module never depends on
    database state.
    """
    try:
        rows = list(Role.objects.values_list('code', 'label'))
    except Exception:
        rows = []
    return tuple(rows) if rows else UserRole.ROLE_CHOICES


def get_valid_role_codes():
    return {code for code, _ in get_role_choices()}


def get_role_labels():
    return dict(get_role_choices())


def get_effective_user_role(user):
    if not user or not user.is_authenticated:
        return UserRole.USER

    if user.is_superuser:
        return UserRole.ADMIN

    user_id = getattr(user, 'pk', None)
    if not user_id:
        return UserRole.USER

    profile = UserRole.objects.filter(user_id=user_id).only('role').first()
    if profile is None:
        profile, _ = UserRole.objects.get_or_create(user_id=user_id)

    # Role codes are validated where they get assigned, so the stored value is
    # trusted here - re-checking it against the catalogue would add a query to
    # the hottest path in the API.
    return normalize_role_code(profile.role) or UserRole.USER


ROLE_PAGE_ACCESS_FIELD_MAP = {
    'dashboard': 'can_view_dashboard',
    'ppe_arrival': 'can_view_ppe_arrival',
    'statistics': 'can_view_statistics',
    'settings': 'can_view_settings',
}

ROLE_FEATURE_ACCESS_FIELD_MAP = {
    'dashboard_due_cards': 'can_view_dashboard_due_cards',
    'dashboard_exam_cards': 'can_view_dashboard_exam_cards',
    'dashboard_export_excel': 'can_export_dashboard_excel',
    'dashboard_delete_employee': 'can_delete_employee',
    'employee_ppe_tab': 'can_view_employee_ppe_tab',
    'face_id_control': 'can_manage_face_id_control',
    'ppe_arrival_intake': 'can_submit_ppe_arrival',
    'modify_data': 'can_modify_data',
    'manage_employees': 'can_manage_employees',
    'manage_ppe_norms': 'can_manage_ppe_norms',
    'manage_exam_norms': 'can_manage_exam_norms',
    'manage_ppe_products': 'can_manage_ppe_products',
    'add_issue_history': 'can_add_issue_history',
    'manage_employee_photo': 'can_manage_employee_photo',
    'daily_ppe_issued': 'can_view_daily_ppe_issued',
    'base_image_logs': 'can_view_base_image_logs',
}

# Baseline every role starts from - also what a role created at runtime gets
# until an admin opens the page-access settings and grants it more.
DEFAULT_PAGE_ACCESS = {
    'dashboard': True,
    'ppe_arrival': False,
    'statistics': False,
    'settings': False,
}

DEFAULT_FEATURE_ACCESS = {
    'dashboard_due_cards': True,
    'dashboard_exam_cards': False,
    'dashboard_export_excel': True,
    'dashboard_delete_employee': False,
    'employee_ppe_tab': True,
    'face_id_control': False,
    'ppe_arrival_intake': False,
    'modify_data': False,
    'manage_employees': False,
    'manage_ppe_norms': False,
    'manage_exam_norms': False,
    'manage_ppe_products': False,
    'add_issue_history': False,
    'manage_employee_photo': False,
    'daily_ppe_issued': False,
    'base_image_logs': False,
}

# Per-role deltas on top of the baselines above. Only the built-in roles appear
# here; anything else (including roles added at runtime) uses the baseline.
BUILTIN_PAGE_ACCESS_OVERRIDES = {
    UserRole.ADMIN: {'ppe_arrival': True, 'statistics': True, 'settings': True},
    UserRole.IT_CENTER: {'ppe_arrival': True, 'statistics': True, 'settings': True},
    UserRole.WAREHOUSE_MANAGER: {'ppe_arrival': True, 'statistics': True, 'settings': True},
    UserRole.WAREHOUSE_STAFF: {'ppe_arrival': True, 'statistics': True, 'settings': True},
    UserRole.TB_MANAGER: {'settings': True},
}

BUILTIN_FEATURE_ACCESS_OVERRIDES = {
    UserRole.ADMIN: {key: True for key in DEFAULT_FEATURE_ACCESS},
    UserRole.IT_CENTER: {
        'dashboard_delete_employee': True,
        'ppe_arrival_intake': True,
        'modify_data': True,
        'manage_employees': True,
    },
    UserRole.WAREHOUSE_MANAGER: {
        'dashboard_exam_cards': True,
        'face_id_control': True,
        'manage_exam_norms': True,
        'daily_ppe_issued': True,
        'base_image_logs': True,
    },
    UserRole.WAREHOUSE_STAFF: {
        'ppe_arrival_intake': True,
        'modify_data': True,
        'manage_ppe_norms': True,
        'add_issue_history': True,
        'manage_employee_photo': True,
        'daily_ppe_issued': True,
        'base_image_logs': True,
    },
    UserRole.TB_MANAGER: {
        'dashboard_due_cards': False,
        'dashboard_exam_cards': True,
        'manage_exam_norms': True,
    },
}


def get_default_page_access(role):
    normalized_role = normalize_role_code(role) or UserRole.USER
    access = dict(DEFAULT_PAGE_ACCESS)
    access.update(BUILTIN_PAGE_ACCESS_OVERRIDES.get(normalized_role, {}))
    return access


def get_default_feature_access(role):
    normalized_role = normalize_role_code(role) or UserRole.USER
    access = dict(DEFAULT_FEATURE_ACCESS)
    access.update(BUILTIN_FEATURE_ACCESS_OVERRIDES.get(normalized_role, {}))
    return access


class RolePageAccess(models.Model):
    role = models.CharField(max_length=32, unique=True)
    can_view_dashboard = models.BooleanField(default=True)
    can_view_ppe_arrival = models.BooleanField(default=False)
    can_view_statistics = models.BooleanField(default=False)
    can_view_settings = models.BooleanField(default=False)
    can_view_dashboard_due_cards = models.BooleanField(default=True)
    can_view_dashboard_exam_cards = models.BooleanField(default=True)
    can_add_employee = models.BooleanField(default=False)
    can_export_dashboard_excel = models.BooleanField(default=True)
    can_edit_employee = models.BooleanField(default=False)
    can_delete_employee = models.BooleanField(default=False)
    can_view_employee_ppe_tab = models.BooleanField(default=True)
    can_manage_face_id_control = models.BooleanField(default=False)
    can_submit_ppe_arrival = models.BooleanField(default=False)
    can_modify_data = models.BooleanField(default=False)
    can_manage_employees = models.BooleanField(default=False)
    can_manage_ppe_norms = models.BooleanField(default=False)
    can_manage_exam_norms = models.BooleanField(default=False)
    can_manage_ppe_products = models.BooleanField(default=False)
    can_add_issue_history = models.BooleanField(default=False)
    can_manage_employee_photo = models.BooleanField(default=False)
    can_view_daily_ppe_issued = models.BooleanField(default=False)
    can_view_base_image_logs = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Role Page Access'
        verbose_name_plural = 'Role Page Access'
        ordering = ['role']

    def __str__(self):
        return f"{self.role} page access"


def get_role_page_access_instance(role):
    normalized_role = normalize_role_code(role) or UserRole.USER
    defaults = get_default_page_access(normalized_role)
    feature_defaults = get_default_feature_access(normalized_role)
    db_defaults = {
        ROLE_PAGE_ACCESS_FIELD_MAP[key]: value
        for key, value in defaults.items()
    }
    db_defaults.update({
        ROLE_FEATURE_ACCESS_FIELD_MAP[key]: value
        for key, value in feature_defaults.items()
    })

    instance, created = RolePageAccess.objects.get_or_create(role=normalized_role, defaults=db_defaults)

    if normalized_role == UserRole.ADMIN:
        fields_to_update = []
        for key, field_name in ROLE_PAGE_ACCESS_FIELD_MAP.items():
            default_value = defaults[key]
            if getattr(instance, field_name) != default_value:
                setattr(instance, field_name, default_value)
                fields_to_update.append(field_name)
        for key, field_name in ROLE_FEATURE_ACCESS_FIELD_MAP.items():
            default_value = feature_defaults[key]
            if getattr(instance, field_name) != default_value:
                setattr(instance, field_name, default_value)
                fields_to_update.append(field_name)
        if fields_to_update:
            instance.save(update_fields=fields_to_update + ['updated_at'])

    return instance


def get_page_access_for_role(role):
    instance = get_role_page_access_instance(role)
    return {
        key: bool(getattr(instance, field_name))
        for key, field_name in ROLE_PAGE_ACCESS_FIELD_MAP.items()
    }


def get_feature_access_for_role(role):
    instance = get_role_page_access_instance(role)
    return {
        key: bool(getattr(instance, field_name))
        for key, field_name in ROLE_FEATURE_ACCESS_FIELD_MAP.items()
    }


def user_has_page_access(user, page_key):
    role = get_effective_user_role(user)
    access = get_page_access_for_role(role)
    return bool(access.get(page_key, False))


def user_has_feature_access(user, feature_key):
    role = get_effective_user_role(user)
    access = get_feature_access_for_role(role)
    return bool(access.get(feature_key, False))
