from django.db.models.functions import Lower
from rest_framework.response import Response
from rest_framework.views import APIView
from django.contrib.auth import authenticate
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.authtoken.models import Token
from rest_framework import status, generics, serializers
from drf_spectacular.utils import OpenApiExample, OpenApiResponse, extend_schema
from .models import *
from .serializers import *
from .employee_service_client import (
    EmployeeServiceClientError,
    create_department,
    create_section,
    delete_department,
    delete_section,
    detect_face_boxes as detect_face_boxes_remote,
    get_employee_by_external_id,
    get_employee_by_slug,
    get_employees_by_external_ids,
    get_employees_by_slugs,
    is_employee_service_enabled,
    list_departments,
    list_employees,
    list_face_id_exemptions,
    list_sections,
    sync_employee_to_service,
    update_department,
    update_employee_payload,
    update_face_id_exemption,
    update_section,
    upsert_employee_payload,
    verify_employee_face as verify_employee_face_remote,
)
from .employee_data import build_employee_namespace, build_employee_snapshot
from users.authentication import ExpiringTokenAuthentication as TokenAuthentication
from users.models import CustomToken, UserRole, WAREHOUSE_PRESENCE_SECONDS
from rest_framework.permissions import IsAuthenticated, AllowAny
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.utils.dateparse import parse_date, parse_datetime
from .utils import import_computers_from_excel
from django.shortcuts import get_object_or_404
from django.db.models import Count
from django.db import transaction
from django.template.defaultfilters import slugify
import datetime as dt
from simple_history.utils import update_change_reason
from django.contrib.auth.models import User
from django.db.models import Case, When, Value, IntegerField, Max, Sum
from django.db.models import Count, Q, F, DateTimeField
from django.db.models import OuterRef, Subquery, Prefetch
from django.utils import timezone
from django.conf import settings
from calendar import monthrange
import base64
import binascii
import os
import numpy as np
import requests
import pandas as pd
from io import BytesIO
from PIL import Image
from urllib.parse import parse_qs, unquote, urlsplit
from functools import lru_cache
from django.core.cache import cache
from django.core.paginator import Paginator
from django.core.files.base import ContentFile
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from .models import *
from users.models import UserRole, get_effective_user_role, user_has_feature_access, user_has_page_access

now = dt.datetime.now()


def sync_employee_to_external_service_safe(employee):
    if not is_employee_service_enabled():
        return None

    try:
        return sync_employee_to_service(employee)
    except EmployeeServiceClientError:
        return None


def extract_employee_results(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ['results', 'employees', 'data']:
            value = payload.get(key)
            if isinstance(value, list):
                return value
    return []


def extract_service_results(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ['results', 'data', 'items']:
            value = payload.get(key)
            if isinstance(value, list):
                return value
    return []


def get_employee_gender_code(employee_payload):
    if not employee_payload:
        return ''
    if isinstance(employee_payload, dict):
        gender = employee_payload.get('gender')
    else:
        gender = getattr(employee_payload, 'gender', '')
    normalized = str(gender or '').strip().upper()
    return normalized if normalized in {'M', 'F'} else ''


def get_employee_position_key(employee_payload):
    if not employee_payload:
        return ''

    if isinstance(employee_payload, dict):
        raw_value = employee_payload.get('position', '')
    else:
        raw_value = getattr(employee_payload, 'position', '')

    return normalize_employee_position(raw_value)


def get_employee_department_service_id(employee_payload):
    if not employee_payload:
        return None

    if isinstance(employee_payload, dict):
        department = employee_payload.get('department') or {}
        raw_value = department.get('id')
    else:
        department = getattr(employee_payload, 'department', None)
        raw_value = getattr(department, 'id', None) if department is not None else None

    try:
        return int(raw_value)
    except (TypeError, ValueError):
        return None


def get_employee_section_service_id(employee_payload):
    if not employee_payload:
        return None

    if isinstance(employee_payload, dict):
        section = employee_payload.get('section') or {}
        raw_value = section.get('id')
    else:
        section = getattr(employee_payload, 'section', None)
        raw_value = getattr(section, 'id', None) if section is not None else None

    try:
        return int(raw_value)
    except (TypeError, ValueError):
        return None


def filter_ppe_products_for_employee_gender(products_queryset, employee_payload):
    employee_gender = get_employee_gender_code(employee_payload)
    if not employee_gender:
        return products_queryset
    return products_queryset.filter(
        Q(target_gender=PPEProduct.TARGET_GENDER_ALL) | Q(target_gender=employee_gender)
    )


def get_effective_position_ppe_rule(product, employee_payload):
    department_service_id = get_employee_department_service_id(employee_payload)
    section_service_id = get_employee_section_service_id(employee_payload)
    position_key = get_employee_position_key(employee_payload)
    if not position_key:
        return None

    if department_service_id is not None and section_service_id is not None:
        rule = (
            PositionPPERenewalRule.objects
            .filter(
                department_service_id=department_service_id,
                section_service_id=section_service_id,
                position_key=position_key,
                ppeproduct_id=product.id,
            )
            .only('renewal_months', 'is_allowed')
            .first()
        )
        if rule is not None:
            return rule

    if department_service_id is not None:
        rule = (
            PositionPPERenewalRule.objects
            .filter(
                department_service_id=department_service_id,
                section_service_id__isnull=True,
                position_key=position_key,
                ppeproduct_id=product.id,
            )
            .only('renewal_months', 'is_allowed')
            .first()
        )
        if rule is not None:
            return rule

    return (
        PositionPPERenewalRule.objects
        .filter(department_service_id__isnull=True, section_service_id__isnull=True, position_key=position_key, ppeproduct_id=product.id)
        .only('renewal_months', 'is_allowed')
        .first()
    )


def position_has_configured_ppe_rules(employee_payload):
    department_service_id = get_employee_department_service_id(employee_payload)
    section_service_id = get_employee_section_service_id(employee_payload)
    position_key = get_employee_position_key(employee_payload)
    if not position_key:
        return False

    section_rules_exist = False
    if department_service_id is not None and section_service_id is not None:
        section_rules_exist = PositionPPERenewalRule.objects.filter(
            department_service_id=department_service_id,
            section_service_id=section_service_id,
            position_key=position_key,
        ).exists()

    department_rules_exist = False
    if department_service_id is not None:
        department_rules_exist = PositionPPERenewalRule.objects.filter(
            department_service_id=department_service_id,
            section_service_id__isnull=True,
            position_key=position_key,
        ).exists()

    global_rules_exist = PositionPPERenewalRule.objects.filter(
        department_service_id__isnull=True,
        section_service_id__isnull=True,
        position_key=position_key,
    ).exists()

    return section_rules_exist or department_rules_exist or global_rules_exist


def get_effective_product_renewal_months(product, employee_payload):
    rule = get_effective_position_ppe_rule(product, employee_payload)
    if rule is not None:
        return int(rule.renewal_months or 0)
    return int(product.renewal_months or 0)


def get_effective_position_exam_rule(employee_payload):
    department_service_id = get_employee_department_service_id(employee_payload)
    section_service_id = get_employee_section_service_id(employee_payload)
    position_key = get_employee_position_key(employee_payload)
    if not position_key:
        return None

    if department_service_id is not None and section_service_id is not None:
        rule = PositionExamRule.objects.filter(
            department_service_id=department_service_id,
            section_service_id=section_service_id,
            position_key=position_key,
        ).first()
        if rule is not None:
            return rule

    if department_service_id is not None:
        rule = PositionExamRule.objects.filter(
            department_service_id=department_service_id,
            section_service_id__isnull=True,
            position_key=position_key,
        ).first()
        if rule is not None:
            return rule

    return PositionExamRule.objects.filter(
        department_service_id__isnull=True,
        section_service_id__isnull=True,
        position_key=position_key,
    ).first()


def build_position_ppe_rules_lookup():
    from types import SimpleNamespace

    dept_lookup = {}
    global_lookup = {}

    qs = PositionPPERenewalRule.objects.only(
        'department_service_id', 'position_key', 'ppeproduct_id',
        'renewal_months', 'is_allowed',
    )
    for rule in qs:
        ns = SimpleNamespace(
            renewal_months=rule.renewal_months,
            is_allowed=rule.is_allowed,
        )
        if rule.department_service_id is not None:
            dept_lookup[(rule.department_service_id, rule.position_key, rule.ppeproduct_id)] = ns
        else:
            global_lookup[(rule.position_key, rule.ppeproduct_id)] = ns

    return dept_lookup, global_lookup


def lookup_effective_renewal_months(product, employee_payload, dept_lookup, global_lookup):
    dept_id = get_employee_department_service_id(employee_payload)
    pos_key = get_employee_position_key(employee_payload)

    if pos_key:
        if dept_id is not None:
            rule = dept_lookup.get((dept_id, pos_key, product.id))
            if rule is not None:
                return int(rule.renewal_months or 0)
        rule = global_lookup.get((pos_key, product.id))
        if rule is not None:
            return int(rule.renewal_months or 0)

    return int(product.renewal_months or 0)


def is_product_allowed_for_employee(product, employee_payload):
    # Whitelist model: a product is allowed for the employee's position only when
    # an explicit PositionPPERenewalRule with is_allowed=True governs it. Any
    # product without such a rule (e.g. a newly created СИЗ) is denied by default
    # until an admin / warehouse worker grants it on "Нормы выдачи по должностям".
    rule = get_effective_position_ppe_rule(product, employee_payload)
    if rule is None:
        return False
    return bool(rule.is_allowed)


def coerce_request_boolean(value, default=True):
    if value in [None, '']:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    normalized = str(value).strip().lower()
    if normalized in {'true', '1', 'yes', 'y', 'on'}:
        return True
    if normalized in {'false', '0', 'no', 'n', 'off'}:
        return False
    raise ValueError('Булево значение указано некорректно.')


def build_ppe_norm_row(product, employee_payload):
    rule = get_effective_position_ppe_rule(product, employee_payload)
    if rule is not None:
        return {
            'id': product.id,
            'name': product.name,
            'type_product': product.type_product,
            'target_gender': product.target_gender,
            'default_renewal_months': int(product.renewal_months or 0),
            'is_allowed': bool(rule.is_allowed),
            'renewal_months': int(rule.renewal_months or 0),
            'has_custom_rule': True,
        }

    return {
        'id': product.id,
        'name': product.name,
        'type_product': product.type_product,
        'target_gender': product.target_gender,
        'default_renewal_months': int(product.renewal_months or 0),
        # Whitelist model: no explicit rule => not allowed for this position.
        'is_allowed': False,
        'renewal_months': int(product.renewal_months or 0),
        'has_custom_rule': False,
    }


def get_available_employee_positions():
    payload = list_employees_bootstrapped(source_system=None, no_pagination=True)
    employees = [build_employee_snapshot(item) for item in extract_employee_results(payload)]

    position_map = {}
    for employee in employees:
        position_name = ' '.join(str(employee.get('position') or '').strip().split())
        position_key = normalize_employee_position(position_name)
        if not position_key:
            continue

        department = employee.get('department') or {}
        department_id = department.get('id')
        department_name = ' '.join(str(department.get('name') or '').strip().split())

        section = employee.get('section') or {}
        section_id = section.get('id')
        section_name = ' '.join(str(section.get('name') or '').strip().split())

        try:
            normalized_department_id = int(department_id)
        except (TypeError, ValueError):
            normalized_department_id = None

        try:
            normalized_section_id = int(section_id)
        except (TypeError, ValueError):
            normalized_section_id = None

        entry_key = (
            normalized_department_id, department_name.lower(),
            normalized_section_id, section_name.lower(),
            position_key,
        )

        entry = position_map.setdefault(entry_key, {
            'position_name': position_name,
            'position_key': position_key,
            'selection_key': (
                f"{normalized_department_id if normalized_department_id is not None else 'none'}:"
                f"{normalized_section_id if normalized_section_id is not None else 'none'}:{position_key}"
            ),
            'employee_count': 0,
            'department_id': normalized_department_id,
            'department_name': department_name,
            'section_id': normalized_section_id,
            'section_name': section_name,
        })
        entry['employee_count'] += 1

    return sorted(
        position_map.values(),
        key=lambda item: (
            (item['department_name'] or '').lower(),
            (item['section_name'] or '').lower(),
            item['position_name'].lower(),
        ),
    )


def get_service_department_map():
    departments = sorted(
        [normalize_department_payload(item) for item in extract_service_results(list_departments())],
        key=department_sort_key,
    )
    return {
        int(item['id']): item
        for item in departments
        if item.get('id') is not None
    }


def get_service_section_map():
    sections = [normalize_section_payload(item) for item in extract_service_results(list_sections())]
    return {
        int(item['id']): item
        for item in sections
        if item.get('id') is not None
    }


def normalize_position_rule_payload(rule_payload, department_map=None, section_map=None):
    normalized = dict(rule_payload)
    department_map = department_map or {}
    section_map = section_map or {}

    raw_department_id = normalized.get('department_service_id')
    try:
        department_service_id = int(raw_department_id) if raw_department_id not in [None, ''] else None
    except (TypeError, ValueError):
        department_service_id = None

    service_department = department_map.get(department_service_id) if department_service_id is not None else None
    normalized['department_name'] = ' '.join(
        str(
            (service_department or {}).get('name')
            or normalized.get('department_name')
            or ''
        ).strip().split()
    )

    raw_section_id = normalized.get('section_service_id')
    try:
        section_service_id = int(raw_section_id) if raw_section_id not in [None, ''] else None
    except (TypeError, ValueError):
        section_service_id = None

    service_section = section_map.get(section_service_id) if section_service_id is not None else None
    normalized['section_name'] = ' '.join(
        str(
            (service_section or {}).get('name')
            or normalized.get('section_name')
            or ''
        ).strip().split()
    )
    return normalized


def position_rule_sort_key(rule_payload, department_order_map=None):
    department_order_map = department_order_map or {}

    raw_department_id = rule_payload.get('department_service_id')
    try:
        department_service_id = int(raw_department_id) if raw_department_id not in [None, ''] else None
    except (TypeError, ValueError):
        department_service_id = None

    department_name = ' '.join(str(rule_payload.get('department_name') or '').strip().split())
    section_name = ' '.join(str(rule_payload.get('section_name') or '').strip().split())
    position_name = ' '.join(str(rule_payload.get('position_name') or '').strip().split())
    product_name = ' '.join(str(rule_payload.get('ppeproduct_name') or '').strip().split())

    return (
        0 if department_service_id is not None else 1,
        department_order_map.get(department_service_id, 10 ** 9),
        department_name.lower(),
        section_name.lower(),
        position_name.lower(),
        product_name.lower(),
        int(rule_payload.get('id') or 0),
    )


def normalize_department_payload(department):
    return {
        'id': department.get('id'),
        'name': department.get('name', ''),
        'boss_fullName': department.get('boss_full_name', department.get('boss_fullName', '')),
        'sort_order': department.get('sort_order', 0) or 0,
    }


def department_sort_key(item):
    sort_order = item.get('sort_order')
    normalized_sort_order = sort_order if isinstance(sort_order, int) and sort_order > 0 else 10 ** 9
    return (normalized_sort_order, (item.get('name') or '').lower())


def normalize_section_payload(section):
    department = section.get('department') or {}
    return {
        'id': section.get('id'),
        'department': section.get('department_id', department.get('id')),
        'department_name': section.get('department_name', department.get('name', '')),
        'name': section.get('name', ''),
    }


def build_department_service_payload(data):
    payload = {}
    if 'name' in data:
        payload['name'] = str(data.get('name', '')).strip()
    if 'boss_fullName' in data or 'boss_full_name' in data:
        payload['boss_full_name'] = str(data.get('boss_full_name', data.get('boss_fullName', ''))).strip()
    return payload


def build_section_service_payload(data):
    payload = {}
    if 'name' in data:
        payload['name'] = str(data.get('name', '')).strip()
    if 'department' in data or 'department_id' in data:
        payload['department_id'] = data.get('department_id', data.get('department'))
    return payload


def fetch_employee_by_slug_or_404(slug: str):
    try:
        return apply_local_face_id_override(build_employee_snapshot(get_employee_by_slug(slug)))
    except EmployeeServiceClientError:
        return None


def fetch_employee_by_external_id_safe(employee_id):
    if employee_id in [None, '']:
        return None
    try:
        payload = get_employee_by_external_id(employee_id)
    except EmployeeServiceClientError:
        payload = None
    return apply_local_face_id_override(build_employee_snapshot(payload)) if payload else None


def _apply_face_id_overrides_to_map(employees_by_key):
    keys = list(employees_by_key.keys())
    return dict(zip(keys, apply_local_face_id_overrides_bulk([employees_by_key[key] for key in keys])))


def fetch_employees_map_by_ids(employee_ids):
    values = list(dict.fromkeys(str(value).strip() for value in employee_ids if str(value).strip()))
    if not values:
        return {}
    try:
        return _apply_face_id_overrides_to_map(get_employees_by_external_ids(values))
    except EmployeeServiceClientError:
        return {}


def fetch_employees_map_by_slugs(slugs):
    values = list(dict.fromkeys(str(value).strip() for value in slugs if str(value).strip()))
    if not values:
        return {}
    try:
        return _apply_face_id_overrides_to_map(get_employees_by_slugs(values, source_system=None))
    except EmployeeServiceClientError:
        return {}


def list_employees_bootstrapped(*, search=None, tabel_number=None, department_id=None, source_system=None, no_pagination=True, page=None, page_size=None):
    try:
        payload = list_employees(
            search=search,
            tabel_number=tabel_number,
            department_id=department_id,
            source_system=source_system,
            no_pagination=no_pagination,
            page=page,
            page_size=page_size,
        )
        employees = extract_employee_results(payload)
    except EmployeeServiceClientError:
        employees = []
        payload = []

    if employees:
        return payload

    local_employees = Employee.objects.filter(is_deleted=False)
    if tabel_number:
        local_employees = local_employees.filter(tabel_number=tabel_number)
    if department_id:
        local_employees = local_employees.filter(department_id=department_id)
    if search:
        local_employees = local_employees.filter(
            Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(surname__icontains=search)
            | Q(tabel_number__icontains=search)
            | Q(position__icontains=search)
            | Q(department__name__icontains=search)
            | Q(section__name__icontains=search)
        )

    local_employees = list(local_employees.select_related('department', 'section'))
    if not local_employees:
        return payload

    for employee in local_employees:
        sync_employee_to_external_service_safe(employee)

    try:
        return list_employees(
            search=search,
            tabel_number=tabel_number,
            department_id=department_id,
            source_system=source_system,
            no_pagination=no_pagination,
            page=page,
            page_size=page_size,
        )
    except EmployeeServiceClientError:
        return [build_employee_snapshot(employee) for employee in local_employees]


def attach_employee_snapshots(items):
    """Attach the live employee payload to each item (lookup order: by employee id,
    then by slug, then the snapshot stored on the item). Slugs are requested only for
    items the id lookup did not resolve."""
    item_list = list(items)
    if not item_list:
        return items

    employee_map = fetch_employees_map_by_ids([item.employee_service_id for item in item_list])

    unresolved = [item for item in item_list if str(item.employee_service_id) not in employee_map]
    employee_slug_map = fetch_employees_map_by_slugs([item.employee_slug for item in unresolved])

    fallback_items = [
        item for item in unresolved
        if str(item.employee_slug or '').strip() not in employee_slug_map
    ]
    fallback_payloads = apply_local_face_id_overrides_bulk([item.employee_snapshot for item in fallback_items])
    fallback_by_item = {id(item): payload for item, payload in zip(fallback_items, fallback_payloads)}

    for item in item_list:
        payload = (
            employee_map.get(str(item.employee_service_id))
            or employee_slug_map.get(str(item.employee_slug or '').strip())
            or fallback_by_item.get(id(item))
        )
        item._employee_snapshot_override = payload
    return items


def build_employee_only_item_payload(employee_payload):
    employee_data = apply_local_face_id_override(build_employee_snapshot(employee_payload))
    return {
        'id': None,
        'slug': None,
        'employee_slug': employee_data.get('slug'),
        'employee': employee_data,
        'issued_at': None,
        'next_due_date': None,
        'issued_by': None,
        'issued_by_info': None,
        'isActive': True,
        'ppeproduct': [],
        'ppeproduct_info': [],
        'issue_history': [],
        'history_date': None,
        'history_user': None,
    }


def get_employee_lookup_slug(employee_payload):
    return str((employee_payload or {}).get('slug') or '').strip()


def get_employee_service_reference(employee_payload):
    payload = employee_payload or {}
    source_system = str(payload.get('source_system') or '').strip().lower()
    external_id = str(payload.get('external_id') or '').strip()

    if source_system == 'tb-project' and external_id:
        return external_id

    return ''


def normalize_phone_for_lookup(value):
    digits = ''.join(ch for ch in str(value or '') if ch.isdigit())
    if not digits:
        return ''
    if digits.startswith('998') and len(digits) == 12:
        return digits
    if len(digits) == 9:
        return f'998{digits}'
    return digits


def employee_phone_matches(employee_payload, phone_number):
    expected_phone = normalize_phone_for_lookup(phone_number)
    if not expected_phone:
        return False

    phone_candidates = [
        employee_payload.get('phone_number_1'),
        employee_payload.get('phone_number_2'),
    ]
    normalized_candidates = {
        normalized
        for normalized in (normalize_phone_for_lookup(value) for value in phone_candidates)
        if normalized
    }
    return expected_phone in normalized_candidates


def find_employee_for_telegram_lookup(phone_number, tabel_number):
    payload = list_employees(
        tabel_number=tabel_number,
        source_system=None,
        no_pagination=True,
    )
    employees = extract_employee_results(payload)
    for employee in employees:
        if employee_phone_matches(employee, phone_number):
            return build_employee_snapshot(employee)
    return None


def get_employee_items_queryset(employee_payload):
    employee_slug = get_employee_lookup_slug(employee_payload)
    if employee_slug:
        return Item.objects.filter(employee_slug=employee_slug, is_deleted=False)

    employee_reference = get_employee_service_reference(employee_payload)
    if employee_reference:
        return Item.objects.filter(employee_service_id=employee_reference, is_deleted=False)

    employee_id = (employee_payload or {}).get('id')
    if str(employee_id or '').strip():
        return Item.objects.filter(employee_service_id=employee_id, is_deleted=False)

    return Item.objects.none()


def get_latest_item_per_product(employee_payload, product_ids=None):
    """Map ``product_id -> latest Item`` (with ppe_quantities/issued_at) for the employee.

    ``product_ids`` limits the lookup to those products (inactive ones included);
    by default every active product is considered."""
    return get_latest_items_for_products(get_employee_items_queryset(employee_payload), product_ids)


def get_latest_items_for_products(items_queryset, product_ids=None):
    if product_ids is None:
        items_queryset = items_queryset.filter(ppeproduct__is_active=True)
    else:
        product_ids = {int(product_id) for product_id in product_ids if product_id}
        if not product_ids:
            return {}
        items_queryset = items_queryset.filter(ppeproduct__in=product_ids)

    pairs = (
        items_queryset
        .values_list('ppeproduct', 'id')
        .order_by('ppeproduct', '-issued_at', '-id')
    )
    latest_item_id_by_product = {}
    for product_id, item_id in pairs:
        if product_ids is not None and product_id not in product_ids:
            continue
        if product_id and product_id not in latest_item_id_by_product:
            latest_item_id_by_product[product_id] = item_id

    if not latest_item_id_by_product:
        return {}

    items_by_id = {
        item.id: item
        for item in Item.objects.filter(id__in=set(latest_item_id_by_product.values()))
        .only('id', 'issued_at', 'ppe_quantities')
    }
    return {
        product_id: items_by_id[item_id]
        for product_id, item_id in latest_item_id_by_product.items()
        if item_id in items_by_id
    }


def load_ppe_issue_groups(products):
    """For each product: ids of every product sharing its ``issue_group`` (itself
    included), plus ``{id: PPEProduct}`` for all of them. Ungrouped -> ``[own id]``."""
    product_list = list(products)
    products_by_id = {product.id: product for product in product_list}
    group_keys = {normalize_ppe_issue_group(product.issue_group) for product in product_list} - {''}

    member_ids_by_group = {}
    if group_keys:
        for member in PPEProduct.objects.exclude(issue_group='').order_by('id'):
            group_key = normalize_ppe_issue_group(member.issue_group)
            if group_key in group_keys:
                member_ids_by_group.setdefault(group_key, []).append(member.id)
                products_by_id.setdefault(member.id, member)

    members_by_product = {}
    for product in product_list:
        group_key = normalize_ppe_issue_group(product.issue_group)
        member_ids = list(member_ids_by_group.get(group_key, [])) if group_key else []
        if product.id not in member_ids:
            member_ids.append(product.id)
        members_by_product[product.id] = member_ids
    return members_by_product, products_by_id


def resolve_ppe_last_issue(product, own_renewal_months, member_ids, latest_item_by_product,
                           products_by_id, employee_payload):
    """Latest issue of ``product`` or of any interchangeable product of its group.

    Returns ``(source_product, item, renewal_months, quantity)`` for that issue, where
    ``renewal_months``/``quantity`` belong to the product actually issued, or ``None``
    when nothing from the group was issued yet."""
    best = None
    for member_id in member_ids:
        item = latest_item_by_product.get(member_id)
        if item is None or not item.issued_at:
            continue
        rank = (item.issued_at, item.id, member_id == product.id)
        if best is None or rank > best[0]:
            best = (rank, member_id, item)
    if best is None:
        return None

    _, member_id, item = best
    source_product = product if member_id == product.id else products_by_id.get(member_id)
    if source_product is None:
        return None
    if source_product.id == product.id:
        renewal_months = int(own_renewal_months or 0)
    else:
        # The other variant is usually not allowed for the employee's current position
        # (e.g. "рабочий" for an ИТР), so its allow-rule may carry 0 months. Use the
        # period the employee page shows for that issue instead.
        renewal_months = get_issued_product_renewal_months(source_product, employee_payload)
    quantity = item.quantity_for(source_product.id, source_product.max_issue_quantity)
    return source_product, item, renewal_months, quantity


def get_issued_product_renewal_months(product, employee_payload):
    """Renewal period of an already issued product, resolved exactly like
    ``ItemSerializer._get_effective_renewal_months`` ("Срок обновления" on the
    employee page): department rule, then global position rule, then the product's
    default; the rule's ``is_allowed`` flag does not matter here."""
    position_key = get_employee_position_key(employee_payload)
    if position_key:
        rules = PositionPPERenewalRule.objects.filter(position_key=position_key, ppeproduct_id=product.id)
        department_service_id = get_employee_department_service_id(employee_payload)
        if department_service_id is not None:
            months = (
                rules.filter(department_service_id=department_service_id)
                .values_list('renewal_months', flat=True)
                .first()
            )
            if months is not None:
                return int(months or 0)
        months = rules.filter(department_service_id__isnull=True).values_list('renewal_months', flat=True).first()
        if months is not None:
            return int(months or 0)
    return int(product.renewal_months or 0)


def find_ppe_issue_group_conflicts(products):
    """Names of selected products that share an issue group, e.g.
    ``[['Костюм (ИТР)', 'Костюм (рабочий)']]`` — only one per group may be issued."""
    names_by_group = {}
    for product in products:
        group_key = normalize_ppe_issue_group(product.issue_group)
        if group_key:
            names_by_group.setdefault(group_key, []).append(product.name)
    return [names for names in names_by_group.values() if len(names) > 1]


def format_local_date_value(value):
    if not value:
        return None
    if timezone.is_naive(value):
        value = timezone.make_aware(value, timezone.get_current_timezone())
    return timezone.localtime(value).strftime('%d.%m.%Y')


def get_default_size_for_product(product_obj, employee_payload):
    if not employee_payload:
        return None
    employee = build_employee_namespace(employee_payload)
    name_lower = (product_obj.name or '').lower()
    if any(kw in name_lower for kw in ['футболка', 'майка', 'tshirt', 't-shirt']):
        return getattr(employee, 'tshirt_size', None) or getattr(employee, 'clothe_size', None) or None
    if any(kw in name_lower for kw in ['куртка', 'jacket']):
        return getattr(employee, 'jacket_size', None) or getattr(employee, 'clothe_size', None) or None
    if any(kw in name_lower for kw in ['обувь', 'ботинки', 'сапоги', 'туфли', 'кроссовки', 'oyoq', 'poyabzal']):
        return getattr(employee, 'shoe_size', None) or None
    if any(kw in name_lower for kw in ['брюки', 'комбинезон', 'костюм', 'жилет', 'рубашка', 'халат', 'спецодежда', 'kiyim']):
        return getattr(employee, 'special_clothing_size', None) or getattr(employee, 'clothe_size', None) or None
    return None


def format_ppe_product_label(product_obj, size_value=None, quantity=1):
    """Human label for an issued product, e.g. "2x Футболка (ШТ, размер 52)"."""
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        quantity = 1
    prefix = f"{quantity}x " if quantity > 1 else ""

    details = []
    type_display = product_obj.get_type_product_display() if getattr(product_obj, 'type_product', None) else None
    if type_display:
        details.append(str(type_display))
    size_text = str(size_value or '').strip()
    if size_text:
        details.append(f"размер {size_text}")

    suffix = f" ({', '.join(details)})" if details else ""
    return f"{prefix}{product_obj.name}{suffix}"


def get_size_label_for_product(product_obj):
    name_lower = (product_obj.name or '').lower()
    if any(kw in name_lower for kw in ['обувь', 'ботинки', 'сапоги', 'туфли', 'кроссовки', 'oyoq', 'poyabzal']):
        return 'shoe'
    if any(kw in name_lower for kw in ['каска', 'шлем', 'шапка', 'берет', 'головн', 'bosh kiyim']):
        return 'headdress'
    if any(kw in name_lower for kw in ['куртка', 'брюки', 'комбинезон', 'костюм', 'жилет', 'футболка', 'рубашка', 'халат', 'спецодежда', 'kiyim']):
        return 'clothe'
    return None


def build_employee_ppe_products_payload(employee_payload):
    ppe_products = list(filter_ppe_products_for_employee_gender(
        PPEProduct.objects.filter(is_active=True).order_by('name'),
        employee_payload,
    ))
    members_by_product, group_products_by_id = load_ppe_issue_groups(ppe_products)
    latest_item_by_product = get_latest_item_per_product(
        employee_payload,
        product_ids={member_id for member_ids in members_by_product.values() for member_id in member_ids},
    )

    now_dt = timezone.now()
    ppe_products_payload = []
    for product in ppe_products:
        rule = get_effective_position_ppe_rule(product, employee_payload)
        # Whitelist model: a product is available to the employee only when an
        # explicit position rule with is_allowed=True exists. No rule => not allowed.
        if rule is None or not rule.is_allowed:
            continue

        renewal_months = int(rule.renewal_months or 0)
        # Interchangeable products (same issue_group) share one timeline: the latest
        # issue of any of them decides when this product may be issued again.
        last_issue = resolve_ppe_last_issue(
            product,
            renewal_months,
            members_by_product.get(product.id, [product.id]),
            latest_item_by_product,
            group_products_by_id,
            employee_payload,
        )
        if last_issue is not None:
            source_product, last_item, source_renewal_months, last_issue_quantity = last_issue
            last_issue_dt = last_item.issued_at
        else:
            source_product, source_renewal_months, last_issue_quantity = None, renewal_months, 1
            last_issue_dt = None
        # If the employee took N units last time, the next entitlement is N periods away.
        effective_months = source_renewal_months * last_issue_quantity
        next_due_dt = (
            add_calendar_months(last_issue_dt, effective_months - 1)
            if effective_months > 0 and last_issue_dt
            else None
        )

        if effective_months <= 0 or not last_issue_dt:
            can_issue = True
            months_left = 0
            remaining_text = None
        else:
            months_left = get_months_remaining(now_dt, next_due_dt)
            remaining_text = format_remaining_period_ru(months_left)
            can_issue = now_dt >= next_due_dt

        not_due_message = None
        if effective_months > 0 and last_issue_dt and not can_issue:
            not_due_message = f"Для получения этого продукта осталось {remaining_text}"

        default_size = get_default_size_for_product(product, employee_payload)
        default_size_remaining = None
        stock_available = None
        stock_message = None
        if str(default_size or '').strip():
            default_size_remaining = get_product_size_remaining_quantity(product.id, default_size)
            stock_available = default_size_remaining > 0
            if not stock_available:
                stock_message = 'Нет на складе'
        else:
            default_size_remaining = get_product_total_remaining_quantity(product.id)
            stock_available = default_size_remaining > 0
            if not stock_available:
                stock_message = 'Нет на складе'

        ppe_products_payload.append({
            'id': product.id,
            'name': product.name,
            'type_product': product.type_product,
            'type_product_display': product.get_type_product_display() if product.type_product else None,
            'renewal_months': renewal_months,
            'effective_renewal_months': effective_months,
            'max_issue_quantity': int(product.max_issue_quantity or 1),
            'last_issue_quantity': last_issue_quantity,
            'can_issue': can_issue,
            'months_left': months_left,
            'remaining_text': remaining_text,
            'not_due_message': not_due_message,
            'last_issued_at': format_local_date_value(last_issue_dt),
            'next_due_date': format_local_date_value(next_due_dt),
            'issue_group': normalize_ppe_issue_group(product.issue_group) or None,
            # Set when the date comes from another product of the same group.
            'next_due_source_product_id': (
                source_product.id if source_product is not None and source_product.id != product.id else None
            ),
            'next_due_source_product_name': (
                source_product.name if source_product is not None and source_product.id != product.id else None
            ),
            'default_size': default_size,
            'size_type': get_size_label_for_product(product),
            'default_size_remaining': default_size_remaining,
            'stock_available': stock_available,
            'stock_message': stock_message,
        })

    return ppe_products_payload


def build_latest_item_payload_for_employee(employee_payload, request=None):
    latest_item = (
        get_employee_items_queryset(employee_payload)
        .select_related('issued_by')
        .prefetch_related('ppeproduct')
        .order_by('-issued_at', '-id')
        .first()
    )
    if latest_item:
        attach_employee_snapshots([latest_item])
        serializer_context = {'include_ppe_split': True, 'include_issue_history': True}
        if request is not None:
            serializer_context['request'] = request
        return latest_item, ItemSerializer(latest_item, context=serializer_context).data
    return None, build_employee_only_item_payload(employee_payload)


def ensure_can_modify(request):
    if user_has_feature_access(request.user, 'modify_data'):
        return None
    return Response(
        {"error": "У вас есть только права на просмотр."},
        status=status.HTTP_403_FORBIDDEN,
    )


def ensure_can_manage_ppe_norms(request):
    if user_has_feature_access(request.user, 'manage_ppe_norms'):
        return None
    return Response(
        {"error": "У вас нет прав на управление нормами выдачи СИЗ."},
        status=status.HTTP_403_FORBIDDEN,
    )


def ensure_can_add_issue_history(request):
    if user_has_feature_access(request.user, 'add_issue_history'):
        return None
    return Response(
        {"error": "У вас нет прав на добавление истории выдачи."},
        status=status.HTTP_403_FORBIDDEN,
    )


def ensure_can_manage_employees(request):
    if user_has_feature_access(request.user, 'manage_employees'):
        return None
    return Response(
        {"error": "У вас нет прав на управление сотрудниками."},
        status=status.HTTP_403_FORBIDDEN,
    )


def ensure_admin_only(request):
    """Guards the PPE product catalogue - configurable per role since 0017."""
    if user_has_feature_access(request.user, 'manage_ppe_products'):
        return None
    return Response(
        {"error": "У вас нет прав на управление номенклатурой СИЗ."},
        status=status.HTTP_403_FORBIDDEN,
    )


def ensure_can_submit_ppe_arrival(request):
    if user_has_feature_access(request.user, 'ppe_arrival_intake'):
        return None
    return Response(
        {"error": "У вас нет прав на прием СИЗ на склад."},
        status=status.HTTP_403_FORBIDDEN,
    )


def ensure_can_manage_face_id_control(request):
    if user_has_feature_access(request.user, 'face_id_control'):
        return None
    return Response(
        {"error": "У вас нет прав на управление Face ID."},
        status=status.HTTP_403_FORBIDDEN,
    )


def ensure_can_view_daily_ppe_issued(request):
    if user_has_feature_access(request.user, 'daily_ppe_issued'):
        return None
    return Response(
        {"error": "У вас нет прав на просмотр выданных СИЗ за день."},
        status=status.HTTP_403_FORBIDDEN,
    )


def ensure_can_view_dashboard_due_cards(request):
    if user_has_feature_access(request.user, 'dashboard_due_cards'):
        return None
    return Response(
        {"error": "У вас нет прав на просмотр карточек по срокам СИЗ."},
        status=status.HTTP_403_FORBIDDEN,
    )


def ensure_can_delete_employees(request):
    if user_has_feature_access(request.user, 'dashboard_delete_employee'):
        return None
    return Response(
        {"error": "У вас нет прав на удаление."},
        status=status.HTTP_403_FORBIDDEN,
    )


class SettingsDepartmentListCreateApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        try:
            departments = sorted(
                [normalize_department_payload(item) for item in extract_service_results(list_departments())],
                key=department_sort_key,
            )
        except EmployeeServiceClientError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(departments)

    def post(self, request):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        try:
            department = create_department(build_department_service_payload(request.data))
        except EmployeeServiceClientError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(normalize_department_payload(department), status=status.HTTP_201_CREATED)


class SettingsSectionListCreateApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        try:
            sections = sorted(
                [normalize_section_payload(item) for item in extract_service_results(list_sections())],
                key=lambda item: (item.get('name') or '').lower(),
            )
        except EmployeeServiceClientError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(sections)

    def post(self, request):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        try:
            section = create_section(build_section_service_payload(request.data))
        except EmployeeServiceClientError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(normalize_section_payload(section), status=status.HTTP_201_CREATED)


class SettingsPPEProductListCreateApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        products = PPEProduct.objects.all().order_by(Lower('name'))
        serializer = PPEProductSerializer(products, many=True)
        return Response(serializer.data)

    def post(self, request):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        serializer = PPEProductSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class SettingsPPEDepartmentRuleListCreateApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        # Viewing the norms list stays available to all data-editing roles;
        # creating/updating/deleting norms is restricted to admin + warehouse staff.
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        rules = PositionPPERenewalRule.objects.select_related('ppeproduct').all()
        serializer = PositionPPERenewalRuleSerializer(rules, many=True)

        try:
            department_map = get_service_department_map()
        except EmployeeServiceClientError:
            department_map = {}

        try:
            section_map = get_service_section_map()
        except EmployeeServiceClientError:
            section_map = {}

        department_order_map = {department_id: index for index, department_id in enumerate(department_map.keys())}
        payload = [normalize_position_rule_payload(item, department_map, section_map) for item in serializer.data]
        payload.sort(key=lambda item: position_rule_sort_key(item, department_order_map))
        return Response(payload)

    def post(self, request):
        permission_error = ensure_can_manage_ppe_norms(request)
        if permission_error:
            return permission_error

        raw_position_entries = request.data.get('position_entries')
        normalized_positions = []

        if raw_position_entries is not None:
            if not isinstance(raw_position_entries, list):
                return Response({'error': 'Список должностей заполнен некорректно.'}, status=status.HTTP_400_BAD_REQUEST)

            seen_position_scopes = set()
            for raw_entry in raw_position_entries:
                if not isinstance(raw_entry, dict):
                    continue

                position_name = ' '.join(str(raw_entry.get('position_name') or '').strip().split())
                position_key = normalize_employee_position(position_name)
                if not position_key:
                    continue

                raw_department_id = raw_entry.get('department_service_id')
                try:
                    department_service_id = int(raw_department_id)
                except (TypeError, ValueError):
                    department_service_id = None

                raw_section_id = raw_entry.get('section_service_id')
                try:
                    section_service_id = int(raw_section_id)
                except (TypeError, ValueError):
                    section_service_id = None

                department_name = ' '.join(str(raw_entry.get('department_name') or '').strip().split())
                section_name = ' '.join(str(raw_entry.get('section_name') or '').strip().split())
                scope_key = (department_service_id, section_service_id, position_key)
                if scope_key in seen_position_scopes:
                    continue

                seen_position_scopes.add(scope_key)
                normalized_positions.append({
                    'department_service_id': department_service_id,
                    'department_name': department_name,
                    'section_service_id': section_service_id,
                    'section_name': section_name,
                    'position_name': position_name,
                })
        else:
            raw_position_names = request.data.get('position_names')
            if raw_position_names is None:
                raw_position_names = [request.data.get('position_name')]
            if not isinstance(raw_position_names, list):
                raw_position_names = [raw_position_names]

            seen_position_keys = set()
            for raw_value in raw_position_names:
                position_name = ' '.join(str(raw_value or '').strip().split())
                position_key = normalize_employee_position(position_name)
                if not position_key or position_key in seen_position_keys:
                    continue
                seen_position_keys.add(position_key)
                normalized_positions.append({
                    'department_service_id': None,
                    'department_name': '',
                    'section_service_id': None,
                    'section_name': '',
                    'position_name': position_name,
                })

        if not normalized_positions:
            return Response({'error': 'Выберите хотя бы одну должность.'}, status=status.HTTP_400_BAD_REQUEST)

        raw_product_rules = request.data.get('product_rules')
        if raw_product_rules is not None:
            if not isinstance(raw_product_rules, list):
                return Response({'error': 'Список СИЗ заполнен некорректно.'}, status=status.HTTP_400_BAD_REQUEST)

            normalized_product_rules = []
            seen_products = set()
            for raw_rule in raw_product_rules:
                if not isinstance(raw_rule, dict):
                    continue

                raw_product_id = raw_rule.get('ppeproduct')
                try:
                    product_id = int(raw_product_id)
                except (TypeError, ValueError):
                    continue

                if product_id in seen_products:
                    continue

                try:
                    renewal_months = int(raw_rule.get('renewal_months', 0) or 0)
                except (TypeError, ValueError):
                    return Response({'error': 'Срок выдачи должен быть числом.'}, status=status.HTTP_400_BAD_REQUEST)

                if renewal_months < 0:
                    return Response({'error': 'Срок выдачи не может быть отрицательным.'}, status=status.HTTP_400_BAD_REQUEST)

                seen_products.add(product_id)
                try:
                    is_allowed = coerce_request_boolean(raw_rule.get('is_allowed', True), default=True)
                except ValueError:
                    return Response({'error': 'Флаг разрешения СИЗ указан некорректно.'}, status=status.HTTP_400_BAD_REQUEST)

                normalized_product_rules.append({
                    'ppeproduct': product_id,
                    'is_allowed': is_allowed,
                    'renewal_months': renewal_months,
                })

            if not normalized_product_rules:
                return Response({'error': 'Укажите хотя бы один СИЗ и срок выдачи.'}, status=status.HTTP_400_BAD_REQUEST)

            payloads = []
            for position_entry in normalized_positions:
                for product_rule in normalized_product_rules:
                    payloads.append({
                        'department_service_id': position_entry['department_service_id'],
                        'department_name': position_entry['department_name'],
                        'section_service_id': position_entry['section_service_id'],
                        'section_name': position_entry['section_name'],
                        'position_name': position_entry['position_name'],
                        'ppeproduct': product_rule['ppeproduct'],
                        'is_allowed': product_rule['is_allowed'],
                        'renewal_months': product_rule['renewal_months'],
                    })

            serializer = PositionPPERenewalRuleSerializer(data=payloads, many=True)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                return Response(serializer.data, status=status.HTTP_201_CREATED)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        payloads = []
        for position_entry in normalized_positions:
            payload = request.data.copy()
            payload['department_service_id'] = position_entry['department_service_id']
            payload['department_name'] = position_entry['department_name']
            payload['section_service_id'] = position_entry['section_service_id']
            payload['section_name'] = position_entry['section_name']
            payload['position_name'] = position_entry['position_name']
            payloads.append(payload)

        serializer = PositionPPERenewalRuleSerializer(data=payloads, many=True)
        if serializer.is_valid():
            with transaction.atomic():
                serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class SettingsResponsiblePersonListCreateApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        persons = ResponsiblePerson.objects.all().order_by(Lower('full_name'))
        serializer = ResponsiblePersonSerializer(persons, many=True)
        return Response(serializer.data)

    def post(self, request):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        serializer = ResponsiblePersonSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class SettingsEmployeePositionListApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        role = get_effective_user_role(request.user)
        if role not in [UserRole.ADMIN, UserRole.IT_CENTER, UserRole.WAREHOUSE_STAFF, UserRole.TB_MANAGER, UserRole.WAREHOUSE_MANAGER]:
            return Response({"error": "У вас есть только права на просмотр."}, status=status.HTTP_403_FORBIDDEN)

        return Response(get_available_employee_positions())


class SettingsDepartmentDetailApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def put(self, request, pk):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        try:
            department = update_department(pk, build_department_service_payload(request.data))
        except EmployeeServiceClientError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(normalize_department_payload(department))

    def delete(self, request, pk):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        try:
            delete_department(pk)
        except EmployeeServiceClientError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(status=status.HTTP_204_NO_CONTENT)


class SettingsSectionDetailApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def put(self, request, pk):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        try:
            section = update_section(pk, build_section_service_payload(request.data))
        except EmployeeServiceClientError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(normalize_section_payload(section))

    def delete(self, request, pk):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        try:
            delete_section(pk)
        except EmployeeServiceClientError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(status=status.HTTP_204_NO_CONTENT)


class SettingsPPEProductDetailApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def put(self, request, pk):
        permission_error = ensure_admin_only(request)
        if permission_error:
            return permission_error

        product = get_object_or_404(PPEProduct, pk=pk)
        serializer = PPEProductSerializer(product, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, pk):
        permission_error = ensure_admin_only(request)
        if permission_error:
            return permission_error

        product = get_object_or_404(PPEProduct, pk=pk)
        product.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class SettingsPPEDepartmentRuleDetailApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def put(self, request, pk):
        permission_error = ensure_can_manage_ppe_norms(request)
        if permission_error:
            return permission_error

        rule = get_object_or_404(PositionPPERenewalRule, pk=pk)

        position_name = ' '.join(str(request.data.get('position_name', rule.position_name) or '').strip().split())
        if not position_name:
            return Response({'error': 'Выберите должность.'}, status=status.HTTP_400_BAD_REQUEST)

        raw_department_id = request.data.get('department_service_id', rule.department_service_id)
        try:
            department_service_id = int(raw_department_id) if raw_department_id not in [None, ''] else None
        except (TypeError, ValueError):
            return Response({'error': 'Цех указан некорректно.'}, status=status.HTTP_400_BAD_REQUEST)

        raw_section_id = request.data.get('section_service_id', rule.section_service_id)
        try:
            section_service_id = int(raw_section_id) if raw_section_id not in [None, ''] else None
        except (TypeError, ValueError):
            return Response({'error': 'Отдел указан некорректно.'}, status=status.HTTP_400_BAD_REQUEST)

        department_name = ' '.join(str(request.data.get('department_name', rule.department_name) or '').strip().split())
        section_name = ' '.join(str(request.data.get('section_name', rule.section_name) or '').strip().split())

        payload = request.data.copy()
        payload['department_service_id'] = department_service_id
        payload['department_name'] = department_name
        payload['section_service_id'] = section_service_id
        payload['section_name'] = section_name
        payload['position_name'] = position_name

        serializer = PositionPPERenewalRuleSerializer(rule, data=payload, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, pk):
        permission_error = ensure_can_manage_ppe_norms(request)
        if permission_error:
            return permission_error

        rule = get_object_or_404(PositionPPERenewalRule, pk=pk)
        rule.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def ensure_can_manage_exam_norms(request):
    if user_has_feature_access(request.user, 'manage_exam_norms'):
        return None
    return Response(
        {"error": "У вас нет прав на управление нормами экзаменов."},
        status=status.HTTP_403_FORBIDDEN,
    )


class SettingsPositionExamRuleListCreateApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        permission_error = ensure_can_manage_exam_norms(request)
        if permission_error:
            return permission_error

        rules = PositionExamRule.objects.all()
        serializer = PositionExamRuleSerializer(rules, many=True)
        return Response(serializer.data)

    def post(self, request):
        permission_error = ensure_can_manage_exam_norms(request)
        if permission_error:
            return permission_error

        position_name = ' '.join(str(request.data.get('position_name') or '').strip().split())
        position_key = normalize_employee_position(position_name)
        if not position_key:
            return Response({'error': 'Выберите должность.'}, status=status.HTTP_400_BAD_REQUEST)

        raw_department_id = request.data.get('department_service_id')
        try:
            department_service_id = int(raw_department_id) if raw_department_id not in [None, ''] else None
        except (TypeError, ValueError):
            return Response({'error': 'Цех указан некорректно.'}, status=status.HTTP_400_BAD_REQUEST)

        raw_section_id = request.data.get('section_service_id')
        try:
            section_service_id = int(raw_section_id) if raw_section_id not in [None, ''] else None
        except (TypeError, ValueError):
            return Response({'error': 'Отдел указан некорректно.'}, status=status.HTTP_400_BAD_REQUEST)

        department_name = ' '.join(str(request.data.get('department_name') or '').strip().split())
        section_name = ' '.join(str(request.data.get('section_name') or '').strip().split())

        try:
            interval_months = int(request.data.get('interval_months', 0) or 0)
        except (TypeError, ValueError):
            return Response({'error': 'Период сдачи экзамена должен быть числом.'}, status=status.HTTP_400_BAD_REQUEST)

        if interval_months < 0:
            return Response({'error': 'Период сдачи экзамена не может быть отрицательным.'}, status=status.HTTP_400_BAD_REQUEST)

        rule, _ = PositionExamRule.objects.update_or_create(
            department_service_id=department_service_id,
            section_service_id=section_service_id,
            position_key=position_key,
            defaults={
                'department_name': department_name,
                'section_name': section_name,
                'position_name': position_name,
                'interval_months': interval_months,
            },
        )
        serializer = PositionExamRuleSerializer(rule)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class SettingsPositionExamRuleDetailApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def put(self, request, pk):
        permission_error = ensure_can_manage_exam_norms(request)
        if permission_error:
            return permission_error

        rule = get_object_or_404(PositionExamRule, pk=pk)

        try:
            interval_months = int(request.data.get('interval_months', rule.interval_months) or 0)
        except (TypeError, ValueError):
            return Response({'error': 'Период сдачи экзамена должен быть числом.'}, status=status.HTTP_400_BAD_REQUEST)

        if interval_months < 0:
            return Response({'error': 'Период сдачи экзамена не может быть отрицательным.'}, status=status.HTTP_400_BAD_REQUEST)

        if request.data.get('position_name') is not None:
            position_name = ' '.join(str(request.data.get('position_name') or '').strip().split())
            position_key = normalize_employee_position(position_name)
            if not position_key:
                return Response({'error': 'Выберите должность.'}, status=status.HTTP_400_BAD_REQUEST)

            raw_department_id = request.data.get('department_service_id')
            try:
                department_service_id = int(raw_department_id) if raw_department_id not in [None, ''] else None
            except (TypeError, ValueError):
                return Response({'error': 'Цех указан некорректно.'}, status=status.HTTP_400_BAD_REQUEST)

            raw_section_id = request.data.get('section_service_id')
            try:
                section_service_id = int(raw_section_id) if raw_section_id not in [None, ''] else None
            except (TypeError, ValueError):
                return Response({'error': 'Отдел указан некорректно.'}, status=status.HTTP_400_BAD_REQUEST)

            department_name = ' '.join(str(request.data.get('department_name') or '').strip().split())
            section_name = ' '.join(str(request.data.get('section_name') or '').strip().split())

            conflict_exists = PositionExamRule.objects.filter(
                department_service_id=department_service_id,
                section_service_id=section_service_id,
                position_key=position_key,
            ).exclude(pk=rule.pk).exists()
            if conflict_exists:
                return Response({'error': 'Норма для этой должности уже существует.'}, status=status.HTTP_400_BAD_REQUEST)

            rule.department_service_id = department_service_id
            rule.department_name = department_name
            rule.section_service_id = section_service_id
            rule.section_name = section_name
            rule.position_name = position_name

        rule.interval_months = interval_months
        rule.save()
        serializer = PositionExamRuleSerializer(rule)
        return Response(serializer.data)

    def delete(self, request, pk):
        permission_error = ensure_can_manage_exam_norms(request)
        if permission_error:
            return permission_error

        rule = get_object_or_404(PositionExamRule, pk=pk)
        rule.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class SettingsResponsiblePersonDetailApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def put(self, request, pk):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        person = get_object_or_404(ResponsiblePerson, pk=pk)
        serializer = ResponsiblePersonSerializer(person, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, pk):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        person = get_object_or_404(ResponsiblePerson, pk=pk)
        person.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def resolve_employee_from_slug(slug: str):
    source_item = Item.objects.filter(slug=slug, is_deleted=False).first()
    if source_item:
        employee_payload = fetch_employee_by_slug_or_404(source_item.employee_slug) if source_item.employee_slug else None
        return employee_payload or build_employee_snapshot(source_item.employee_snapshot)

    return fetch_employee_by_slug_or_404(slug)


def resolve_employee_service_slug(slug: str):
    source_item = Item.objects.filter(slug=slug, is_deleted=False).only('employee_slug', 'employee_snapshot').first()
    if source_item:
        if source_item.employee_slug:
            remote_employee = fetch_employee_by_slug_or_404(source_item.employee_slug)
            if remote_employee and remote_employee.get('slug'):
                return remote_employee.get('slug')

        employee_snapshot = build_employee_snapshot(source_item.employee_snapshot)
        external_id = str(employee_snapshot.get('external_id') or '').strip()
        tabel_number = str(employee_snapshot.get('tabel_number') or '').strip()

        if external_id:
            remote_employee = fetch_employee_by_external_id_safe(external_id)
            if remote_employee and remote_employee.get('slug'):
                return remote_employee.get('slug')

        if tabel_number:
            remote_payload = list_employees_bootstrapped(tabel_number=tabel_number, source_system=None)
            remote_employees = extract_employee_results(remote_payload)
            if remote_employees:
                remote_slug = str((remote_employees[0] or {}).get('slug') or '').strip()
                if remote_slug:
                    return remote_slug

        if source_item.employee_slug:
            return source_item.employee_slug

    return slug


def should_fallback_from_employee_service_error(exc: EmployeeServiceClientError) -> bool:
    message = str(exc or '').strip().lower()
    if message.startswith('employee service request failed:'):
        return True
    if 'только операции чтения' in message:
        return True
    if 'supports only read operations' in message:
        return True
    if 'read-only' in message:
        return True
    return False


def _get_employee_face_id_lookup(employee_payload: dict):
    employee_data = build_employee_snapshot(employee_payload)

    employee_slug = str(employee_data.get('slug') or '').strip() or None
    tabel_number = str(employee_data.get('tabel_number') or '').strip() or None

    external_id = str(employee_data.get('external_id') or employee_data.get('id') or '').strip()
    employee_service_id = None
    if external_id.isdigit():
        employee_service_id = int(external_id)

    return employee_data, employee_slug, employee_service_id, tabel_number


def get_local_face_id_override_value(employee_payload: dict):
    employee_data, employee_slug, employee_service_id, tabel_number = _get_employee_face_id_lookup(employee_payload)

    override = None
    if employee_slug:
        override = EmployeeFaceIdOverride.objects.filter(employee_slug=employee_slug).first()
    if override is None and employee_service_id is not None:
        override = EmployeeFaceIdOverride.objects.filter(employee_service_id=employee_service_id).first()
    if override is None and tabel_number:
        override = EmployeeFaceIdOverride.objects.filter(tabel_number=tabel_number).first()
    if override is not None:
        return bool(override.requires_face_id_checkout)

    local_employee = None
    queryset = Employee.objects.filter(is_deleted=False)
    if employee_slug:
        local_employee = queryset.filter(slug=employee_slug).first()
    if local_employee is None and tabel_number:
        local_employee = queryset.filter(tabel_number=tabel_number).first()
    if local_employee is None and employee_service_id is not None:
        local_employee = queryset.filter(pk=employee_service_id).first()
    if local_employee is not None:
        return bool(local_employee.requires_face_id_checkout)

    return None


def apply_local_face_id_override(employee_payload: dict):
    employee_data = build_employee_snapshot(employee_payload)
    override_value = get_local_face_id_override_value(employee_data)
    if override_value is None:
        return employee_data

    overridden = dict(employee_data)
    overridden['requires_face_id_checkout'] = bool(override_value)
    return overridden


def apply_local_face_id_overrides_bulk(employee_payloads):
    """Same result as calling apply_local_face_id_override() for every payload,
    but with two queries in total instead of up to six per employee."""
    snapshots = [build_employee_snapshot(payload) for payload in employee_payloads]
    if not snapshots:
        return []

    lookups = [_get_employee_face_id_lookup(snapshot)[1:] for snapshot in snapshots]
    slugs = {slug for slug, _, _ in lookups if slug}
    service_ids = {service_id for _, service_id, _ in lookups if service_id is not None}
    tabel_numbers = {tabel for _, _, tabel in lookups if tabel}
    if not (slugs or service_ids or tabel_numbers):
        return snapshots

    override_filter = Q()
    employee_filter = Q()
    if slugs:
        override_filter |= Q(employee_slug__in=slugs)
        employee_filter |= Q(slug__in=slugs)
    if service_ids:
        override_filter |= Q(employee_service_id__in=service_ids)
        employee_filter |= Q(pk__in=service_ids)
    if tabel_numbers:
        override_filter |= Q(tabel_number__in=tabel_numbers)
        employee_filter |= Q(tabel_number__in=tabel_numbers)

    override_by_slug, override_by_service_id, override_by_tabel = {}, {}, {}
    # Iterating in the model's default ordering + setdefault keeps the same row
    # that .filter(...).first() would have returned.
    for override in EmployeeFaceIdOverride.objects.filter(override_filter).only(
        'employee_slug', 'employee_service_id', 'tabel_number', 'requires_face_id_checkout'
    ):
        value = bool(override.requires_face_id_checkout)
        if override.employee_slug:
            override_by_slug.setdefault(override.employee_slug, value)
        if override.employee_service_id is not None:
            override_by_service_id.setdefault(override.employee_service_id, value)
        if override.tabel_number:
            override_by_tabel.setdefault(override.tabel_number, value)

    employee_by_slug, employee_by_tabel, employee_by_pk = {}, {}, {}
    for employee in (
        Employee.objects.filter(is_deleted=False).filter(employee_filter)
        .only('id', 'slug', 'tabel_number', 'requires_face_id_checkout')
        .order_by('pk')
    ):
        value = bool(employee.requires_face_id_checkout)
        if employee.slug:
            employee_by_slug.setdefault(employee.slug, value)
        if employee.tabel_number:
            employee_by_tabel.setdefault(employee.tabel_number, value)
        employee_by_pk.setdefault(employee.pk, value)

    def resolve(slug, service_id, tabel):
        if slug and slug in override_by_slug:
            return override_by_slug[slug]
        if service_id is not None and service_id in override_by_service_id:
            return override_by_service_id[service_id]
        if tabel and tabel in override_by_tabel:
            return override_by_tabel[tabel]
        if slug and slug in employee_by_slug:
            return employee_by_slug[slug]
        if tabel and tabel in employee_by_tabel:
            return employee_by_tabel[tabel]
        if service_id is not None and service_id in employee_by_pk:
            return employee_by_pk[service_id]
        return None

    results = []
    for snapshot, (slug, service_id, tabel) in zip(snapshots, lookups):
        override_value = resolve(slug, service_id, tabel)
        if override_value is None:
            results.append(snapshot)
        else:
            overridden = dict(snapshot)
            overridden['requires_face_id_checkout'] = override_value
            results.append(overridden)
    return results


def update_local_face_id_exemption(employee_payload: dict, requires_face_id_checkout: bool):
    if not employee_payload:
        return None

    employee_data, employee_slug, employee_service_id, tabel_number = _get_employee_face_id_lookup(employee_payload)
    full_name = str(employee_data.get('full_name') or '').strip()

    queryset = Employee.objects.filter(is_deleted=False)

    local_employee = None
    if employee_slug:
        local_employee = queryset.filter(slug=employee_slug).first()
    if local_employee is None and tabel_number:
        local_employee = queryset.filter(tabel_number=tabel_number).first()
    if local_employee is None and employee_service_id is not None:
        local_employee = queryset.filter(pk=employee_service_id).first()

    override_defaults = {
        'employee_service_id': employee_service_id,
        'employee_slug': employee_slug,
        'tabel_number': tabel_number,
        'full_name': full_name,
        'requires_face_id_checkout': bool(requires_face_id_checkout),
    }

    override = None
    if employee_slug:
        override, _ = EmployeeFaceIdOverride.objects.update_or_create(
            employee_slug=employee_slug,
            defaults=override_defaults,
        )
    elif employee_service_id is not None:
        override, _ = EmployeeFaceIdOverride.objects.update_or_create(
            employee_service_id=employee_service_id,
            defaults=override_defaults,
        )
    elif tabel_number:
        override, _ = EmployeeFaceIdOverride.objects.update_or_create(
            tabel_number=tabel_number,
            defaults=override_defaults,
        )

    normalized_employee = employee_data
    if local_employee is not None:
        local_employee.requires_face_id_checkout = bool(requires_face_id_checkout)
        local_employee.save(update_fields=['requires_face_id_checkout', 'updatedAt'])
        normalized_employee = build_employee_snapshot(local_employee)

    if override is None and local_employee is None:
        return None

    response_slug = str((normalized_employee or {}).get('slug') or employee_slug or '').strip()
    response_id = (normalized_employee or {}).get('id') or employee_service_id
    response_name = str((normalized_employee or {}).get('full_name') or full_name or '').strip()
    return {
        'success': True,
        'employee': {
            'id': response_id,
            'slug': response_slug,
            'full_name': response_name,
            'requires_face_id_checkout': bool(requires_face_id_checkout),
        },
    }


def resolve_employee_reference_image_url(employee_payload: dict):
    raw_value = str(
        employee_payload.get('base_image_url')
        or employee_payload.get('base_image')
        or ''
    ).strip()
    if not raw_value or raw_value.startswith('data:'):
        return raw_value

    service_base = str(getattr(settings, 'EMPLOYEE_SERVICE_BASE_URL', '') or '').strip()
    if not service_base:
        return raw_value

    parsed_service = urlsplit(service_base)
    service_origin = f'{parsed_service.scheme}://{parsed_service.netloc}'

    if raw_value.startswith('/api/v1/employee-service/media-proxy/'):
        parsed_value = urlsplit(raw_value)
        encoded_path = parse_qs(parsed_value.query).get('path', [''])[0]
        media_path = unquote(encoded_path)
        if media_path.startswith('/media/'):
            return f'{service_origin}{media_path}'

    if raw_value.startswith('/media/'):
        return f'{service_origin}{raw_value}'

    return raw_value


def load_employee_reference_image(employee):
    if isinstance(employee, dict):
        employee_payload = build_employee_snapshot(employee)
        inline_image = employee_payload.get('base_image_data')
        if inline_image:
            reference_image = decode_image_to_pil(inline_image)
            if reference_image is not None:
                return reference_image, None

        image_url = resolve_employee_reference_image_url(employee_payload)
        if not image_url:
            return None, "Сотрудник не имеет базового изображения для сравнения"

        try:
            upstream = requests.get(
                image_url,
                timeout=getattr(settings, 'EMPLOYEE_SERVICE_TIMEOUT', 15),
                verify=bool(getattr(settings, 'EMPLOYEE_SERVICE_VERIFY_SSL', False)),
            )
        except requests.RequestException:
            return None, "Не удалось получить базовое изображение сотрудника"

        if upstream.status_code >= 400 or not upstream.content:
            return None, "Не удалось получить базовое изображение сотрудника"

        try:
            return Image.open(BytesIO(upstream.content)).convert('RGB'), None
        except Exception:
            return None, "Не удалось прочитать изображение из базы данных"

    base_image = getattr(employee, 'base_image', None)
    if not base_image:
        return None, "Сотрудник не имеет базового изображения для сравнения"

    try:
        reference_bytes = base_image.read()
    finally:
        try:
            base_image.close()
        except Exception:
            pass

    try:
        reference_image = Image.open(BytesIO(reference_bytes)).convert('RGB') if reference_bytes else None
    except Exception:
        reference_image = None

    if reference_image is None:
        return None, "Не удалось прочитать изображение из базы данных"

    return reference_image, None


def decode_image_to_pil(image_payload: str):
    if not image_payload:
        return None

    encoded = str(image_payload)
    if ',' in encoded:
        encoded = encoded.split(',', 1)[1]

    try:
        image_bytes = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return None

    if not image_bytes:
        return None

    try:
        image = Image.open(BytesIO(image_bytes))
        return image.convert('RGB')
    except Exception:
        return None


def save_item_image_from_payload(item: Item, image_payload: str):
    image = decode_image_to_pil(image_payload)
    if image is None:
        raise ValueError("Не удалось прочитать формат изображения для проверки сотрудника")

    buffer = BytesIO()
    image.save(buffer, format='JPEG', quality=92)
    buffer.seek(0)

    filename = f"item-verify-{item.slug or item.employee_id or 'employee'}-{int(timezone.now().timestamp())}.jpg"
    item.image.save(filename, ContentFile(buffer.read()), save=False)


def normalize_face_image(image: Image.Image):
    return image.convert('L').resize((160, 160))


def normalize_size_value(raw_value):
    return str(raw_value or '').strip().lower()


def get_product_available_sizes(product_id: int) -> list:
    arrivals = PPEArrival.objects.filter(ppeproduct_id=product_id)
    
    arrived_by_size = {}
    for arrival in arrivals:
        breakdown = arrival.size_breakdown if isinstance(arrival.size_breakdown, dict) else {}
        if breakdown:
            for raw_size, raw_qty in breakdown.items():
                norm_size = normalize_size_value(raw_size)
                if not norm_size:
                    continue
                try:
                    arrived_by_size[norm_size] = arrived_by_size.get(norm_size, 0) + int(raw_qty)
                except (TypeError, ValueError):
                    continue
        elif arrival.size:
            norm_size = normalize_size_value(arrival.size)
            if norm_size:
                try:
                    arrived_by_size[norm_size] = arrived_by_size.get(norm_size, 0) + int(arrival.quantity or 0)
                except (TypeError, ValueError):
                    pass
    
    issued_items = (
        Item.objects
        .filter(
            ppeproduct__id=product_id,
            is_deleted=False,
            affects_stock=True,
        )
        .distinct()
    )
    
    issued_by_size = {}
    product_key = str(product_id)
    for issued_item in issued_items:
        size_map = issued_item.ppe_sizes if isinstance(issued_item.ppe_sizes, dict) else {}
        issued_size = normalize_size_value(size_map.get(product_key, ''))
        if issued_size:
            issued_by_size[issued_size] = issued_by_size.get(issued_size, 0) + get_ppe_issue_quantity(issued_item.ppe_quantities, product_id)
    
    result = []
    for norm_size, arrived_qty in arrived_by_size.items():
        issued_qty = issued_by_size.get(norm_size, 0)
        remaining = max(arrived_qty - issued_qty, 0)
        if remaining > 0:
            result.append({
                'size': norm_size,
                'remaining': remaining,
            })
    
    def sort_key(item):
        try:
            return (0, float(item['size']))
        except ValueError:
            return (1, item['size'])
    
    result.sort(key=sort_key)
    return result


def get_product_size_remaining_quantity(product_id: int, size_value: str) -> int:
    normalized_size = normalize_size_value(size_value)
    if not normalized_size:
        return 0

    arrivals = PPEArrival.objects.filter(ppeproduct_id=product_id)
    arrived_quantity = 0
    for arrival in arrivals:
        breakdown = arrival.size_breakdown if isinstance(arrival.size_breakdown, dict) else {}
        if breakdown:
            for raw_size, raw_qty in breakdown.items():
                if normalize_size_value(raw_size) != normalized_size:
                    continue
                try:
                    arrived_quantity += int(raw_qty)
                except (TypeError, ValueError):
                    continue
            continue

        if normalize_size_value(arrival.size) == normalized_size:
            arrived_quantity += int(arrival.quantity or 0)

    issued_items = (
        Item.objects
        .filter(
            ppeproduct__id=product_id,
            is_deleted=False,
            affects_stock=True,
        )
        .distinct()
    )

    issued_quantity = 0
    product_key = str(product_id)
    for issued_item in issued_items:
        size_map = issued_item.ppe_sizes if isinstance(issued_item.ppe_sizes, dict) else {}
        issued_size = normalize_size_value(size_map.get(product_key, ''))
        if issued_size == normalized_size:
            issued_quantity += get_ppe_issue_quantity(issued_item.ppe_quantities, product_id)

    return max(arrived_quantity - issued_quantity, 0)


def get_product_total_remaining_quantity(product_id: int) -> int:
    arrivals = PPEArrival.objects.filter(ppeproduct_id=product_id)
    arrived_quantity = 0
    for arrival in arrivals:
        breakdown = arrival.size_breakdown if isinstance(arrival.size_breakdown, dict) else {}
        if breakdown:
            for raw_qty in breakdown.values():
                try:
                    arrived_quantity += int(raw_qty)
                except (TypeError, ValueError):
                    continue
            continue

        arrived_quantity += int(arrival.quantity or 0)

    issued_quantity = 0
    for issued_item in (
        Item.objects
        .filter(ppeproduct__id=product_id, is_deleted=False, affects_stock=True)
        .distinct()
    ):
        issued_quantity += get_ppe_issue_quantity(issued_item.ppe_quantities, product_id)

    return max(arrived_quantity - issued_quantity, 0)


FACE_MODEL_DIR = os.path.join(settings.BASE_DIR, 'base', 'ml_models')
YUNET_MODEL_FILENAME = 'face_detection_yunet_2023mar.onnx'
SFACE_MODEL_FILENAME = 'face_recognition_sface_2021dec.onnx'
YUNET_MODEL_URL = 'https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx'
SFACE_MODEL_URL = 'https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx'


def _load_cv2_module():
    try:
        import cv2
        return cv2
    except Exception:
        return None


def _ensure_face_model_file(filename: str, url: str):
    os.makedirs(FACE_MODEL_DIR, exist_ok=True)
    model_path = os.path.join(FACE_MODEL_DIR, filename)
    if os.path.exists(model_path) and os.path.getsize(model_path) > 0:
        return model_path, None

    try:
        response = requests.get(url, timeout=30)
        response.raise_for_status()
    except Exception as exc:
        return None, f'Не удалось загрузить модель: {filename} ({exc})'

    try:
        with open(model_path, 'wb') as file_obj:
            file_obj.write(response.content)
    except Exception as exc:
        return None, f'Не удалось сохранить модель: {filename} ({exc})'

    return model_path, None


@lru_cache(maxsize=1)
def _get_sface_engines():
    cv2 = _load_cv2_module()
    if cv2 is None:
        return None, None, 'Не удалось загрузить OpenCV (cv2) модуль. Убедитесь, что он установлен и доступен.'  

    yunet_path, yunet_error = _ensure_face_model_file(YUNET_MODEL_FILENAME, YUNET_MODEL_URL)
    if yunet_error:
        return None, None, yunet_error

    sface_path, sface_error = _ensure_face_model_file(SFACE_MODEL_FILENAME, SFACE_MODEL_URL)
    if sface_error:
        return None, None, sface_error

    try:
        detector = cv2.FaceDetectorYN.create(yunet_path, '', (320, 320), 0.9, 0.3, 5000)
        recognizer = cv2.FaceRecognizerSF.create(sface_path, '')
        return detector, recognizer, None
    except Exception as exc:
        return None, None, f'SFace engine ishga tushmadi: {exc}'


def _extract_face_embedding(image: Image.Image):
    cv2 = _load_cv2_module()
    detector, recognizer, engine_error = _get_sface_engines()
    if cv2 is None or detector is None or recognizer is None:
        return None, engine_error or 'SFace engine mavjud emas'

    rgb_np = np.asarray(image.convert('RGB'))
    if rgb_np.size == 0:
        return None, 'Изображение пустое.'

    bgr = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2BGR)
    height, width = bgr.shape[:2]
    if width < 20 or height < 20:
        return None, 'Размер изображения слишком мал.'

    detector.setInputSize((width, height))
    _, faces = detector.detect(bgr)
    if faces is None or len(faces) == 0:
        return None, 'Лицо не обнаружено'

    best_face = max(faces, key=lambda face: float(face[2]) * float(face[3]))
    try:
        aligned = recognizer.alignCrop(bgr, best_face)
        embedding = recognizer.feature(aligned)
    except Exception:
        return None, 'Не удалось вычислить вектор признаков лица'

    if embedding is None:
        return None, 'Не удалось вычислить вектор признаков лица'

    return embedding.astype(np.float32), None


def _embedding_similarity_percent(embedding_a: np.ndarray, embedding_b: np.ndarray) -> float:
    vec_a = embedding_a.flatten().astype(np.float32)
    vec_b = embedding_b.flatten().astype(np.float32)

    denominator = float(np.linalg.norm(vec_a) * np.linalg.norm(vec_b))
    if denominator <= 1e-8:
        return 0.0

    cosine = float(np.dot(vec_a, vec_b) / denominator)
    percent = ((cosine + 1.0) / 2.0) * 100.0
    return max(0.0, min(100.0, percent))


@lru_cache(maxsize=1)
def _get_face_cascade_classifier():
    cv2 = _load_cv2_module()
    if cv2 is None:
        return None

    try:
        cascade_path = cv2.data.haarcascades + 'haarcascade_frontalface_default.xml'
        classifier = cv2.CascadeClassifier(cascade_path)
        if classifier.empty():
            return None
        return classifier
    except Exception:
        return None


@lru_cache(maxsize=1)
def _get_eye_cascade_classifier():
    cv2 = _load_cv2_module()
    if cv2 is None:
        return None

    try:
        cascade_path = cv2.data.haarcascades + 'haarcascade_eye_tree_eyeglasses.xml'
        classifier = cv2.CascadeClassifier(cascade_path)
        if classifier.empty():
            return None
        return classifier
    except Exception:
        return None


def extract_primary_face(image: Image.Image):
    cv2 = _load_cv2_module()
    classifier = _get_face_cascade_classifier()
    if cv2 is None or classifier is None:
        return None

    rgb_np = np.asarray(image.convert('RGB'))
    if rgb_np.size == 0:
        return None

    gray = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2GRAY)
    gray = cv2.equalizeHist(gray)

    faces = classifier.detectMultiScale(
        gray,
        scaleFactor=1.1,
        minNeighbors=5,
        minSize=(64, 64),
    )
    if faces is None or len(faces) == 0:
        return None

    x, y, w, h = max(faces, key=lambda f: int(f[2]) * int(f[3]))

    left_trim = int(w * 0.08)
    right_trim = int(w * 0.08)
    top_trim = int(h * 0.05)
    bottom_trim = int(h * 0.12)

    x1 = max(0, int(x) + left_trim)
    y1 = max(0, int(y) + top_trim)
    x2 = min(gray.shape[1], int(x + w) - right_trim)
    y2 = min(gray.shape[0], int(y + h) - bottom_trim)

    if x2 <= x1 or y2 <= y1:
        return None

    face_gray = gray[y1:y2, x1:x2]
    if face_gray.size == 0:
        return None

    face_gray = cv2.resize(face_gray, (160, 160), interpolation=cv2.INTER_AREA)
    return face_gray


def detect_face_boxes(image: Image.Image):
    cv2 = _load_cv2_module()
    if cv2 is None:
        raise ValueError('Сервис распознавания лиц пока не запущен (cv2)')

    rgb_np = np.asarray(image.convert('RGB'))
    if rgb_np.size == 0:
        return []

    detector, _, _ = _get_sface_engines()
    if detector is not None:
        try:
            bgr = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2BGR)
            height, width = bgr.shape[:2]
            detector.setInputSize((width, height))
            _, faces = detector.detect(bgr)
            if faces is not None and len(faces) > 0:
                return [
                    {
                        'x': int(face[0]),
                        'y': int(face[1]),
                        'width': int(face[2]),
                        'height': int(face[3]),
                    }
                    for face in faces
                ]
        except Exception:
            pass

    classifier = _get_face_cascade_classifier()
    if classifier is None:
        raise ValueError('Сервис распознавания лиц пока не запущен (детектор)')

    gray = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2GRAY)
    gray = cv2.equalizeHist(gray)

    faces = classifier.detectMultiScale(
        gray,
        scaleFactor=1.1,
        minNeighbors=6,
        minSize=(64, 64),
    )

    if faces is None or len(faces) == 0:
        return []

    return [
        {
            'x': int(x),
            'y': int(y),
            'width': int(w),
            'height': int(h),
        }
        for x, y, w, h in faces
    ]


def estimate_face_burst_liveness(images: list[Image.Image]) -> dict:
    normalized_images = [image for image in images if image is not None]
    if len(normalized_images) < 3:
        raise ValueError('Для Face ID проверки нужно минимум 3 кадра.')

    face_crops = []
    face_boxes = []

    for image in normalized_images:
        boxes = detect_face_boxes(image)
        if not boxes:
            raise ValueError('Лицо не обнаружено')

        best_box = max(boxes, key=lambda box: int(box['width']) * int(box['height']))
        face_crop = extract_primary_face(image)
        if face_crop is None:
            raise ValueError('Не удалось выделить лицо для Face ID проверки.')

        face_boxes.append(best_box)
        face_crops.append(face_crop.astype(np.float32))

    pixel_differences = []
    box_shifts = []
    scale_changes = []

    for previous_crop, current_crop, previous_box, current_box in zip(
        face_crops,
        face_crops[1:],
        face_boxes,
        face_boxes[1:],
    ):
        pixel_difference = float(np.mean(np.abs(current_crop - previous_crop)) / 255.0 * 100.0)
        pixel_differences.append(pixel_difference)

        previous_center_x = float(previous_box['x']) + float(previous_box['width']) / 2.0
        previous_center_y = float(previous_box['y']) + float(previous_box['height']) / 2.0
        current_center_x = float(current_box['x']) + float(current_box['width']) / 2.0
        current_center_y = float(current_box['y']) + float(current_box['height']) / 2.0
        previous_diagonal = max(
            float((previous_box['width'] ** 2 + previous_box['height'] ** 2) ** 0.5),
            1.0,
        )
        center_shift = float(
            ((current_center_x - previous_center_x) ** 2 + (current_center_y - previous_center_y) ** 2) ** 0.5
        )
        box_shifts.append((center_shift / previous_diagonal) * 100.0)

        previous_area = max(float(previous_box['width'] * previous_box['height']), 1.0)
        current_area = float(current_box['width'] * current_box['height'])
        scale_changes.append(abs(current_area - previous_area) / previous_area * 100.0)

    average_pixel_difference = float(np.mean(pixel_differences)) if pixel_differences else 0.0
    average_box_shift = float(np.mean(box_shifts)) if box_shifts else 0.0
    average_scale_change = float(np.mean(scale_changes)) if scale_changes else 0.0
    motion_score = average_pixel_difference + (average_box_shift * 0.35) + (average_scale_change * 0.15)

    return {
        'motion_score': motion_score,
        'pixel_difference': average_pixel_difference,
        'box_shift': average_box_shift,
        'scale_change': average_scale_change,
        'frame_count': len(normalized_images),
    }


def estimate_face_blink(images: list[Image.Image]) -> dict:
    cv2 = _load_cv2_module()
    eye_classifier = _get_eye_cascade_classifier()
    blink_threshold = float(getattr(settings, 'FACE_ID_BLINK_SCORE_DROP_THRESHOLD', 3.0))
    normalized_images = [image for image in images if image is not None]
    if cv2 is None or eye_classifier is None:
        raise ValueError('Сервис проверки моргания пока не запущен.')
    if len(normalized_images) < 5:
        raise ValueError('Для проверки моргания нужно больше кадров.')

    eye_counts = []
    eye_scores = []

    for image in normalized_images:
        rgb_np = np.asarray(image.convert('RGB'))
        if rgb_np.size == 0:
            raise ValueError('Один из кадров пустой.')

        gray = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2GRAY)
        gray = cv2.equalizeHist(gray)
        boxes = detect_face_boxes(image)
        if not boxes:
            raise ValueError('Лицо не обнаружено')

        best_box = max(boxes, key=lambda box: int(box['width']) * int(box['height']))
        x = max(int(best_box['x']), 0)
        y = max(int(best_box['y']), 0)
        width = max(int(best_box['width']), 1)
        height = max(int(best_box['height']), 1)

        roi = gray[y:min(gray.shape[0], y + int(height * 0.55)), x:min(gray.shape[1], x + width)]
        if roi.size == 0:
            raise ValueError('Не удалось выделить область глаз.')

        min_width = max(int(width * 0.12), 14)
        min_height = max(int(height * 0.08), 10)
        max_width = max(int(width * 0.5), min_width)
        max_height = max(int(height * 0.28), min_height)

        detected_eyes = eye_classifier.detectMultiScale(
            roi,
            scaleFactor=1.05,
            minNeighbors=3,
            minSize=(min_width, min_height),
            maxSize=(max_width, max_height),
        )

        valid_eyes = sorted(
            detected_eyes,
            key=lambda eye: int(eye[2]) * int(eye[3]),
            reverse=True,
        )[:2] if detected_eyes is not None else []

        eye_count = len(valid_eyes)
        eye_counts.append(eye_count)

        if eye_count == 0:
            eye_scores.append(0.0)
            continue

        areas = [float(eye[2] * eye[3]) for eye in valid_eyes]
        normalized_area = (sum(areas) / eye_count) / max(float(width * height), 1.0) * 1000.0
        eye_scores.append((eye_count * 8.0) + normalized_area)

    peak_score = max(eye_scores) if eye_scores else 0.0
    min_score = min(eye_scores) if eye_scores else 0.0
    score_drop = peak_score - min_score

    blink_detected = False
    for frame_index in range(1, len(eye_scores) - 1):
        current_score = eye_scores[frame_index]
        left_peak = max(eye_scores[:frame_index], default=0.0)
        right_peak = max(eye_scores[frame_index + 1 :], default=0.0)
        local_drop = min(left_peak, right_peak) - current_score
        open_before = max(eye_counts[:frame_index], default=0) >= 1 or left_peak >= blink_threshold
        open_after = max(eye_counts[frame_index + 1 :], default=0) >= 1 or right_peak >= blink_threshold

        if local_drop >= blink_threshold and open_before and open_after:
            blink_detected = True
            break

    return {
        'blink_detected': blink_detected,
        'eye_counts': eye_counts,
        'eye_scores': eye_scores,
        'score_drop': score_drop,
    }


def estimate_head_pose_direction(images: list, required_direction: str) -> dict:
    cv2 = _load_cv2_module()
    if cv2 is None:
        return {'passed': True, 'reason': 'cv2_unavailable_skipped'}

    detector, _, _ = _get_sface_engines()
    if detector is None:
        return {'passed': True, 'reason': 'detector_unavailable_skipped'}

    face_3d = np.array([
        (0.0, 0.0, 0.0),
        (-43.3, 32.7, -26.0),
        (43.3, 32.7, -26.0),
        (-28.9, -28.9, -24.1),
        (28.9, -28.9, -24.1),
    ], dtype=np.float64)

    yaw_values = []
    pitch_values = []

    for image in images:
        if image is None:
            continue
        rgb = np.asarray(image.convert('RGB'))
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        h, w = bgr.shape[:2]
        detector.setInputSize((w, h))

        try:
            _, faces = detector.detect(bgr)
        except Exception:
            continue

        if faces is None or len(faces) == 0:
            continue

        best_face = max(faces, key=lambda f: float(f[2]) * float(f[3]))

        x_nt, y_nt = float(best_face[8]), float(best_face[9])
        x_re, y_re = float(best_face[4]), float(best_face[5])
        x_le, y_le = float(best_face[6]), float(best_face[7])
        x_rcm, y_rcm = float(best_face[10]), float(best_face[11])
        x_lcm, y_lcm = float(best_face[12]), float(best_face[13])

        image_2d = np.array([
            (x_nt, y_nt), (x_re, y_re), (x_le, y_le), (x_rcm, y_rcm), (x_lcm, y_lcm),
        ], dtype=np.float64)

        camera_matrix = np.array([
            [float(w), 0, w / 2.0],
            [0, float(w), h / 2.0],
            [0, 0, 1.0],
        ], dtype=np.float64)
        dist_coeffs = np.zeros((4, 1), dtype=np.float64)

        try:
            success, rvec, _ = cv2.solvePnP(
                face_3d, image_2d, camera_matrix, dist_coeffs,
                flags=cv2.SOLVEPNP_ITERATIVE,
            )
            if not success:
                continue

            rmat, _ = cv2.Rodrigues(rvec)
            sy = float(np.sqrt(rmat[0, 0] ** 2 + rmat[1, 0] ** 2))
            if sy > 1e-6:
                pitch = float(np.degrees(np.arctan2(rmat[2, 1], rmat[2, 2])))
                yaw = float(np.degrees(np.arctan2(-rmat[2, 0], sy)))
            else:
                pitch = float(np.degrees(np.arctan2(-rmat[1, 2], rmat[1, 1])))
                yaw = float(np.degrees(np.arctan2(-rmat[2, 0], sy)))

            yaw_values.append(yaw)
            pitch_values.append(pitch)
        except Exception:
            continue

    if not yaw_values:
        return {'passed': True, 'reason': 'no_valid_pose_skipped', 'frames_analyzed': 0}

    yaw_threshold = float(getattr(settings, 'FACE_ID_HEAD_POSE_YAW_THRESHOLD', 15.0))
    pitch_threshold = float(getattr(settings, 'FACE_ID_HEAD_POSE_PITCH_THRESHOLD', 12.0))

    max_right = max(yaw_values)
    max_left = min(yaw_values)
    min_pitch = min(pitch_values)

    if required_direction == 'right':
        passed = max_right >= yaw_threshold
    elif required_direction == 'left':
        passed = max_left <= -yaw_threshold
    elif required_direction == 'up':
        passed = min_pitch <= -pitch_threshold
    else:
        passed = True

    return {
        'passed': passed,
        'required_direction': required_direction,
        'max_right_yaw': round(max_right, 1),
        'max_left_yaw': round(max_left, 1),
        'yaw_range': round(max_right - max_left, 1),
        'frames_analyzed': len(yaw_values),
    }


def estimate_face_turn_score(image: Image.Image) -> float:
    cv2 = _load_cv2_module()
    detector, _, _ = _get_sface_engines()
    if cv2 is None or detector is None:
        raise ValueError('Сервис распознавания лиц пока не запущен (детектор)')

    rgb_np = np.asarray(image.convert('RGB'))
    if rgb_np.size == 0:
        raise ValueError('Face ID изображение пустое.')

    try:
        bgr = cv2.cvtColor(rgb_np, cv2.COLOR_RGB2BGR)
        height, width = bgr.shape[:2]
        detector.setInputSize((width, height))
        _, faces = detector.detect(bgr)
    except Exception as exc:
        raise ValueError('Не удалось обработать изображение лица.') from exc

    if faces is None or len(faces) == 0:
        raise ValueError('Лицо не обнаружено')

    best_face = max(faces, key=lambda face: float(face[2]) * float(face[3]))
    if len(best_face) < 14:
        raise ValueError('Недостаточно данных для проверки поворота головы.')

    landmarks = np.asarray(best_face[4:14], dtype=np.float32).reshape(5, 2)
    left_eye, right_eye = sorted(landmarks[:2], key=lambda point: float(point[0]))
    nose = landmarks[2]
    eye_distance = max(float(right_eye[0] - left_eye[0]), 1.0)
    eye_center_x = float((left_eye[0] + right_eye[0]) / 2.0)
    return float((float(nose[0]) - eye_center_x) / eye_distance)


def _orb_similarity(face_a: np.ndarray, face_b: np.ndarray) -> float:
    cv2 = _load_cv2_module()
    if cv2 is None:
        return 0.0

    try:
        orb = cv2.ORB_create(nfeatures=400)
        keypoints_a, descriptors_a = orb.detectAndCompute(face_a, None)
        keypoints_b, descriptors_b = orb.detectAndCompute(face_b, None)

        if descriptors_a is None or descriptors_b is None:
            return 0.0
        if not keypoints_a or not keypoints_b:
            return 0.0

        matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False)
        knn_matches = matcher.knnMatch(descriptors_a, descriptors_b, k=2)

        good_matches = []
        for pair in knn_matches:
            if len(pair) < 2:
                continue
            first, second = pair
            if first.distance < 0.75 * second.distance:
                good_matches.append(first)

        denominator = max(len(keypoints_a), len(keypoints_b), 1)
        return max(0.0, min(1.0, len(good_matches) / float(denominator)))
    except Exception:
        return 0.0


def _ncc_similarity(face_a: np.ndarray, face_b: np.ndarray) -> float:
    a = face_a.astype(np.float32)
    b = face_b.astype(np.float32)

    a_centered = a - float(np.mean(a))
    b_centered = b - float(np.mean(b))

    denominator = float(np.linalg.norm(a_centered) * np.linalg.norm(b_centered))
    if denominator <= 1e-8:
        return 0.0

    ncc = float(np.sum(a_centered * b_centered) / denominator)
    return max(0.0, min(1.0, (ncc + 1.0) / 2.0))


def _gradient_similarity(face_a: np.ndarray, face_b: np.ndarray) -> float:
    grad_ax = np.diff(face_a.astype(np.float32), axis=1)
    grad_ay = np.diff(face_a.astype(np.float32), axis=0)
    grad_bx = np.diff(face_b.astype(np.float32), axis=1)
    grad_by = np.diff(face_b.astype(np.float32), axis=0)

    grad_a = np.concatenate([grad_ax.flatten(), grad_ay.flatten()])
    grad_b = np.concatenate([grad_bx.flatten(), grad_by.flatten()])

    denominator = float(np.linalg.norm(grad_a) * np.linalg.norm(grad_b))
    if denominator <= 1e-8:
        return 0.0

    similarity = float(np.dot(grad_a, grad_b) / denominator)
    return max(0.0, min(1.0, (similarity + 1.0) / 2.0))


def _hog_similarity(face_a: np.ndarray, face_b: np.ndarray) -> float:
    cv2 = _load_cv2_module()
    if cv2 is None:
        return 0.0

    try:
        resized_a = cv2.resize(face_a.astype(np.uint8), (64, 64), interpolation=cv2.INTER_AREA)
        resized_b = cv2.resize(face_b.astype(np.uint8), (64, 64), interpolation=cv2.INTER_AREA)

        hog = cv2.HOGDescriptor(
            _winSize=(64, 64),
            _blockSize=(16, 16),
            _blockStride=(8, 8),
            _cellSize=(8, 8),
            _nbins=9,
        )

        feature_a = hog.compute(resized_a)
        feature_b = hog.compute(resized_b)

        if feature_a is None or feature_b is None:
            return 0.0

        vec_a = feature_a.flatten().astype(np.float32)
        vec_b = feature_b.flatten().astype(np.float32)

        denominator = float(np.linalg.norm(vec_a) * np.linalg.norm(vec_b))
        if denominator <= 1e-8:
            return 0.0

        cosine = float(np.dot(vec_a, vec_b) / denominator)
        return max(0.0, min(1.0, (cosine + 1.0) / 2.0))
    except Exception:
        return 0.0


def calculate_face_identity_similarity(reference_image: Image.Image, captured_image: Image.Image) -> float:
    if reference_image is None or captured_image is None:
        return 0.0

    if _load_cv2_module() is None:
        raise ValueError('Сервис распознавания лиц пока не запущен (cv2)')

    reference_embedding, reference_embedding_error = _extract_face_embedding(reference_image)
    captured_embedding, captured_embedding_error = _extract_face_embedding(captured_image)

    if reference_embedding is None or captured_embedding is None:
        if reference_embedding is None and captured_embedding is None:
            raise ValueError(reference_embedding_error or captured_embedding_error or 'Лица на изображениях не обнаружены')
        if reference_embedding is None:
            raise ValueError(reference_embedding_error or 'Лицо на сохраненном изображении не обнаружено')
        raise ValueError(captured_embedding_error or 'Лицо на изображении с камеры не обнаружено')

    return _embedding_similarity_percent(reference_embedding, captured_embedding)


def calculate_face_similarity(reference_image: Image.Image, captured_image: Image.Image) -> float:
    if reference_image is None or captured_image is None:
        return 0.0

    if _load_cv2_module() is None:
        raise ValueError('Сервис распознавания лиц пока не запущен (cv2)')

    reference_embedding, reference_embedding_error = _extract_face_embedding(reference_image)
    captured_embedding, captured_embedding_error = _extract_face_embedding(captured_image)

    embedding_similarity = None
    if reference_embedding is not None and captured_embedding is not None:
        embedding_similarity = _embedding_similarity_percent(reference_embedding, captured_embedding)

    ref_face = extract_primary_face(reference_image)
    cap_face = extract_primary_face(captured_image)

    if ref_face is None or cap_face is None:
        if embedding_similarity is not None:
            return embedding_similarity
        if ref_face is None and cap_face is None:
            raise ValueError(reference_embedding_error or captured_embedding_error or 'Лица на изображениях не обнаружены')
        if ref_face is None:
            raise ValueError(reference_embedding_error or 'Лицо на сохраненном изображении не обнаружено')
        raise ValueError(captured_embedding_error or 'Лицо на изображении с камеры не обнаружено')

    ref_np = np.asarray(ref_face, dtype=np.float32)
    cap_np = np.asarray(cap_face, dtype=np.float32)

    ref_eq = ref_np.copy()
    cap_eq = cap_np.copy()
    cv2 = _load_cv2_module()
    if cv2 is not None:
        ref_eq = cv2.equalizeHist(ref_eq.astype(np.uint8)).astype(np.float32)
        cap_eq = cv2.equalizeHist(cap_eq.astype(np.uint8)).astype(np.float32)

    diff = np.abs(ref_eq - cap_eq)
    pixel_similarity = 1.0 - float(np.mean(diff) / 255.0)

    ref_hist, _ = np.histogram(ref_eq.flatten(), bins=64, range=(0, 256), density=True)
    cap_hist, _ = np.histogram(cap_eq.flatten(), bins=64, range=(0, 256), density=True)
    hist_distance = float(np.sum(np.abs(ref_hist - cap_hist)))
    hist_similarity = max(0.0, min(1.0, 1.0 - (hist_distance / 2.0)))

    ncc_similarity = _ncc_similarity(ref_eq, cap_eq)
    gradient_similarity = _gradient_similarity(ref_eq, cap_eq)
    hog_similarity = _hog_similarity(ref_eq, cap_eq)
    orb_similarity = _orb_similarity(ref_eq.astype(np.uint8), cap_eq.astype(np.uint8))

    combined_similarity = (
        (pixel_similarity * 0.10)
        + (hist_similarity * 0.07)
        + (ncc_similarity * 0.33)
        + (gradient_similarity * 0.22)
        + (hog_similarity * 0.18)
        + (orb_similarity * 0.10)
    )
    classic_similarity = max(0.0, min(1.0, combined_similarity)) * 100.0

    if embedding_similarity is None:
        return classic_similarity

    high_accuracy_similarity = (embedding_similarity * 0.80) + (classic_similarity * 0.20)
    return max(0.0, min(100.0, high_accuracy_similarity))


def add_calendar_months(value: dt.datetime, months: int) -> dt.datetime:
    if months <= 0:
        return value

    month_index = (value.month - 1) + months
    year = value.year + month_index // 12
    month = (month_index % 12) + 1
    day = min(value.day, monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def get_next_issue_ready_date(issued_at: dt.datetime, renewal_months: int) -> dt.datetime:
    adjusted_months = max(int(renewal_months or 0) - 1, 0)
    return add_calendar_months(issued_at, adjusted_months)


def get_months_remaining(now_dt: dt.datetime, due_dt: dt.datetime) -> int:
    if now_dt >= due_dt:
        return 0

    months = (due_dt.year - now_dt.year) * 12 + (due_dt.month - now_dt.month)
    projected = add_calendar_months(now_dt, months)
    if projected < due_dt:
        months += 1
    return max(months, 1)


def _ru_plural(value: int, one: str, few: str, many: str) -> str:
    mod10 = value % 10
    mod100 = value % 100
    if mod10 == 1 and mod100 != 11:
        return one
    if 2 <= mod10 <= 4 and not (12 <= mod100 <= 14):
        return few
    return many


def format_remaining_period_ru(months: int) -> str:
    total_months = max(int(months or 0), 0)
    years = total_months // 12
    rem_months = total_months % 12

    parts = []
    if years > 0:
        parts.append(f"{years} {_ru_plural(years, 'год', 'года', 'лет')}")
    if rem_months > 0:
        parts.append(f"{rem_months} {_ru_plural(rem_months, 'месяц', 'месяца', 'месяцев')}")
    if not parts:
        parts.append("0 месяцев")

    return " ".join(parts)


def _build_rules_dict_for_product(product_id):
    rules = {}
    for rule in PositionPPERenewalRule.objects.filter(ppeproduct_id=product_id).only(
        'department_service_id', 'position_key', 'renewal_months'
    ):
        rules[(rule.department_service_id, rule.position_key)] = int(rule.renewal_months or 0)
    return rules


def _renewal_months_from_snapshot(snapshot, rules_by_key, default_months):
    dept = (snapshot or {}).get('department') or {}
    try:
        dept_id = int(dept.get('id') or 0) or None
    except (TypeError, ValueError):
        dept_id = None
    pos_key = normalize_employee_position((snapshot or {}).get('position', ''))
    if pos_key:
        if dept_id is not None:
            v = rules_by_key.get((dept_id, pos_key))
            if v is not None:
                return v
        v = rules_by_key.get((None, pos_key))
        if v is not None:
            return v
    return default_months


def get_due_soon_product_latest_item_ids(days: int = 30, product_name: str = 'Spez odejda', product_id: int | None = None):
    now_dt = timezone.now()
    deadline = now_dt + dt.timedelta(days=days)

    target_product = None
    if product_id is not None:
        target_product = PPEProduct.objects.filter(id=product_id, is_active=True).first()
    elif product_name:
        target_product = PPEProduct.objects.filter(name__iexact=product_name, is_active=True).first()

    if not target_product:
        return []

    rules_by_key = _build_rules_dict_for_product(target_product.id)
    default_months = int(target_product.renewal_months or 0)

    latest_item_with_product_subquery = (
        Item.objects
        .filter(employee_service_id=OuterRef('employee_service_id'), ppeproduct__id=target_product.id, is_deleted=False)
        .order_by('-issued_at', '-id')
        .values('id')[:1]
    )

    latest_items_with_product = (
        Item.objects
        .filter(ppeproduct__id=target_product.id, is_deleted=False)
        .annotate(_latest_item_with_product_id=Subquery(latest_item_with_product_subquery))
        .filter(id=F('_latest_item_with_product_id'))
        .only('id', 'issued_at', 'employee_snapshot', 'ppe_quantities')
        .distinct()
    )

    result_ids = []
    for item in latest_items_with_product:
        if not item.issued_at:
            continue
        renewal_months = _renewal_months_from_snapshot(item.employee_snapshot, rules_by_key, default_months)
        renewal_months *= get_ppe_issue_quantity(item.ppe_quantities, target_product.id)
        if renewal_months <= 0:
            continue
        due_date = add_calendar_months(item.issued_at, renewal_months)
        if now_dt <= due_date < deadline:
            result_ids.append(item.id)

    return result_ids


def get_overdue_product_latest_item_ids(product_id: int | None = None):
    now_dt = timezone.now()

    if product_id is not None:
        target_product = PPEProduct.objects.filter(id=product_id, is_active=True).first()
        if not target_product:
            return []

        rules_by_key = _build_rules_dict_for_product(target_product.id)
        default_months = int(target_product.renewal_months or 0)

        latest_item_with_product_subquery = (
            Item.objects
            .filter(employee_service_id=OuterRef('employee_service_id'), ppeproduct__id=target_product.id, is_deleted=False)
            .order_by('-issued_at', '-id')
            .values('id')[:1]
        )

        latest_items_with_product = (
            Item.objects
            .filter(ppeproduct__id=target_product.id, is_deleted=False)
            .annotate(_latest_item_with_product_id=Subquery(latest_item_with_product_subquery))
            .filter(id=F('_latest_item_with_product_id'))
            .only('id', 'issued_at', 'employee_snapshot', 'ppe_quantities')
            .distinct()
        )

        result_ids = []
        for item in latest_items_with_product:
            if not item.issued_at:
                continue
            renewal_months = _renewal_months_from_snapshot(item.employee_snapshot, rules_by_key, default_months)
            renewal_months *= get_ppe_issue_quantity(item.ppe_quantities, target_product.id)
            if renewal_months <= 0:
                continue
            due_date = add_calendar_months(item.issued_at, renewal_months)
            if due_date < now_dt:
                result_ids.append(item.id)

        return result_ids
    else:
        rules_by_key = {}
        for rule in PositionPPERenewalRule.objects.only(
            'department_service_id', 'position_key', 'ppeproduct_id', 'renewal_months'
        ):
            key = (rule.department_service_id, rule.position_key, rule.ppeproduct_id)
            rules_by_key[key] = int(rule.renewal_months or 0)

        product_default_months = {
            p.id: int(p.renewal_months or 0)
            for p in PPEProduct.objects.filter(is_active=True).only('id', 'renewal_months')
        }
        active_product_ids = set(product_default_months.keys())

        def _renewal_months_global(product_id, snapshot):
            dept = (snapshot or {}).get('department') or {}
            try:
                dept_id = int(dept.get('id') or 0) or None
            except (TypeError, ValueError):
                dept_id = None
            pos_key = normalize_employee_position((snapshot or {}).get('position', ''))
            if pos_key:
                if dept_id is not None:
                    v = rules_by_key.get((dept_id, pos_key, product_id))
                    if v is not None:
                        return v
                v = rules_by_key.get((None, pos_key, product_id))
                if v is not None:
                    return v
            return product_default_months.get(product_id, 0)

        latest_item_subquery = (
            Item.objects
            .filter(employee_service_id=OuterRef('employee_service_id'), is_deleted=False)
            .order_by('-issued_at', '-id')
            .values('id')[:1]
        )

        latest_items = (
            Item.objects
            .filter(is_deleted=False)
            .annotate(_latest_item_id=Subquery(latest_item_subquery))
            .filter(id=F('_latest_item_id'))
            .prefetch_related('ppeproduct')
            .only('id', 'issued_at', 'employee_snapshot', 'ppe_quantities')
            .distinct()
        )

        result_ids = []
        for item in latest_items:
            if not item.issued_at:
                continue
            for product in item.ppeproduct.all():
                if product.id not in active_product_ids:
                    continue
                renewal_months = _renewal_months_global(product.id, item.employee_snapshot)
                renewal_months *= get_ppe_issue_quantity(item.ppe_quantities, product.id)
                if renewal_months <= 0:
                    continue
                due_date = add_calendar_months(item.issued_at, renewal_months)
                if due_date < now_dt:
                    result_ids.append(item.id)
                    break

        return result_ids


def annotate_latest_item_history(queryset):
    """Adds latest_history_date / latest_history_user so ItemSerializer does not run
    two history queries per row."""
    latest_item_history = (
        Item.history.model.objects
        .filter(id=OuterRef('pk'))
        .order_by('-history_date', '-history_id')
    )
    return queryset.annotate(
        latest_history_date=Subquery(latest_item_history.values('history_date')[:1]),
        latest_history_user=Subquery(latest_item_history.values('history_user__username')[:1]),
    )


def load_issue_history_by_employee(employee_service_ids):
    """{employee_service_id: [Item, ...]} newest first, with everything
    ItemSerializer.get_issue_history() needs already loaded."""
    issues_by_employee = {employee_id: [] for employee_id in employee_service_ids if employee_id is not None}
    if not issues_by_employee:
        return issues_by_employee

    confirmed_pending_prefetch = Prefetch(
        'pending_source',
        queryset=PendingItemIssue.objects.filter(
            status=PendingItemIssue.STATUS_CONFIRMED
        ).order_by('-confirmed_at'),
        to_attr='_confirmed_pending',
    )
    issues = (
        Item.objects
        .filter(employee_service_id__in=list(issues_by_employee.keys()), is_deleted=False)
        .select_related('issued_by')
        .prefetch_related('ppeproduct', confirmed_pending_prefetch)
        .order_by('-issued_at', '-id')
    )
    for issue in issues:
        issues_by_employee[issue.employee_service_id].append(issue)
    return issues_by_employee


_TABLE_ROW_EXTRA_KEYS = ('latest_item_id', 'history_date', 'history_user')


def build_employee_table_rows(employee_queryset, include_issue_history=False, latest_items_by_id=None):
    """One table row per employee: the serialized latest Item if the employee has one,
    otherwise an employee-only row.

    latest_items_by_id: optional {item_id: Item} already loaded by the caller (ideally
    via annotate_latest_item_history + prefetch 'ppeproduct'); avoids loading them again."""
    employees = []
    for employee in employee_queryset:
        # build_employee_snapshot() keeps only employee fields, so the table-specific keys
        # the caller put on the row (latest_item_id, history_*) are kept separately.
        extras = {key: employee.get(key) for key in _TABLE_ROW_EXTRA_KEYS} if isinstance(employee, dict) else {}
        employees.append((build_employee_snapshot(employee), extras))
    if not employees:
        return []

    latest_item_ids = list(dict.fromkeys(
        extras['latest_item_id'] for _, extras in employees if extras.get('latest_item_id')
    ))

    if latest_items_by_id is None:
        latest_items = list(
            annotate_latest_item_history(
                Item.objects.filter(id__in=latest_item_ids, is_deleted=False)
            )
            .select_related('issued_by')
            .prefetch_related('ppeproduct')
        ) if latest_item_ids else []
    else:
        latest_items = [latest_items_by_id[item_id] for item_id in latest_item_ids if item_id in latest_items_by_id]
    latest_item_map = {item.id: item for item in latest_items}

    # Each row already holds the live employee payload of its latest item, so use it
    # instead of asking employee_service for the same employees again.
    owner_by_item_id = {}
    for snapshot, extras in employees:
        item = latest_item_map.get(extras.get('latest_item_id'))
        if item is not None and item.id not in owner_by_item_id and getattr(item, '_employee_snapshot_override', None) is None:
            owner_by_item_id[item.id] = snapshot
    if owner_by_item_id:
        owner_payloads = apply_local_face_id_overrides_bulk(list(owner_by_item_id.values()))
        for item_id, payload in zip(owner_by_item_id.keys(), owner_payloads):
            latest_item_map[item_id]._employee_snapshot_override = payload

    serializer_context = {}
    if include_issue_history:
        serializer_context['include_issue_history'] = True
        serializer_context['issues_by_employee'] = load_issue_history_by_employee(
            {item.employee_service_id for item in latest_items}
        )

    rows = []
    for employee_data, extras in employees:
        latest_item_id = extras.get('latest_item_id')
        if latest_item_id and latest_item_id in latest_item_map:
            rows.append(ItemSerializer(latest_item_map[latest_item_id], context=serializer_context).data)
            continue

        rows.append({
            'id': employee_data.get('id'),
            'slug': None,
            'employee_slug': employee_data.get('slug'),
            'employee': employee_data,
            'issued_at': None,
            'next_due_date': None,
            'issued_by_info': None,
            'ppeproduct_info': [],
            'issue_history': [],
            'history_date': extras.get('history_date'),
            'history_user': extras.get('history_user'),
            'isActive': employee_data.get('is_active', employee_data.get('isActive', True)),
        })

    return rows


def get_due_soon_employee_ppe_rows(days: int = 30):
    cache_key = f'due_soon_employee_ppe_rows:{int(days)}'
    cached_rows = cache.get(cache_key)
    if cached_rows is not None:
        return cached_rows

    now_dt = timezone.now()
    deadline = now_dt + dt.timedelta(days=days)

    dept_lookup, global_lookup = build_position_ppe_rules_lookup()

    latest_items = (
        Item.objects
        .filter(is_deleted=False, ppeproduct__is_active=True)
        .select_related('issued_by')
        .prefetch_related('ppeproduct')
        .order_by('-issued_at', '-id')
        .distinct()
    )
    attach_employee_snapshots(latest_items)

    latest_by_pair = {}
    for item in latest_items:
        products = [p for p in item.ppeproduct.all() if p.is_active]
        for product in products:
            pair_key = (item.employee_service_id, product.id)
            if pair_key not in latest_by_pair:
                latest_by_pair[pair_key] = (item, product)

    rows = []
    for item, product in latest_by_pair.values():
        renewal_months = lookup_effective_renewal_months(
            product, item.employee, dept_lookup, global_lookup
        )
        renewal_months *= item.quantity_for(product.id, product.max_issue_quantity)
        if renewal_months <= 0 or not item.issued_at:
            continue

        due_date = add_calendar_months(item.issued_at, renewal_months)
        if not (now_dt <= due_date < deadline):
            continue

        employee = item.employee
        employee_name = ' '.join(
            part for part in [employee.last_name, employee.first_name, employee.surname] if part
        ).strip()
        size_value = ''
        if isinstance(item.ppe_sizes, dict):
            size_value = str(item.ppe_sizes.get(str(product.id)) or '').strip()

        days_remaining = max((due_date.date() - now_dt.date()).days, 0)
        if days_remaining == 0:
            remaining_text = 'Сегодня'
        elif days_remaining < 32:
            remaining_text = f'{days_remaining} дн.'
        else:
            remaining_text = format_remaining_period_ru(get_months_remaining(now_dt, due_date))

        rows.append({
            'item_id': item.id,
            'item_slug': item.slug,
            'employee_id': item.employee_service_id,
            'employee_slug': item.employee_slug,
            'employee_name': employee_name,
            'tabel_number': employee.tabel_number,
            'department_name': employee.department.name if getattr(employee, 'department', None) else '',
            'section_name': employee.section.name if getattr(employee, 'section', None) else '',
            'position': employee.position or '',
            'product_id': product.id,
            'product_name': product.name,
            'quantity': item.quantity_for(product.id, product.max_issue_quantity),
            'size': size_value,
            'issued_at': item.issued_at.isoformat() if item.issued_at else None,
            'due_date': due_date.isoformat() if due_date else None,
            'days_remaining': days_remaining,
            'remaining_text': remaining_text,
        })

    rows.sort(
        key=lambda row: (
            row['days_remaining'],
            row['due_date'] or '',
            row['department_name'],
            row['section_name'],
            row['employee_name'],
            row['product_name'],
        )
    )
    cache.set(cache_key, rows, timeout=120)
    return rows


def build_employee_only_item_payload(employee):
    employee_data = build_employee_snapshot(employee)
    return {
        'id': None,
        'slug': None,
        'employee_slug': employee_data.get('slug'),
        'employee': employee_data,
        'issued_at': None,
        'next_due_date': None,
        'issued_by': None,
        'issued_by_info': None,
        'isActive': employee_data.get('is_active', employee_data.get('isActive', True)),
        'ppeproduct': [],
        'ppeproduct_info': [],
        'issue_history': [],
        'history_date': employee_data.get('history_date'),
        'history_user': employee_data.get('history_user'),
    }




from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response


class EmployeePagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 1000


class ItemsPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 1000


from transliterate import translit


class AllEmployeeApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]
    pagination_class = EmployeePagination

    def get(self, request, *args, **kwargs):
        search = request.GET.get('search', '').strip()
        tabel_number = request.GET.get('tabel_number')
        department = str(request.GET.get('department', '')).strip().lower()
        section = str(request.GET.get('section', '')).strip().lower()
        history_date = request.GET.get('history_date')
        history_user = request.GET.get('history_user')

        employees_payload = list_employees_bootstrapped(search=search or None, tabel_number=tabel_number or None)
        employees = [build_employee_snapshot(employee) for employee in extract_employee_results(employees_payload)]

        if department:
            employees = [
                employee for employee in employees
                if department in str((employee.get('department') or {}).get('name') or '').lower()
            ]

        if section:
            employees = [
                employee for employee in employees
                if section in str((employee.get('section') or {}).get('name') or '').lower()
            ]

        if history_date:
            employees = [
                employee for employee in employees
                if str(employee.get('history_date') or '').startswith(history_date)
            ]

        if history_user:
            history_user_value = history_user.lower()
            employees = [
                employee for employee in employees
                if history_user_value in str(employee.get('history_user') or '').lower()
            ]

        no_pagination = request.GET.get('no_pagination', '').lower() == 'true'
        if no_pagination:
            return Response(employees)

        paginator = self.pagination_class()
        result_page = paginator.paginate_queryset(employees, request)
        return paginator.get_paginated_response(result_page)


def _compute_info_employee_counts(due_days: int):
    cache_key = f'info_employee_counts:{int(due_days)}'
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    now_dt = timezone.now()
    deadline = now_dt + dt.timedelta(days=due_days)

    rules_by_key = {}
    for rule in PositionPPERenewalRule.objects.only(
        'department_service_id', 'section_service_id', 'position_key', 'ppeproduct_id', 'renewal_months'
    ):
        key = (rule.department_service_id, rule.section_service_id, rule.position_key, rule.ppeproduct_id)
        rules_by_key[key] = int(rule.renewal_months or 0)

    products = list(PPEProduct.objects.filter(is_active=True).order_by('name'))
    active_product_ids = {p.id for p in products}
    product_default_months = {p.id: int(p.renewal_months or 0) for p in products}

    def _renewal_months(product_id, dept_id, section_id, pos_key):
        if pos_key:
            if dept_id is not None and section_id is not None:
                v = rules_by_key.get((dept_id, section_id, pos_key, product_id))
                if v is not None:
                    return v
            if dept_id is not None:
                v = rules_by_key.get((dept_id, None, pos_key, product_id))
                if v is not None:
                    return v
            v = rules_by_key.get((None, None, pos_key, product_id))
            if v is not None:
                return v
        return product_default_months.get(product_id, 0)

    def _parse_snapshot(item):
        snapshot = item.employee_snapshot or {}
        dept = snapshot.get('department') or {}
        try:
            dept_id = int(dept.get('id') or 0) or None
        except (TypeError, ValueError):
            dept_id = None
        section = snapshot.get('section') or {}
        try:
            section_id = int(section.get('id') or 0) or None
        except (TypeError, ValueError):
            section_id = None
        pos_key = normalize_employee_position(snapshot.get('position', ''))
        return dept_id, section_id, pos_key

    all_items = list(
        Item.objects
        .filter(is_deleted=False)
        .prefetch_related('ppeproduct')
        .only('id', 'employee_service_id', 'issued_at', 'employee_snapshot')
        .order_by('employee_service_id', '-issued_at', '-id')
    )

    latest_by_emp_product = {}
    latest_by_emp = {}

    for item in all_items:
        if not item.issued_at:
            continue
        emp_id = item.employee_service_id
        if emp_id not in latest_by_emp:
            latest_by_emp[emp_id] = item
        for product in item.ppeproduct.all():
            if product.id not in active_product_ids:
                continue
            key = (emp_id, product.id)
            if key not in latest_by_emp_product:
                latest_by_emp_product[key] = item

    product_due_counts = {}
    for (emp_id, prod_id), item in latest_by_emp_product.items():
        dept_id, section_id, pos_key = _parse_snapshot(item)
        months = _renewal_months(prod_id, dept_id, section_id, pos_key)
        if months <= 0:
            continue
        due_date = add_calendar_months(item.issued_at, months)
        if now_dt <= due_date < deadline:
            product_due_counts[prod_id] = product_due_counts.get(prod_id, 0) + 1

    overdue_count = 0
    for emp_id, item in latest_by_emp.items():
        if not item.issued_at:
            continue
        dept_id, section_id, pos_key = _parse_snapshot(item)
        for product in item.ppeproduct.all():
            if product.id not in active_product_ids:
                continue
            months = _renewal_months(product.id, dept_id, section_id, pos_key)
            if months <= 0:
                continue
            if add_calendar_months(item.issued_at, months) < now_dt:
                overdue_count += 1
                break

    result = (products, product_due_counts, overdue_count)
    cache.set(cache_key, result, timeout=120)
    return result


def _latest_exam_records_by_employee():
    records = (
        EmployeeExamRecord.objects
        .exclude(next_exam_date__isnull=True)
        .order_by('employee_slug', '-exam_date', '-id')
    )
    latest_by_slug = {}
    for record in records:
        if record.employee_slug not in latest_by_slug:
            latest_by_slug[record.employee_slug] = record
    return latest_by_slug


def _compute_exam_due_overdue_counts(due_days: int):
    cache_key = f'exam_due_overdue_counts:{int(due_days)}'
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    today = timezone.now().date()
    threshold = today + dt.timedelta(days=due_days)

    due_count = 0
    overdue_count = 0
    for record in _latest_exam_records_by_employee().values():
        if record.next_exam_date < today:
            overdue_count += 1
        elif record.next_exam_date < threshold:
            due_count += 1

    result = (due_count, overdue_count)
    cache.set(cache_key, result, timeout=120)
    return result


def build_exam_employee_rows(due_days: int, overdue: bool):
    today = timezone.now().date()
    threshold = today + dt.timedelta(days=due_days)

    matching = {}
    for slug, record in _latest_exam_records_by_employee().items():
        if overdue:
            if record.next_exam_date < today:
                matching[slug] = record
        elif today <= record.next_exam_date < threshold:
            matching[slug] = record

    if not matching:
        return []

    employee_map = fetch_employees_map_by_slugs(list(matching.keys()))

    rows = []
    for slug, record in matching.items():
        employee_snapshot = employee_map.get(slug)
        if not employee_snapshot:
            continue
        rows.append({
            'id': employee_snapshot.get('id'),
            'slug': None,
            'employee_slug': employee_snapshot.get('slug'),
            'employee': employee_snapshot,
            'issued_at': None,
            'next_due_date': None,
            'issued_by_info': None,
            'ppeproduct_info': [],
            'issue_history': [],
            'history_date': None,
            'history_user': None,
            'isActive': True,
            'exam_date': record.exam_date.isoformat() if record.exam_date else None,
            'next_exam_date': record.next_exam_date.isoformat() if record.next_exam_date else None,
            'exam_result': record.result,
        })

    return rows


class InfoEmployeeApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def get(request, *args, **kwargs):
        all_employees_count = cache.get('info_employee_all_employees_count')
        if all_employees_count is None:
            try:
                employees_payload = list_employees_bootstrapped(no_pagination=False, page=1, page_size=1)
                if isinstance(employees_payload, dict):
                    all_employees_count = int(employees_payload.get('count', 0) or 0)
                else:
                    all_employees_count = len(extract_employee_results(employees_payload))
            except EmployeeServiceClientError:
                all_employees_count = Employee.objects.filter(is_deleted=False).count()
            cache.set('info_employee_all_employees_count', all_employees_count, timeout=120)

        # Pages that only show the employee total (e.g. PPE issuance) skip the
        # due/overdue statistics, which scan every issued item.
        if request.query_params.get('only') == 'all_employee_count':
            return Response({"all_employee_count": all_employees_count})

        raw_due_days = request.query_params.get('due_days', '30')
        try:
            due_days = int(raw_due_days)
        except (TypeError, ValueError):
            due_days = 30
        due_days = max(1, due_days)

        products, product_due_counts, overdue_count = _compute_info_employee_counts(due_days)

        ppe_product_name = request.query_params.get('ppe_product_name', '')
        due_spez_count = 0
        if ppe_product_name:
            spez = next((p for p in products if p.name.lower() == ppe_product_name.lower()), None)
            if spez:
                due_spez_count = product_due_counts.get(spez.id, 0)

        due_products = [
            {"id": p.id, "name": p.name, "due_count": product_due_counts.get(p.id, 0)}
            for p in products
        ]
        due_counts = {p.name: product_due_counts.get(p.id, 0) for p in products}

        exam_due_count, exam_overdue_count = _compute_exam_due_overdue_counts(due_days)

        return Response({
            "due_days": due_days,
            "all_employee_count": all_employees_count,
            "all_active_employee_count": due_spez_count,
            "due_spez_item_count": due_spez_count,
            "exam_due_count": exam_due_count,
            "exam_overdue_count": exam_overdue_count,
            "due_product_counts": due_counts,
            "due_products": due_products,
            "overdue_count": overdue_count,
            "all_compyuters_count": all_employees_count,
            "all_worked_compyuters_count": due_spez_count,
        })


class DueSoonEmployeePPEApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def get(request, *args, **kwargs):
        permission_error = ensure_can_view_dashboard_due_cards(request)
        if permission_error:
            return permission_error

        raw_due_days = request.query_params.get('due_days', '30')
        try:
            due_days = int(raw_due_days)
        except (TypeError, ValueError):
            due_days = 30
        due_days = max(1, due_days)

        raw_product_id = request.query_params.get('product_id')
        try:
            product_id = int(raw_product_id) if raw_product_id not in [None, ''] else None
        except (TypeError, ValueError):
            product_id = None

        raw_page = request.query_params.get('page', '1')
        try:
            page = int(raw_page)
        except (TypeError, ValueError):
            page = 1
        page = max(1, page)

        raw_page_size = request.query_params.get('page_size', '50')
        try:
            page_size = int(raw_page_size)
        except (TypeError, ValueError):
            page_size = 50
        page_size = min(max(1, page_size), 200)

        search = str(request.query_params.get('search', '')).strip()
        search_lower = search.lower()

        all_rows = get_due_soon_employee_ppe_rows(days=due_days)

        product_counts = {}
        for row in all_rows:
            current = product_counts.get(row['product_id'])
            if current is None:
                product_counts[row['product_id']] = {
                    'id': row['product_id'],
                    'name': row['product_name'],
                    'due_count': 1,
                }
            else:
                current['due_count'] += 1

        filtered_rows = all_rows
        if product_id is not None:
            filtered_rows = [r for r in filtered_rows if r['product_id'] == product_id]
        if search_lower:
            filtered_rows = [
                r for r in filtered_rows
                if search_lower in ' '.join([
                    r['employee_name'],
                    r['tabel_number'],
                    r['department_name'],
                    r['section_name'],
                    r['position'],
                    r['product_name'],
                    r['size'],
                ]).lower()
            ]

        summary_map = {}
        for row in filtered_rows:
            normalized_size = str(row.get('size') or '').strip() or '-'
            summary_key = (row['product_id'], normalized_size)
            current = summary_map.get(summary_key)
            if current is None:
                summary_map[summary_key] = {
                    'product_id': row['product_id'],
                    'product_name': row['product_name'],
                    'size': normalized_size,
                    'count': 1,
                    'label': f"{row['product_name']} (Размер {normalized_size})",
                    'quantity_text': '1',
                    'requirement_text': f"{row['product_name']} (Размер {normalized_size}) 1",
                }
            else:
                current['count'] += 1
                current['quantity_text'] = str(current['count'])
                current['requirement_text'] = f"{current['product_name']} (Размер {current['size']}) {current['count']}"

        summary = sorted(
            summary_map.values(),
            key=lambda row: (-row['count'], row['label'].lower()),
        )

        paginator = Paginator(filtered_rows, page_size)
        page_obj = paginator.get_page(page)
        paginated_results = list(page_obj.object_list)

        products = sorted(product_counts.values(), key=lambda product: product['name'].lower())

        return Response({
            'due_days': due_days,
            'selected_product_id': product_id,
            'search': search,
            'total_count': len(filtered_rows),
            'page': page_obj.number,
            'page_size': page_size,
            'total_pages': paginator.num_pages,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous(),
            'products': products,
            'summary': summary,
            'results': paginated_results,
        })


class EmployeeImportExcelApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _cell_value(row, key, default=''):
        value = row.get(key, default)
        if pd.isna(value):
            return default
        return value

    @staticmethod
    def _cell_str(row, key, default=''):
        value = EmployeeImportExcelApiView._cell_value(row, key, default)
        return str(value).strip()

    @staticmethod
    def _cell_date(row, key):
        value = EmployeeImportExcelApiView._cell_value(row, key, None)
        if value in [None, '']:
            return None

        parsed = pd.to_datetime(value, errors='coerce')
        if pd.isna(parsed):
            return None
        return parsed.date()

    @staticmethod
    def post(request, *args, **kwargs):
        permission_error = ensure_can_manage_employees(request)
        if permission_error:
            return permission_error

        file_obj = request.FILES.get('file')
        if not file_obj:
            return Response({'error': 'Excel fayl topilmadi (file).'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            dataframe = pd.read_excel(file_obj)
        except Exception as exc:
            return Response({'error': f'Excel faylni o\'qib bo\'lmadi: {exc}'}, status=status.HTTP_400_BAD_REQUEST)

        required_columns = [
            'Фамилия',
            'Имя',
            'Отчество',
            'Табельный номер',
            'Пол',
            'Рост',
            'Размер одежды',
            'Размер обуви',
            'Цех',
            'Отдел',
            'Должность',
            'Дата приема на работу',
            'Дата последнего изменения должности',
        ]

        missing_columns = [column for column in required_columns if column not in dataframe.columns]
        if missing_columns:
            return Response(
                {'error': f'Majburiy ustunlar topilmadi: {", ".join(missing_columns)}'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        created_count = 0
        updated_count = 0
        skipped_count = 0
        row_errors = []

        for index, row in dataframe.iterrows():
            row_number = index + 2
            try:
                tabel_number = EmployeeImportExcelApiView._cell_str(row, 'Табельный номер')
                if not tabel_number:
                    skipped_count += 1
                    continue

                last_name = EmployeeImportExcelApiView._cell_str(row, 'Фамилия')
                first_name = EmployeeImportExcelApiView._cell_str(row, 'Имя')
                surname = EmployeeImportExcelApiView._cell_str(row, 'Отчество')

                gender_raw = EmployeeImportExcelApiView._cell_str(row, 'Пол').upper()
                if gender_raw in ['M', 'М', 'МУЖ', 'МУЖСКОЙ', 'MALE']:
                    gender_value = 'M'
                elif gender_raw in ['F', 'Ж', 'ЖЕН', 'ЖЕНСКИЙ', 'FEMALE']:
                    gender_value = 'F'
                else:
                    gender_value = 'M'

                department_name = EmployeeImportExcelApiView._cell_str(row, 'Цех')
                section_name = EmployeeImportExcelApiView._cell_str(row, 'Отдел')
                boss_full_name = EmployeeImportExcelApiView._cell_str(row, 'Руководитель цеха', '-')

                if not department_name or not section_name:
                    raise ValueError('Ustunlar "Цех" va "Отдел" bo\'sh bo\'lmasligi kerak')

                payload = {
                    'source_system': 'tb-project',
                    'first_name': first_name,
                    'last_name': last_name,
                    'surname': surname,
                    'tabel_number': tabel_number,
                    'gender': gender_value,
                    'height': EmployeeImportExcelApiView._cell_str(row, 'Рост'),
                    'clothe_size': EmployeeImportExcelApiView._cell_str(row, 'Размер одежды'),
                    'shoe_size': EmployeeImportExcelApiView._cell_str(row, 'Размер обуви'),
                    'position': EmployeeImportExcelApiView._cell_str(row, 'Должность'),
                    'date_of_employment': EmployeeImportExcelApiView._cell_date(row, 'Дата приема на работу'),
                    'date_of_change_position': EmployeeImportExcelApiView._cell_date(row, 'Дата последнего изменения должности'),
                    'department_name': department_name,
                    'section_name': section_name,
                    'boss_full_name': boss_full_name,
                    'is_deleted': 'false',
                    'is_active': 'true',
                }

                employee_exists = bool(extract_employee_results(list_employees_bootstrapped(tabel_number=tabel_number)))
                upsert_employee_payload(payload)
                if employee_exists:
                    updated_count += 1
                else:
                    created_count += 1

            except Exception as exc:
                row_errors.append(f'Qator {row_number}: {exc}')

        return Response({
            'created': created_count,
            'updated': updated_count,
            'skipped': skipped_count,
            'errors': row_errors,
            'message': f'Import yakunlandi. Yangi: {created_count}, Yangilandi: {updated_count}, O\'tkazib yuborildi: {skipped_count}',
        })


class EmployeeFaceVerifyApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def post(request, *args, **kwargs):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        if is_employee_service_enabled():
            try:
                employee_service_slug = resolve_employee_service_slug(kwargs.get('slug'))
                return Response(verify_employee_face_remote(employee_service_slug, request.data), status=status.HTTP_200_OK)
            except EmployeeServiceClientError as exc:
                if not should_fallback_from_employee_service_error(exc):
                    return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        slug = kwargs.get('slug')
        if not slug:
            return Response({"error": "Slug not found"}, status=status.HTTP_400_BAD_REQUEST)

        employee = resolve_employee_from_slug(slug)
        if not employee:
            return Response({"error": "Сотрудник не найден"}, status=status.HTTP_404_NOT_FOUND)

        reference_image, reference_error = load_employee_reference_image(employee)
        if reference_image is None:
            return Response(
                {"error": reference_error or "Сотрудник не имеет базового изображения для сравнения"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        captured_payloads = []
        captured_image_payload = request.data.get('captured_image')
        if captured_image_payload:
            captured_payloads.append(captured_image_payload)

        captured_images_payload = request.data.get('captured_images')
        if isinstance(captured_images_payload, list):
            captured_payloads.extend(captured_images_payload)

        captured_payloads = [payload for payload in captured_payloads if payload][:5]
        if not captured_payloads:
            return Response({"error": "captured_image не отправлено"}, status=status.HTTP_400_BAD_REQUEST)

        captured_images = []
        for payload in captured_payloads:
            image = decode_image_to_pil(payload)
            if image is not None:
                captured_images.append(image)

        if not captured_images:
            return Response({"error": "Не удалось прочитать формат изображения с камеры"}, status=status.HTTP_400_BAD_REQUEST)

        threshold = 75.0
        similarities = []
        for image in captured_images:
            try:
                similarities.append(calculate_face_similarity(reference_image, image))
            except ValueError:
                continue

        if not similarities:
            return Response({"error": "Лицо не обнаружено на видеозаписи с камеры."}, status=status.HTTP_400_BAD_REQUEST)

        similarity = max(similarities)

        verified = similarity >= threshold

        return Response({
            "verified": verified,
            "similarity": round(similarity, 2),
            "samples": len(similarities),
            "threshold": threshold,
            "message": "Сотрудник подтвержден" if verified else "Сотрудник не подтвержден",
        })


class EmployeeFaceDetectBoxesApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def post(request, *args, **kwargs):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        if is_employee_service_enabled():
            try:
                return Response(detect_face_boxes_remote(request.data), status=status.HTTP_200_OK)
            except EmployeeServiceClientError as exc:
                if not should_fallback_from_employee_service_error(exc):
                    return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        captured_image_payload = request.data.get('captured_image')
        if not captured_image_payload:
            return Response({"error": "captured_image не отправлено"}, status=status.HTTP_400_BAD_REQUEST)

        captured_image = decode_image_to_pil(captured_image_payload)
        if captured_image is None:
            return Response({"error": "Не удалось прочитать формат изображения с камеры"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            boxes = detect_face_boxes(captured_image)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            'boxes': boxes,
            'count': len(boxes),
        })


class FilterDataApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def get(request, *args, **kwargs):
        products = PPEProduct.objects.filter(is_active=True).order_by('name')
        return Response({
            'ppeproducts': [
                {
                    'id': product.id,
                    'name': product.name,
                }
                for product in products
            ]
        }, status=status.HTTP_200_OK)

    @staticmethod
    def post(request, *args, **kwargs):

        key = request.data.get('key')
        ppe_product_name = request.data.get('ppe_product_name', 'Spez odejda')
        raw_due_days = request.data.get('due_days', 30)
        try:
            due_days = int(raw_due_days)
        except (TypeError, ValueError):
            due_days = 30
        due_days = max(1, due_days)

        raw_product_id = request.data.get('ppe_product_id')
        try:
            ppe_product_id = int(raw_product_id) if raw_product_id not in [None, ''] else None
        except (TypeError, ValueError):
            ppe_product_id = None

        base_items_qs = (
            Item.objects
            .filter(is_deleted=False)
            .select_related('issued_by')
            .prefetch_related('ppeproduct')
            .distinct()
        )

        latest_item_subquery = (
            Item.objects
            .filter(employee_service_id=OuterRef('employee_service_id'), is_deleted=False)
            .order_by('-issued_at', '-id')
            .values('id')[:1]
        )

        items_qs = base_items_qs.annotate(
            _latest_item_id=Subquery(latest_item_subquery)
        ).filter(id=F('_latest_item_id'))

        if key == "Все сотрудники":
            employees = [build_employee_snapshot(employee) for employee in extract_employee_results(list_employees_bootstrapped())]
            # Matching below only needs employee_slug / employee_service_id; the employee
            # payloads are attached from `employees` inside build_employee_table_rows().
            latest_items = list(annotate_latest_item_history(items_qs).order_by('-issued_at', '-id'))
            latest_item_by_slug = {
                str(item.employee_slug).strip(): item
                for item in latest_items
                if str(item.employee_slug or '').strip()
            }
            latest_item_by_employee = {
                str(item.employee_service_id): item
                for item in latest_items
                if str(item.employee_service_id or '').strip()
            }
            for employee in employees:
                latest_item = latest_item_by_slug.get(get_employee_lookup_slug(employee))
                if latest_item is None:
                    latest_item = latest_item_by_employee.get(get_employee_service_reference(employee))
                employee['latest_item_id'] = latest_item.id if latest_item else None
            return Response(build_employee_table_rows(
                employees,
                latest_items_by_id={item.id: item for item in latest_items},
            ))

        elif key == "overdue":
            overdue_item_ids = get_overdue_product_latest_item_ids(product_id=None)
            items = base_items_qs.filter(id__in=overdue_item_ids).distinct()

        elif key in ("exam_due", "exam_overdue"):
            rows = build_exam_employee_rows(due_days=due_days, overdue=(key == "exam_overdue"))
            return Response(rows)

        elif key:
            due_item_ids = get_due_soon_product_latest_item_ids(
                days=due_days,
                product_name=ppe_product_name,
                product_id=ppe_product_id,
            )
            items = base_items_qs.filter(id__in=due_item_ids).distinct()







        else:
            return Response({"error": "Invalid key value"}, status=400)

        items = list(annotate_latest_item_history(items).order_by('-issued_at', '-id'))
        attach_employee_snapshots(items)
        serializer = ItemSerializer(items, many=True)

        return Response(serializer.data)




class AllItemsApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]
    pagination_class = ItemsPagination

    def get(self, request, *args, **kwargs):
        employee_id = request.GET.get('employee_id')
        include_issue_history = request.GET.get('include_issue_history', '').lower() == 'true'
        serializer_context = {'include_issue_history': True} if include_issue_history else {}

        department_id_raw = str(request.GET.get('department_id', '')).strip()
        try:
            department_id = int(department_id_raw) if department_id_raw else None
        except (TypeError, ValueError):
            department_id = None
        department = str(request.GET.get('department', '')).strip().lower()
        section = str(request.GET.get('section', '')).strip().lower()
        tabel_number = str(request.GET.get('tabel_number', '')).strip().lower()
        user = str(request.GET.get('user', '')).strip().lower()
        position = str(request.GET.get('position', '')).strip().lower()
        search = request.GET.get('search', '').strip().lower()
        history_date = request.GET.get('history_date')
        history_user = str(request.GET.get('history_user', '')).strip().lower()
        issued_at = request.GET.get('issued_at')

        latest_item_history = (
            Item.history.model.objects
            .filter(id=OuterRef('pk'))
            .order_by('-history_date', '-history_id')
        )

        if employee_id:
            queryset = (
                Item.objects
                .filter(is_deleted=False, employee_service_id=employee_id)
                .annotate(
                    latest_history_date=Subquery(latest_item_history.values('history_date')[:1]),
                    latest_history_user=Subquery(latest_item_history.values('history_user__username')[:1]),
                )
                .select_related('issued_by')
                .prefetch_related('ppeproduct')
                .order_by('-issued_at', '-id')
            )
            items = list(queryset)
            attach_employee_snapshots(items)
            rows = ItemSerializer(items, many=True, context=serializer_context).data

            if department_id is not None:
                rows = [
                    row for row in rows
                    if str((((row.get('employee') or {}).get('department') or {}).get('id') or '')).strip() == str(department_id)
                ]
            if department:
                rows = [row for row in rows if department in str(((row.get('employee') or {}).get('department') or {}).get('name') or '').lower()]
            if section:
                rows = [row for row in rows if section in str(((row.get('employee') or {}).get('section') or {}).get('name') or '').lower()]
            if tabel_number:
                rows = [row for row in rows if tabel_number in str((row.get('employee') or {}).get('tabel_number') or '').lower()]
            if user:
                rows = [
                    row for row in rows
                    if user in ' '.join([
                        str((row.get('employee') or {}).get('last_name') or ''),
                        str((row.get('employee') or {}).get('first_name') or ''),
                        str((row.get('employee') or {}).get('surname') or ''),
                    ]).lower()
                ]
            if position:
                rows = [row for row in rows if position in str((row.get('employee') or {}).get('position') or '').lower()]
            if search:
                filtered_rows = []
                for row in rows:
                    employee = row.get('employee') or {}
                    haystack = ' '.join([
                        str(((employee.get('department') or {}).get('name')) or ''),
                        str(((employee.get('section') or {}).get('name')) or ''),
                        str(employee.get('first_name') or ''),
                        str(employee.get('last_name') or ''),
                        str(employee.get('surname') or ''),
                        str(employee.get('tabel_number') or ''),
                        str(employee.get('position') or ''),
                    ]).lower()
                    if search in haystack:
                        filtered_rows.append(row)
                rows = filtered_rows
            if history_date:
                rows = [row for row in rows if str(row.get('history_date') or '').startswith(history_date)]
            if history_user:
                rows = [row for row in rows if history_user in str(row.get('history_user') or '').lower()]

            no_pagination = request.GET.get('no_pagination', '').lower() == 'true'
            if no_pagination:
                return Response(rows)

            paginator = self.pagination_class()
            result_page = paginator.paginate_queryset(rows, request)
            return paginator.get_paginated_response(result_page)

        no_pagination = request.GET.get('no_pagination', '').lower() == 'true'
        page = request.GET.get('page')
        page_size = request.GET.get('page_size')
        user_name_only_search = bool(user) and not any([search, department, section, position, history_date, history_user, issued_at])
        remote_only_filters = not any([department, section, user, position, history_date, history_user, issued_at])

        if (remote_only_filters or user_name_only_search) and not no_pagination:
            employees_payload = list_employees_bootstrapped(
            search=user if user_name_only_search else (search or None),
                tabel_number=tabel_number or None,
                department_id=department_id,
                no_pagination=False,
                page=page,
                page_size=page_size,
            )
            employee_rows = [build_employee_snapshot(employee) for employee in extract_employee_results(employees_payload)]
            total_count = int((employees_payload or {}).get('count', len(employee_rows))) if isinstance(employees_payload, dict) else len(employee_rows)

            employee_service_ids = [
                str(employee.get('external_id') or employee.get('id'))
                for employee in employee_rows
                if str(employee.get('external_id') or employee.get('id')).strip()
            ]
            latest_items = []
            latest_item_by_employee = {}
            if employee_service_ids:
                latest_item_base = (
                    Item.objects
                    .filter(employee_service_id=OuterRef('employee_service_id'), is_deleted=False)
                    .order_by('-issued_at', '-id')
                )
                latest_items_queryset = (
                    Item.objects
                    .filter(is_deleted=False, employee_service_id__in=employee_service_ids)
                    .annotate(_latest_item_id=Subquery(latest_item_base.values('id')[:1]))
                    .filter(id=F('_latest_item_id'))
                    .annotate(
                        latest_history_date=Subquery(latest_item_history.values('history_date')[:1]),
                        latest_history_user=Subquery(latest_item_history.values('history_user__username')[:1]),
                    )
                    .select_related('issued_by')
                    .prefetch_related('ppeproduct')
                )
                # Employee payloads for these items are already in employee_rows;
                # build_employee_table_rows() attaches them without extra HTTP calls.
                latest_items = list(latest_items_queryset)
                latest_item_by_employee = {str(item.employee_service_id): item for item in latest_items}

            enriched_employees = []
            for employee in employee_rows:
                employee_copy = dict(employee)
                latest_item = latest_item_by_employee.get(str(employee_copy.get('external_id') or employee_copy.get('id')))
                employee_copy['latest_item_id'] = latest_item.id if latest_item else None
                employee_copy['latest_item_issued_at'] = latest_item.issued_at if latest_item else None
                employee_copy['history_date'] = employee_copy.get('history_date') or (getattr(latest_item, 'latest_history_date', None) if latest_item else None)
                employee_copy['history_user'] = employee_copy.get('history_user') or (getattr(latest_item, 'latest_history_user', None) if latest_item else None)
                enriched_employees.append(employee_copy)

            rows = build_employee_table_rows(
                enriched_employees,
                include_issue_history=include_issue_history,
                latest_items_by_id={item.id: item for item in latest_items},
            )
            return Response({
                'count': total_count,
                'next': employees_payload.get('next') if isinstance(employees_payload, dict) else None,
                'previous': employees_payload.get('previous') if isinstance(employees_payload, dict) else None,
                'results': rows,
            })

        employees_payload = list_employees_bootstrapped(
            search=search or None,
            tabel_number=tabel_number or None,
            department_id=department_id,
        )
        employee_rows = [build_employee_snapshot(employee) for employee in extract_employee_results(employees_payload)]

        if department_id is not None:
            employee_rows = [
                employee for employee in employee_rows
                if str(((employee.get('department') or {}).get('id') or '')).strip() == str(department_id)
            ]

        if department:
            employee_rows = [
                employee for employee in employee_rows
                if department in str((employee.get('department') or {}).get('name') or '').lower()
            ]

        if section:
            employee_rows = [
                employee for employee in employee_rows
                if section in str((employee.get('section') or {}).get('name') or '').lower()
            ]

        if user:
            employee_rows = [
                employee for employee in employee_rows
                if user in ' '.join([
                    str(employee.get('last_name') or ''),
                    str(employee.get('first_name') or ''),
                    str(employee.get('surname') or ''),
                ]).lower()
            ]

        if position:
            employee_rows = [
                employee for employee in employee_rows
                if position in str(employee.get('position') or '').lower()
            ]

        latest_item_base = (
            Item.objects
            .filter(employee_service_id=OuterRef('employee_service_id'), is_deleted=False)
            .order_by('-issued_at', '-id')
        )
        latest_items_queryset = (
            Item.objects
            .filter(is_deleted=False, employee_service_id__isnull=False)
            .annotate(_latest_item_id=Subquery(latest_item_base.values('id')[:1]))
            .filter(id=F('_latest_item_id'))
            .annotate(
                latest_history_date=Subquery(latest_item_history.values('history_date')[:1]),
                latest_history_user=Subquery(latest_item_history.values('history_user__username')[:1]),
            )
            .select_related('issued_by')
            .prefetch_related('ppeproduct')
        )
        latest_items = list(latest_items_queryset)
        latest_item_by_employee = {str(item.employee_service_id): item for item in latest_items}
        latest_items_by_id = {item.id: item for item in latest_items}

        enriched_employees = []
        for employee in employee_rows:
            employee_copy = dict(employee)
            latest_item = latest_item_by_employee.get(str(employee_copy.get('external_id') or employee_copy.get('id')))
            employee_copy['latest_item_id'] = latest_item.id if latest_item else None
            employee_copy['latest_item_issued_at'] = latest_item.issued_at if latest_item else None
            employee_copy['history_date'] = employee_copy.get('history_date') or (getattr(latest_item, 'latest_history_date', None) if latest_item else None)
            employee_copy['history_user'] = employee_copy.get('history_user') or (getattr(latest_item, 'latest_history_user', None) if latest_item else None)
            enriched_employees.append(employee_copy)

        if issued_at:
            enriched_employees = [
                employee for employee in enriched_employees
                if employee.get('latest_item_issued_at') and str(employee.get('latest_item_issued_at')).startswith(issued_at)
            ]

        if history_date:
            enriched_employees = [
                employee for employee in enriched_employees
                if str(employee.get('history_date') or '').startswith(history_date)
            ]

        if history_user:
            enriched_employees = [
                employee for employee in enriched_employees
                if history_user in str(employee.get('history_user') or '').lower()
            ]

        if no_pagination:
            return Response(build_employee_table_rows(
                enriched_employees,
                include_issue_history=include_issue_history,
                latest_items_by_id=latest_items_by_id,
            ))

        paginator = self.pagination_class()
        result_page = paginator.paginate_queryset(enriched_employees, request)
        rows = build_employee_table_rows(result_page, latest_items_by_id=latest_items_by_id)

        return paginator.get_paginated_response(rows)


class DailyIssuedItemsApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        permission_error = ensure_can_view_daily_ppe_issued(request)
        if permission_error:
            return permission_error

        issued_at_raw = str(request.GET.get('issued_at') or request.GET.get('date') or '').strip()
        from_date_raw = str(request.GET.get('from_date') or '').strip()
        to_date_raw = str(request.GET.get('to_date') or '').strip()
        tabel_number = str(request.GET.get('tabel_number') or '').strip()
        product_name = str(request.GET.get('product_name') or '').strip()
        no_pagination = str(request.GET.get('no_pagination') or '').strip().lower() == 'true'

        try:
            page = max(1, int(request.GET.get('page', 1)))
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = min(200, max(10, int(request.GET.get('page_size', 25))))
        except (TypeError, ValueError):
            page_size = 25

        qs = Item.objects.filter(is_deleted=False)

        if issued_at_raw:
            target_date = parse_date(issued_at_raw)
            if target_date is None:
                return Response({'error': 'Дата указана некорректно.'}, status=status.HTTP_400_BAD_REQUEST)
            qs = qs.filter(issued_at__date=target_date)
        elif from_date_raw or to_date_raw:
            if from_date_raw:
                from_date = parse_date(from_date_raw)
                if from_date is None:
                    return Response({'error': 'from_date указана некорректно.'}, status=status.HTTP_400_BAD_REQUEST)
                qs = qs.filter(issued_at__date__gte=from_date)
            if to_date_raw:
                to_date = parse_date(to_date_raw)
                if to_date is None:
                    return Response({'error': 'to_date указана некорректно.'}, status=status.HTTP_400_BAD_REQUEST)
                qs = qs.filter(issued_at__date__lte=to_date)

        if tabel_number:
            qs = qs.filter(employee_snapshot__tabel_number__icontains=tabel_number)

        if product_name:
            qs = qs.filter(ppeproduct__name__icontains=product_name)

        total_count = qs.count()

        confirmed_pending_prefetch = Prefetch(
            'pending_source',
            queryset=PendingItemIssue.objects.filter(
                status=PendingItemIssue.STATUS_CONFIRMED
            ).order_by('-confirmed_at'),
            to_attr='_confirmed_pending',
        )

        base_qs = (
            qs
            .prefetch_related('ppeproduct', confirmed_pending_prefetch)
            .only('id', 'issued_at', 'employee_snapshot', 'ppe_sizes', 'ppe_quantities')
            .order_by('-issued_at', '-id')
            .distinct()
        )

        if no_pagination:
            items = list(base_qs)
        else:
            offset = (page - 1) * page_size
            items = list(base_qs[offset:offset + page_size])

        rows = []
        for item in items:
            emp = build_employee_snapshot(item.employee_snapshot)

            size_map = item.ppe_sizes or {}
            ppeproduct_info = [
                {
                    'id': p.id,
                    'name': p.name,
                    'size': size_map.get(str(p.id), ''),
                    'quantity': item.quantity_for(p.id, p.max_issue_quantity),
                    'type_product_display': p.get_type_product_display() if p.type_product else None,
                    'label': format_ppe_product_label(
                        p, size_map.get(str(p.id), ''), item.quantity_for(p.id, p.max_issue_quantity)
                    ),
                }
                for p in item.ppeproduct.all()
            ]

            pending_obj = item._confirmed_pending[0] if item._confirmed_pending else None
            signature_url = None
            qr_code_image_url = None
            qr_scan_url = None
            if pending_obj is not None:
                if pending_obj.signature_image:
                    try:
                        signature_url = pending_obj.signature_image.url
                    except Exception:
                        signature_url = None
                if pending_obj.qr_code_image:
                    try:
                        qr_code_image_url = pending_obj.qr_code_image.url
                    except Exception:
                        qr_code_image_url = None
                qr_frontend_path = pending_obj.get_qr_frontend_path()
                if qr_frontend_path:
                    try:
                        qr_scan_url = request.build_absolute_uri(qr_frontend_path)
                    except Exception:
                        qr_scan_url = qr_frontend_path

            rows.append({
                'id': item.id,
                'issued_at': item.issued_at.isoformat() if item.issued_at else None,
                'employee': emp,
                'ppeproduct_info': ppeproduct_info,
                'signature_image': signature_url,
                'qr_code_image': qr_code_image_url,
                'qr_scan_url': qr_scan_url,
            })

        return Response({'count': total_count, 'results': rows})


class ItemHistoryUsersApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        # DISTINCT over the whole item history table on every page load is expensive;
        # the list of editors changes rarely, so a short cache is enough.
        users = cache.get('item_history_users')
        if users is None:
            users = list(
                Item.history.model.objects
                .exclude(history_user__isnull=True)
                .exclude(history_user__username__exact='')
                .values_list('history_user__username', flat=True)
                .distinct()
                .order_by(Lower('history_user__username'))
            )
            cache.set('item_history_users', users, timeout=300)
        return Response({"users": users})


class ItemDetailApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def get(request, *args, **kwargs):
        slug = kwargs.get('slug')
        if not slug:
            return Response({"error": "Slug not found"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            item = Item.objects.select_related('issued_by').prefetch_related(
                'ppeproduct'
            ).get(slug=slug, is_deleted=False)
            attach_employee_snapshots([item])
            serializer = ItemSerializer(item, context={'include_ppe_split': True, 'include_issue_history': True, 'request': request})
            payload = serializer.data
        except Item.DoesNotExist:
            employee = fetch_employee_by_slug_or_404(slug)
            if not employee:
                return Response({"error": "Slug bo'yicha ma'lumot topilmadi"}, status=status.HTTP_404_NOT_FOUND)

            latest_item = (
                get_employee_items_queryset(employee)
                .select_related('issued_by')
                .prefetch_related('ppeproduct')
                .order_by('-issued_at', '-id')
                .first()
            )
            if latest_item:
                attach_employee_snapshots([latest_item])
                serializer = ItemSerializer(latest_item, context={'include_ppe_split': True, 'include_issue_history': True, 'request': request})
                payload = serializer.data
            else:
                payload = build_employee_only_item_payload(employee)
        try:
            departments = sorted(
                [normalize_department_payload(item) for item in extract_service_results(list_departments())],
                key=department_sort_key,
            )
            sections = sorted(
                [normalize_section_payload(item) for item in extract_service_results(list_sections())],
                key=lambda item: (item.get('name') or '').lower(),
            )
        except EmployeeServiceClientError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        responsible_persons = ResponsiblePerson.objects.all().order_by('id')
        employee_payload = payload.get('employee') or {}
        ppe_products = filter_ppe_products_for_employee_gender(
            PPEProduct.objects.filter(is_active=True).order_by('name'),
            employee_payload,
        )
        ppe_products_payload = []
        for product in ppe_products:
            if not is_product_allowed_for_employee(product, employee_payload):
                continue
            ppe_products_payload.append({
                "id": product.id,
                "name": product.name,
                "type_product": product.type_product,
                "renewal_months": get_effective_product_renewal_months(product, employee_payload),
            })

        return Response({
            **payload,
            "departments": departments,
            "sections": [
                {
                    "id": section.get('id'),
                    "name": section.get('name', ''),
                    "department_id": section.get('department'),
                }
                for section in sections
            ],
            "responsible_persons": [
                {
                    "id": person.id,
                    "full_name": person.full_name,
                    "position": person.position,
                }
                for person in responsible_persons
            ],
            "ppe_products": ppe_products_payload,
        })


class ItemPPENormsListApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request, slug, *args, **kwargs):
        employee_payload = fetch_employee_by_slug_or_404(slug)
        if not employee_payload:
            return Response({"error": "Slug bo'yicha ma'lumot topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        products = filter_ppe_products_for_employee_gender(
            PPEProduct.objects.filter(is_active=True).order_by(Lower('name')),
            employee_payload,
        )
        rows = [build_ppe_norm_row(product, employee_payload) for product in products]

        return Response({
            'employee': {
                'position': employee_payload.get('position') or '',
                'department': employee_payload.get('department'),
                'section': employee_payload.get('section'),
            },
            'can_edit': ensure_can_manage_ppe_norms(request) is None,
            'results': rows,
        })


class ItemPPENormDetailApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def put(self, request, slug, product_id, *args, **kwargs):
        permission_error = ensure_can_manage_ppe_norms(request)
        if permission_error:
            return permission_error

        employee_payload = fetch_employee_by_slug_or_404(slug)
        if not employee_payload:
            return Response({"error": "Slug bo'yicha ma'lumot topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        product = get_object_or_404(PPEProduct, pk=product_id, is_active=True)

        try:
            is_allowed = coerce_request_boolean(request.data.get('is_allowed'), default=True)
        except ValueError:
            return Response({'error': 'Флаг разрешения указан некорректно.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            renewal_months = int(request.data.get('renewal_months', 0) or 0)
        except (TypeError, ValueError):
            return Response({'error': 'Срок выдачи должен быть числом.'}, status=status.HTTP_400_BAD_REQUEST)
        if renewal_months < 0:
            return Response({'error': 'Срок выдачи не может быть отрицательным.'}, status=status.HTTP_400_BAD_REQUEST)

        position_name = ' '.join(str(employee_payload.get('position') or '').strip().split())
        if not position_name:
            return Response({'error': 'У сотрудника не указана должность.'}, status=status.HTTP_400_BAD_REQUEST)

        department = employee_payload.get('department') or {}

        # Update whichever rule currently governs this product for the employee's
        # position (global / department-level / department+section-level), so this
        # tab always edits the exact same row shown on Настройки → Нормы выдачи по
        # должностям instead of shadowing it with a more specific duplicate.
        existing_rule = get_effective_position_ppe_rule(product, employee_payload)
        if existing_rule is not None:
            existing_rule.is_allowed = is_allowed
            existing_rule.renewal_months = renewal_months
            existing_rule.save(update_fields=['is_allowed', 'renewal_months', 'updatedAt'])
        else:
            PositionPPERenewalRule.objects.create(
                department_service_id=get_employee_department_service_id(employee_payload),
                section_service_id=None,
                department_name=department.get('name') or '',
                section_name='',
                position_name=position_name,
                ppeproduct=product,
                is_allowed=is_allowed,
                renewal_months=renewal_months,
            )

        return Response(build_ppe_norm_row(product, employee_payload))


PPE_CARD_ADD_ROLES = [UserRole.ADMIN, UserRole.IT_CENTER, UserRole.WAREHOUSE_STAFF]
PPE_CARD_MAX_BYTES = 15 * 1024 * 1024


def _serialize_ppe_card(card, request):
    if card is None:
        return None
    try:
        file_url = card.pdf_file.url
    except Exception:
        file_url = None
    if file_url and request is not None:
        file_url = request.build_absolute_uri(file_url)
    return {
        'id': card.id,
        'file_url': file_url,
        'original_filename': card.original_filename or 'card.pdf',
        'uploaded_at': card.uploaded_at,
        'updated_at': card.updated_at,
        'uploaded_by': (
            f"{card.uploaded_by.last_name} {card.uploaded_by.first_name}".strip() or card.uploaded_by.username
            if card.uploaded_by else None
        ),
    }


class EmployeePpeCardApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _resolve_employee(slug):
        employee_payload = resolve_employee_from_slug(slug)
        if not employee_payload:
            return None, None
        employee_slug = str(employee_payload.get('slug') or '').strip()
        if not employee_slug:
            return None, None
        return employee_payload, employee_slug

    def get(self, request, slug, *args, **kwargs):
        employee_payload, employee_slug = self._resolve_employee(slug)
        if not employee_slug:
            return Response({'error': "Slug bo'yicha ma'lumot topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        card = EmployeePpeCard.objects.filter(employee_slug=employee_slug).first()
        role = get_effective_user_role(request.user)
        return Response({
            'card': _serialize_ppe_card(card, request),
            'can_add': role in PPE_CARD_ADD_ROLES,
            'can_edit': role == UserRole.ADMIN,
            'can_delete': role == UserRole.ADMIN,
        })

    def post(self, request, slug, *args, **kwargs):
        employee_payload, employee_slug = self._resolve_employee(slug)
        if not employee_slug:
            return Response({'error': "Slug bo'yicha ma'lumot topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        card = EmployeePpeCard.objects.filter(employee_slug=employee_slug).first()
        role = get_effective_user_role(request.user)
        if card is None:
            if role not in PPE_CARD_ADD_ROLES:
                return Response({'error': 'У вас нет прав на добавление личной карточки.'}, status=status.HTTP_403_FORBIDDEN)
        else:
            if role != UserRole.ADMIN:
                return Response({'error': 'Изменять личную карточку может только администратор.'}, status=status.HTTP_403_FORBIDDEN)

        upload = request.FILES.get('file') or request.FILES.get('pdf_file')
        if not upload:
            return Response({'error': 'Прикрепите PDF-файл.'}, status=status.HTTP_400_BAD_REQUEST)

        if upload.size and upload.size > PPE_CARD_MAX_BYTES:
            return Response({'error': 'Файл слишком большой (макс. 15 МБ).'}, status=status.HTTP_400_BAD_REQUEST)

        name_is_pdf = str(getattr(upload, 'name', '')).lower().endswith('.pdf')
        type_is_pdf = str(getattr(upload, 'content_type', '')).lower() in {'application/pdf', 'application/x-pdf', 'application/octet-stream'}
        header = upload.read(5)
        upload.seek(0)
        if not (header[:4] == b'%PDF' and (name_is_pdf or type_is_pdf)):
            return Response({'error': 'Разрешён только файл в формате PDF.'}, status=status.HTTP_400_BAD_REQUEST)

        full_name = ' '.join(
            part for part in [
                str((employee_payload or {}).get('last_name') or '').strip(),
                str((employee_payload or {}).get('first_name') or '').strip(),
                str((employee_payload or {}).get('surname') or '').strip(),
            ] if part
        ).strip() or str((employee_payload or {}).get('full_name') or '').strip()
        external_id = str((employee_payload or {}).get('external_id') or (employee_payload or {}).get('id') or '').strip()

        if card is None:
            card = EmployeePpeCard(employee_slug=employee_slug)
        else:
            card.pdf_file.delete(save=False)

        card.employee_service_id = int(external_id) if external_id.isdigit() else card.employee_service_id
        card.employee_full_name = full_name
        card.employee_tabel_number = str((employee_payload or {}).get('tabel_number') or '').strip()
        card.original_filename = str(getattr(upload, 'name', 'card.pdf'))[:255]
        card.uploaded_by = request.user
        card.pdf_file = upload
        card.save()

        return Response(_serialize_ppe_card(card, request), status=status.HTTP_201_CREATED)

    def delete(self, request, slug, *args, **kwargs):
        if get_effective_user_role(request.user) != UserRole.ADMIN:
            return Response({'error': 'Удалять личную карточку может только администратор.'}, status=status.HTTP_403_FORBIDDEN)

        _, employee_slug = self._resolve_employee(slug)
        if not employee_slug:
            return Response({'error': "Slug bo'yicha ma'lumot topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        card = EmployeePpeCard.objects.filter(employee_slug=employee_slug).first()
        if card is None:
            return Response({'error': 'Личная карточка не найдена.'}, status=status.HTTP_404_NOT_FOUND)

        card.pdf_file.delete(save=False)
        card.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


EXAM_RECORD_EDIT_ROLES = [UserRole.ADMIN, UserRole.TB_MANAGER, UserRole.WAREHOUSE_MANAGER]


class EmployeeExamRecordListCreateApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request, slug, *args, **kwargs):
        records = EmployeeExamRecord.objects.filter(employee_slug=slug)
        serializer = EmployeeExamRecordSerializer(records, many=True)

        employee_payload = fetch_employee_by_slug_or_404(slug)
        exam_rule = get_effective_position_exam_rule(employee_payload) if employee_payload else None

        return Response({
            'results': serializer.data,
            'exam_interval_months': int(exam_rule.interval_months) if exam_rule else None,
            'tabel_number': employee_payload.get('tabel_number') if employee_payload else None,
        })

    def post(self, request, slug, *args, **kwargs):
        role = get_effective_user_role(request.user)
        if role not in EXAM_RECORD_EDIT_ROLES:
            return Response({"error": "Not allowed to add exam records"}, status=status.HTTP_403_FORBIDDEN)

        serializer = EmployeeExamRecordSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        serializer.save(employee_slug=slug, created_by=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class EmployeeExamRecordDetailApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    def _get_object(self, slug, pk):
        return EmployeeExamRecord.objects.filter(employee_slug=slug, pk=pk).first()

    def put(self, request, slug, pk, *args, **kwargs):
        role = get_effective_user_role(request.user)
        if role not in EXAM_RECORD_EDIT_ROLES:
            return Response({"error": "Not allowed to edit exam records"}, status=status.HTTP_403_FORBIDDEN)

        record = self._get_object(slug, pk)
        if not record:
            return Response({"error": "Запись не найдена"}, status=status.HTTP_404_NOT_FOUND)

        serializer = EmployeeExamRecordSerializer(record, data=request.data, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        serializer.save()
        return Response(serializer.data)

    def delete(self, request, slug, pk, *args, **kwargs):
        role = get_effective_user_role(request.user)
        if role not in EXAM_RECORD_EDIT_ROLES:
            return Response({"error": "Not allowed to delete exam records"}, status=status.HTTP_403_FORBIDDEN)

        record = self._get_object(slug, pk)
        if not record:
            return Response({"error": "Запись не найдена"}, status=status.HTTP_404_NOT_FOUND)

        record.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ItemHistoryCreateApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _parse_issued_at_or_error(issued_at_raw):
        raw_value = str(issued_at_raw or '').strip()
        if not raw_value:
            return None, Response({"error": "Дата выдачи обязательна."}, status=status.HTTP_400_BAD_REQUEST)

        issued_at = parse_datetime(raw_value)
        if issued_at is None:
            issued_date = parse_date(raw_value)
            if issued_date is None:
                try:
                    issued_date = datetime.datetime.strptime(raw_value, '%d/%m/%Y').date()
                except ValueError:
                    issued_date = None
            if issued_date is None:
                return None, Response({"error": "Дата указана некорректно. Используйте формат dd/mm/yyyy."}, status=status.HTTP_400_BAD_REQUEST)
            issued_at = datetime.datetime.combine(issued_date, datetime.time.min)

        if timezone.is_naive(issued_at):
            issued_at = timezone.make_aware(issued_at, timezone.get_current_timezone())

        return issued_at, None

    @staticmethod
    def post(request, *args, **kwargs):
        permission_error = ensure_can_add_issue_history(request)
        if permission_error:
            return permission_error

        slug = kwargs.get('slug')
        if not slug:
            return Response({"error": "Slug not found"}, status=status.HTTP_400_BAD_REQUEST)

        source_item = Item.objects.filter(slug=slug, is_deleted=False).first()
        source_employee = None
        if source_item:
            attach_employee_snapshots([source_item])
            source_employee = build_employee_snapshot(
                getattr(source_item, '_employee_snapshot_override', None) or source_item.employee_snapshot
            )

        if source_employee is None:
            source_employee = fetch_employee_by_slug_or_404(slug)

        if source_employee is None:
            return Response({"error": "Slug bo'yicha ma'lumot topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        raw_product_entries = request.data.get('product_entries')
        product_entries = []
        seen_product_ids = set()

        if raw_product_entries is not None:
            if not isinstance(raw_product_entries, list):
                return Response({"error": "product_entries list bo'lishi kerak"}, status=status.HTTP_400_BAD_REQUEST)

            for raw_entry in raw_product_entries:
                if not isinstance(raw_entry, dict):
                    continue

                try:
                    product_id = int(raw_entry.get('product_id'))
                except (TypeError, ValueError):
                    continue

                if product_id in seen_product_ids:
                    continue

                issued_at, parse_error = ItemHistoryCreateApiView._parse_issued_at_or_error(raw_entry.get('issued_at'))
                if parse_error:
                    return parse_error

                seen_product_ids.add(product_id)
                product_entries.append({
                    'product_id': product_id,
                    'issued_at': issued_at,
                })
        else:
            raw_product_ids = request.data.get('ppeproduct', [])
            if not isinstance(raw_product_ids, list):
                return Response({"error": "ppeproduct list bo'lishi kerak"}, status=status.HTTP_400_BAD_REQUEST)

            issued_at, parse_error = ItemHistoryCreateApiView._parse_issued_at_or_error(request.data.get('issued_at'))
            if parse_error:
                return parse_error

            for raw_id in raw_product_ids:
                try:
                    product_id = int(raw_id)
                except (TypeError, ValueError):
                    continue
                if product_id in seen_product_ids:
                    continue
                seen_product_ids.add(product_id)
                product_entries.append({
                    'product_id': product_id,
                    'issued_at': issued_at,
                })

        if not product_entries:
            return Response({"error": "Kamida bitta Средство защиты tanlang"}, status=status.HTTP_400_BAD_REQUEST)

        product_ids = [entry['product_id'] for entry in product_entries]

        products = list(PPEProduct.objects.filter(id__in=product_ids, is_active=True))
        if len(products) != len(product_ids):
            return Response({"error": "Часть выбранных СИЗ не найдена."}, status=status.HTTP_400_BAD_REQUEST)
        products_by_id = {product.id: product for product in products}

        employee_gender = get_employee_gender_code(source_employee)
        incompatible_products = []
        disallowed_products = []

        for product in products:
            if not is_product_allowed_for_employee(product, source_employee):
                disallowed_products.append(product.name)
                continue

            if employee_gender:
                target_gender = str(product.target_gender or PPEProduct.TARGET_GENDER_ALL).strip().upper()
                if target_gender not in {PPEProduct.TARGET_GENDER_ALL, employee_gender}:
                    incompatible_products.append(product.name)

        if disallowed_products:
            return Response(
                {
                    "error": "Выбраны СИЗ, не разрешённые для должности сотрудника: " + ", ".join(disallowed_products),
                    "products": disallowed_products,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if incompatible_products:
            return Response(
                {
                    "error": "Выбраны СИЗ, не подходящие по полу сотрудника: " + ", ".join(incompatible_products),
                    "products": incompatible_products,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_sizes = request.data.get('ppe_sizes', {})
        if raw_sizes is None:
            raw_sizes = {}
        if not isinstance(raw_sizes, dict):
            return Response({"error": "ppe_sizes object bo'lishi kerak"}, status=status.HTTP_400_BAD_REQUEST)

        selected_product_ids = {str(product.id) for product in products}
        normalized_sizes = {}
        for key, value in raw_sizes.items():
            product_id = str(key)
            if product_id not in selected_product_ids:
                continue
            size_value = str(value).strip()
            if size_value:
                normalized_sizes[product_id] = size_value[:64]

        raw_quantities = request.data.get('ppe_quantities', {})
        if raw_quantities is None:
            raw_quantities = {}
        if not isinstance(raw_quantities, dict):
            return Response({"error": "ppe_quantities object bo'lishi kerak"}, status=status.HTTP_400_BAD_REQUEST)

        normalized_quantities = {}
        quantity_errors = []
        for product in products:
            max_q = int(product.max_issue_quantity or 1)
            requested_q = get_ppe_issue_quantity(raw_quantities, product.id)
            if requested_q > max_q:
                quantity_errors.append(f"{product.name} — макс. {max_q}")
            if min(requested_q, max_q) > 1:
                normalized_quantities[str(product.id)] = min(requested_q, max_q)
        if quantity_errors:
            return Response(
                {"error": "Превышено максимальное количество за одну выдачу: " + "; ".join(quantity_errors)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        grouped_entries = {}
        for entry in product_entries:
            product = products_by_id.get(entry['product_id'])
            if not product:
                continue
            group_key = entry['issued_at'].isoformat()
            if group_key not in grouped_entries:
                grouped_entries[group_key] = {
                    'issued_at': entry['issued_at'],
                    'products': [],
                }
            grouped_entries[group_key]['products'].append(product)

        created_items = []
        for group in sorted(grouped_entries.values(), key=lambda item: item['issued_at']):
            group_products = group['products']
            group_issued_at = group['issued_at']
            group_size_keys = {str(product.id) for product in group_products}
            group_sizes = {
                key: value
                for key, value in normalized_sizes.items()
                if key in group_size_keys
            }
            group_quantities = {
                key: value
                for key, value in normalized_quantities.items()
                if key in group_size_keys
            }

            item = Item(
                issued_at=group_issued_at,
                issued_by=request.user,
                addedUser=request.user,
                updatedUser=request.user,
                affects_stock=True,
                ppe_sizes=group_sizes,
                ppe_quantities=group_quantities,
            )
            item.set_employee_snapshot(source_employee)
            item._history_user = request.user
            item.save()
            item.ppeproduct.set(group_products)

            max_renewal_months = max(
                [
                    get_effective_product_renewal_months(product, source_employee)
                    * get_ppe_issue_quantity(group_quantities, product.id, max_quantity=product.max_issue_quantity)
                    for product in group_products
                ]
                or [0]
            )
            if max_renewal_months > 0:
                item.next_due_date = add_calendar_months(group_issued_at, max_renewal_months - 1)
                item.save(update_fields=['next_due_date'])

            pending_issue = PendingItemIssue(
                ppeproduct_ids=[product.id for product in group_products],
                ppe_sizes=group_sizes,
                ppe_quantities=group_quantities,
                status=PendingItemIssue.STATUS_CONFIRMED,
                created_by=request.user,
                employee_signed_at=group_issued_at,
                warehouse_signed_at=group_issued_at,
                confirmed_at=group_issued_at,
                confirmed_item=item,
            )
            pending_issue.set_employee_snapshot(source_employee)
            try:
                pending_issue.generate_qr_code(request.build_absolute_uri(pending_issue.get_qr_frontend_path()))
            except Exception:
                pass
            pending_issue.save()

            update_change_reason(item, f"История выдачи добавлена пользователем {request.user.username}")
            created_items.append(item)

        attach_employee_snapshots(created_items)
        latest_item = created_items[-1]

        return Response(
            {
                'success': True,
                'message': 'История выдачи добавлена',
                'created_count': len(created_items),
                'item_slug': latest_item.slug,
                'item_slugs': [item.slug for item in created_items],
                'item': ItemSerializer(latest_item, context={'request': request}).data,
            },
            status=status.HTTP_201_CREATED,
        )



class ItemDeleteApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def delete(request, *args, **kwargs):
        permission_error = ensure_can_delete_employees(request)
        if permission_error:
            return permission_error

        slug = kwargs.get('slug')

        if not slug:
            return Response({"error": "Slug not found"}, status=status.HTTP_400_BAD_REQUEST)
        item = Item.objects.filter(slug=slug, is_deleted=False).first()
        employee_payload = None
        employee_service_id = None

        if item:
            employee_service_id = item.employee_service_id
        else:
            employee_payload = fetch_employee_by_slug_or_404(slug)
            external_id = (employee_payload or {}).get('external_id') or (employee_payload or {}).get('id')
            if not str(external_id or '').strip():
                return Response({"error": "Slug bo'yicha ma'lumot topilmadi"}, status=status.HTTP_404_NOT_FOUND)
            employee_service_id = int(external_id)

        with transaction.atomic():
            Item.objects.filter(employee_service_id=employee_service_id, is_deleted=False).update(is_deleted=True, isActive=False)

        return Response({"message": "Moved to archive successfully"})


class ItemVerifyImageApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def delete(request, *args, **kwargs):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        slug = kwargs.get('slug')
        if not slug:
            return Response({"error": "Slug not found"}, status=status.HTTP_400_BAD_REQUEST)

        item = (
            Item.objects
            .filter(slug=slug, is_deleted=False)
            .first()
        )
        if not item:
            return Response({"error": "Item topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        if item.image:
            item.image.delete(save=False)
            item.image = None
            item.updatedUser = request.user
            item._history_user = request.user
            item.save()
            update_change_reason(item, f"Verify image o'chirildi: {request.user.username}")

        return Response({"message": "Rasm o'chirildi"}, status=status.HTTP_200_OK)


def _compute_ppe_stock_rows(from_date=None, to_date=None):
    today = timezone.localdate()
    effective_to = to_date or today

    from_dt = timezone.make_aware(dt.datetime.combine(from_date, dt.time.min)) if from_date else None
    to_dt = timezone.make_aware(dt.datetime.combine(effective_to, dt.time.max))

    products = PPEProduct.objects.filter(is_active=True).order_by('name')

    rows = []

    def iter_arrival_size_entries(arrival):
        breakdown = arrival.size_breakdown if isinstance(arrival.size_breakdown, dict) else {}
        if breakdown:
            for raw_size, raw_qty in breakdown.items():
                normalized_size = normalize_size_value(raw_size)
                if not normalized_size:
                    continue
                try:
                    quantity = int(raw_qty)
                except (TypeError, ValueError):
                    continue
                if quantity <= 0:
                    continue
                display_size = str(raw_size).strip() or normalized_size
                yield normalized_size, display_size, quantity
            return

        normalized_size = normalize_size_value(arrival.size)
        if not normalized_size:
            return

        try:
            quantity = int(arrival.quantity or 0)
        except (TypeError, ValueError):
            quantity = 0

        if quantity <= 0:
            return

        display_size = str(arrival.size).strip() if arrival.size else normalized_size
        yield normalized_size, display_size, quantity

    for product in products:
        arrivals_to = list(
            PPEArrival.objects
            .filter(ppeproduct_id=product.id, received_at__lte=effective_to)
            .order_by('id')
        )

        issued_items_to = list(
            Item.objects
            .filter(
                ppeproduct__id=product.id,
                issued_at__lte=to_dt,
                is_deleted=False,
                affects_stock=True,
            )
            .distinct()
        )

        size_label_map = {}

        for arrival in arrivals_to:
            for normalized_size, display_size, _ in iter_arrival_size_entries(arrival):
                if normalized_size not in size_label_map:
                    size_label_map[normalized_size] = display_size

        product_key = str(product.id)
        for issued_item in issued_items_to:
            size_map = issued_item.ppe_sizes if isinstance(issued_item.ppe_sizes, dict) else {}
            raw_size = size_map.get(product_key, '')
            normalized_size = normalize_size_value(raw_size)
            if not normalized_size:
                continue
            if normalized_size not in size_label_map:
                size_label_map[normalized_size] = str(raw_size).strip() or normalized_size

        if size_label_map:
            for normalized_size in sorted(size_label_map.keys()):
                arrived_period = 0
                arrived_total_to = 0

                for arrival in arrivals_to:
                    for entry_size, _, quantity in iter_arrival_size_entries(arrival):
                        if entry_size != normalized_size:
                            continue
                        arrived_total_to += quantity
                        if from_date and arrival.received_at < from_date:
                            continue
                        arrived_period += quantity

                issued_period = 0
                issued_total_to = 0

                for issued_item in issued_items_to:
                    size_map = issued_item.ppe_sizes if isinstance(issued_item.ppe_sizes, dict) else {}
                    issued_size = normalize_size_value(size_map.get(product_key, ''))
                    if issued_size != normalized_size:
                        continue

                    issued_units = get_ppe_issue_quantity(issued_item.ppe_quantities, product.id)
                    issued_total_to += issued_units
                    if from_dt and issued_item.issued_at < from_dt:
                        continue
                    issued_period += issued_units

                remaining = max(arrived_total_to - issued_total_to, 0)
                display_size = size_label_map.get(normalized_size, normalized_size)

                rows.append({
                    'product_id': product.id,
                    'product_name': f'{product.name} (Размер {display_size})',
                    'arrived': int(arrived_period),
                    'issued': int(issued_period),
                    'remaining': int(remaining),
                    'low_stock_threshold': int(product.low_stock_threshold or 0),
                })
        else:
            arrived_period_qs = PPEArrival.objects.filter(ppeproduct_id=product.id)
            if from_date:
                arrived_period_qs = arrived_period_qs.filter(received_at__gte=from_date)
            arrived_period_qs = arrived_period_qs.filter(received_at__lte=effective_to)
            arrived_period = (
                arrived_period_qs
                .aggregate(total=Sum('quantity'))
                .get('total') or 0
            )

            sizeless_items = list(
                Item.objects
                .filter(
                    ppeproduct__id=product.id,
                    issued_at__lte=to_dt,
                    is_deleted=False,
                    affects_stock=True,
                )
                .distinct()
            )
            issued_period = 0
            issued_total_to = 0
            for issued_item in sizeless_items:
                units = get_ppe_issue_quantity(issued_item.ppe_quantities, product.id)
                issued_total_to += units
                if from_dt and issued_item.issued_at < from_dt:
                    continue
                issued_period += units

            arrived_total_to = (
                PPEArrival.objects
                .filter(ppeproduct_id=product.id, received_at__lte=effective_to)
                .aggregate(total=Sum('quantity'))
                .get('total') or 0
            )

            remaining = max(arrived_total_to - issued_total_to, 0)

            rows.append({
                'product_id': product.id,
                'product_name': product.name,
                'arrived': int(arrived_period),
                'issued': int(issued_period),
                'remaining': int(remaining),
                'low_stock_threshold': int(product.low_stock_threshold or 0),
            })

    totals = {
        'arrived': sum(row['arrived'] for row in rows),
        'issued': sum(row['issued'] for row in rows),
        'remaining': sum(row['remaining'] for row in rows),
    }

    return rows, totals, effective_to


class PPEStatisticsApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def get(request, *args, **kwargs):
        if not user_has_page_access(request.user, 'statistics'):
            return Response(
                {"error": "У вас нет прав для просмотра статистики."},
                status=status.HTTP_403_FORBIDDEN
            )

        from_raw = request.query_params.get('from')
        to_raw = request.query_params.get('to')

        from_date = None
        to_date = None

        if from_raw:
            try:
                from_date = dt.date.fromisoformat(from_raw)
            except ValueError:
                return Response({'error': "Noto'g'ri from sana formati. YYYY-MM-DD yuboring"}, status=status.HTTP_400_BAD_REQUEST)

        if to_raw:
            try:
                to_date = dt.date.fromisoformat(to_raw)
            except ValueError:
                return Response({'error': "Noto'g'ri to sana formati. YYYY-MM-DD yuboring"}, status=status.HTTP_400_BAD_REQUEST)

        if from_date and to_date and from_date > to_date:
            return Response({'error': 'Дата начала не может быть больше даты окончания.'}, status=status.HTTP_400_BAD_REQUEST)

        rows, totals, effective_to = _compute_ppe_stock_rows(from_date, to_date)

        return Response({
            'date_from': from_date.isoformat() if from_date else '',
            'date_to': effective_to.isoformat(),
            'totals': totals,
            'rows': rows,
        }, status=status.HTTP_200_OK)


class PublicPPEStockApiView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @staticmethod
    def get(request, *args, **kwargs):
        rows, totals, effective_to = _compute_ppe_stock_rows(None, timezone.localdate())
        return Response({
            'date_to': effective_to.isoformat(),
            'totals': totals,
            'rows': rows,
        }, status=status.HTTP_200_OK)


class PublicWarehouseStatusApiView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @staticmethod
    def get(request, *args, **kwargs):
        from django.utils.timezone import now
        from datetime import timedelta
        cutoff = now() - timedelta(seconds=WAREHOUSE_PRESENCE_SECONDS)
        is_open = CustomToken.objects.filter(
            user__role_profile__role=UserRole.WAREHOUSE_STAFF,
            last_seen__gte=cutoff,
        ).exists()
        return Response({'is_open': is_open}, status=status.HTTP_200_OK)


class PPEStatisticsArrivalDetailsApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def get(request, *args, **kwargs):
        if not user_has_page_access(request.user, 'statistics'):
            return Response(
                {"error": "У вас нет прав для просмотра деталей статистики."},
                status=status.HTTP_403_FORBIDDEN
            )

        product_id_raw = request.query_params.get('product_id')
        if not product_id_raw:
            return Response({'error': 'product_id обязателен.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            product_id = int(product_id_raw)
        except (TypeError, ValueError):
            return Response({'error': 'product_id должен быть числом.'}, status=status.HTTP_400_BAD_REQUEST)

        from_raw = request.query_params.get('from')
        to_raw = request.query_params.get('to')
        size_raw = request.query_params.get('size', '')

        from_date = None
        to_date = None

        if from_raw:
            try:
                from_date = dt.date.fromisoformat(from_raw)
            except ValueError:
                return Response({'error': "Noto'g'ri from sana formati. YYYY-MM-DD yuboring"}, status=status.HTTP_400_BAD_REQUEST)

        if to_raw:
            try:
                to_date = dt.date.fromisoformat(to_raw)
            except ValueError:
                return Response({'error': "Noto'g'ri to sana formati. YYYY-MM-DD yuboring"}, status=status.HTTP_400_BAD_REQUEST)

        if from_date and to_date and from_date > to_date:
            return Response({'error': 'Дата начала не может быть больше даты окончания.'}, status=status.HTTP_400_BAD_REQUEST)

        product = get_object_or_404(PPEProduct, pk=product_id)
        normalized_size = normalize_size_value(size_raw)

        arrivals_qs = (
            PPEArrival.objects
            .filter(ppeproduct_id=product_id)
            .select_related('addedUser')
            .order_by('-received_at', '-id')
        )

        if from_date:
            arrivals_qs = arrivals_qs.filter(received_at__gte=from_date)

        if to_date:
            arrivals_qs = arrivals_qs.filter(received_at__lte=to_date)

        arrivals = []
        total_arrived = 0

        for arrival in arrivals_qs:
            breakdown = arrival.size_breakdown if isinstance(arrival.size_breakdown, dict) else {}
            entries = []

            if breakdown:
                for raw_size, raw_qty in breakdown.items():
                    entry_size = normalize_size_value(raw_size)
                    if normalized_size and entry_size != normalized_size:
                        continue

                    try:
                        quantity = int(raw_qty)
                    except (TypeError, ValueError):
                        continue

                    if quantity <= 0:
                        continue

                    entries.append({
                        'size': str(raw_size).strip() or entry_size,
                        'quantity': quantity,
                    })
            else:
                entry_size = normalize_size_value(arrival.size)
                if not normalized_size or entry_size == normalized_size:
                    try:
                        quantity = int(arrival.quantity or 0)
                    except (TypeError, ValueError):
                        quantity = 0

                    if quantity > 0:
                        entries.append({
                            'size': str(arrival.size).strip() if arrival.size else '',
                            'quantity': quantity,
                        })

            for entry in entries:
                accepted_by = arrival.addedUser
                accepted_by_name = ''
                if accepted_by:
                    accepted_by_name = ' '.join(
                        part for part in [accepted_by.last_name, accepted_by.first_name] if part
                    ).strip()

                arrivals.append({
                    'arrival_id': arrival.id,
                    'received_at': arrival.received_at,
                    'quantity': entry['quantity'],
                    'size': entry['size'],
                    'note': arrival.note or '',
                    'accepted_by': {
                        'id': accepted_by.id if accepted_by else None,
                        'username': accepted_by.username if accepted_by else '',
                        'full_name': accepted_by_name or (accepted_by.username if accepted_by else ''),
                    },
                })
                total_arrived += entry['quantity']

        return Response({
            'product_id': product.id,
            'product_name': product.name,
            'size': size_raw,
            'date_from': from_date.isoformat() if from_date else '',
            'date_to': to_date.isoformat() if to_date else '',
            'total_arrived': total_arrived,
            'arrivals': arrivals,
        }, status=status.HTTP_200_OK)


class PPEStatisticsIssuedDetailsApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def get(request, *args, **kwargs):
        if not user_has_page_access(request.user, 'statistics'):
            return Response(
                {"error": "У вас нет прав для просмотра деталей выдачи."},
                status=status.HTTP_403_FORBIDDEN
            )

        product_id_raw = request.query_params.get('product_id')
        if not product_id_raw:
            return Response({'error': 'product_id обязателен.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            product_id = int(product_id_raw)
        except (TypeError, ValueError):
            return Response({'error': 'product_id должен быть числом.'}, status=status.HTTP_400_BAD_REQUEST)

        from_raw = request.query_params.get('from')
        to_raw = request.query_params.get('to')
        size_raw = request.query_params.get('size', '')

        from_date = None
        to_date = None

        if from_raw:
            try:
                from_date = dt.date.fromisoformat(from_raw)
            except ValueError:
                return Response({'error': "Noto'g'ri from sana formati. YYYY-MM-DD yuboring"}, status=status.HTTP_400_BAD_REQUEST)

        if to_raw:
            try:
                to_date = dt.date.fromisoformat(to_raw)
            except ValueError:
                return Response({'error': "Noto'g'ri to sana formati. YYYY-MM-DD yuboring"}, status=status.HTTP_400_BAD_REQUEST)

        if from_date and to_date and from_date > to_date:
            return Response({'error': 'Дата начала не может быть больше даты окончания.'}, status=status.HTTP_400_BAD_REQUEST)

        product = get_object_or_404(PPEProduct, pk=product_id)
        normalized_size = normalize_size_value(size_raw)
        product_key = str(product_id)

        items_qs = (
            Item.objects
            .filter(
                ppeproduct__id=product_id,
                is_deleted=False,
                affects_stock=True,
            )
            .select_related('issued_by')
            .distinct()
            .order_by('-issued_at', '-id')
        )
        items = list(items_qs)
        attach_employee_snapshots(items)

        if from_date:
            from_dt = timezone.make_aware(dt.datetime.combine(from_date, dt.time.min))
            items = [item for item in items if item.issued_at and item.issued_at >= from_dt]

        if to_date:
            to_dt = timezone.make_aware(dt.datetime.combine(to_date, dt.time.max))
            items = [item for item in items if item.issued_at and item.issued_at <= to_dt]

        issues = []
        for item in items:
            size_map = item.ppe_sizes if isinstance(item.ppe_sizes, dict) else {}
            raw_item_size = size_map.get(product_key, '')
            item_size = normalize_size_value(raw_item_size)

            if normalized_size and item_size != normalized_size:
                continue

            employee = item.employee
            issued_by = item.issued_by
            employee_full_name = ' '.join(
                part for part in [employee.last_name, employee.first_name, employee.surname] if part
            ).strip()
            issuer_full_name = ''
            if issued_by:
                issuer_full_name = ' '.join(
                    part for part in [issued_by.last_name, issued_by.first_name] if part
                ).strip()

            issues.append({
                'item_id': item.id,
                'employee_id': item.employee_service_id,
                'employee_slug': item.employee_slug or getattr(employee, 'slug', ''),
                'employee_name': employee_full_name,
                'tabel_number': employee.tabel_number,
                'department_name': employee.department.name if getattr(employee, 'department', None) else '',
                'section_name': employee.section.name if getattr(employee, 'section', None) else '',
                'position': employee.position or '',
                'issued_at': item.issued_at,
                'issued_by': {
                    'id': issued_by.id if issued_by else None,
                    'username': issued_by.username if issued_by else '',
                    'full_name': issuer_full_name or (issued_by.username if issued_by else ''),
                },
                'size': str(raw_item_size).strip() or item_size or '',
            })

        return Response({
            'product_id': product.id,
            'product_name': product.name,
            'size': size_raw,
            'date_from': from_date.isoformat() if from_date else '',
            'date_to': to_date.isoformat() if to_date else '',
            'total_issued': len(issues),
            'issues': issues,
        }, status=status.HTTP_200_OK)


class PPEArrivalListCreateApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def get(request, *args, **kwargs):
        if not user_has_page_access(request.user, 'ppe_arrival'):
            return Response(
                {"error": "У вас нет прав для просмотра приема СИЗ."},
                status=status.HTTP_403_FORBIDDEN
            )

        arrivals = (
            PPEArrival.objects
            .select_related('ppeproduct', 'addedUser')
            .order_by('-received_at', '-id')
        )
        serializer = PPEArrivalSerializer(arrivals, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @staticmethod
    def post(request, *args, **kwargs):
        permission_error = ensure_can_submit_ppe_arrival(request)
        if permission_error:
            return permission_error

        serializer = PPEArrivalSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        arrival = serializer.save(addedUser=request.user)
        return Response(PPEArrivalSerializer(arrival).data, status=status.HTTP_201_CREATED)


class ItemAddApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def get(request, *args, **kwargs):
        slug = kwargs.get('slug')
        if not slug:
            return Response({"error": "Slug not found"}, status=status.HTTP_400_BAD_REQUEST)

        source_item = (
            Item.objects
            .select_related('issued_by')
            .prefetch_related('ppeproduct')
            .filter(slug=slug, is_deleted=False)
            .first()
        )

        payload_item = None
        source_employee = None
        if source_item:
            attach_employee_snapshots([source_item])
            source_employee = build_employee_snapshot(
                getattr(source_item, '_employee_snapshot_override', None) or source_item.employee_snapshot
            )
            payload_item = ItemSerializer(
                source_item,
                context={'include_ppe_split': True, 'include_issue_history': True}
            ).data
        else:
            employee = fetch_employee_by_slug_or_404(slug)
            if not employee:
                return Response({"error": "Slug bo'yicha ma'lumot topilmadi"}, status=status.HTTP_404_NOT_FOUND)

            source_employee = employee
            _, payload_item = build_latest_item_payload_for_employee(employee)

        ppe_products_payload = build_employee_ppe_products_payload(source_employee)

        employee_sizes = None
        if source_employee:
            employee_sizes = {
                "clothe_size": source_employee.get('clothe_size') or None,
                "shoe_size": source_employee.get('shoe_size') or None,
            }

        departments = list_departments()
        sections = list_sections()

        return Response({
            "item": payload_item,
            "ppe_products": ppe_products_payload,
            "employee_sizes": employee_sizes,
            "departments": departments,
            "sections": sections,
        })


    @staticmethod
    def post(request, *args, **kwargs):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        slug = kwargs.get('slug')
        if not slug:
            return Response({"error": "Slug not found"}, status=status.HTTP_400_BAD_REQUEST)

        source_item = (
            Item.objects
            .filter(slug=slug, is_deleted=False)
            .first()
        )
        source_employee = None
        if source_item:
            attach_employee_snapshots([source_item])
            source_employee = build_employee_snapshot(
                getattr(source_item, '_employee_snapshot_override', None) or source_item.employee_snapshot
            )

        if source_employee is None:
            source_employee = fetch_employee_by_slug_or_404(slug)

        if source_employee is None:
            return Response({"error": "Slug bo'yicha ma'lumot topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        source_employee_id = source_employee.get('external_id') or source_employee.get('id')

        ppeproduct_ids = request.data.get('ppeproduct', [])
        if not isinstance(ppeproduct_ids, list):
            return Response({"error": "ppeproduct list bo'lishi kerak"}, status=status.HTTP_400_BAD_REQUEST)
        if not ppeproduct_ids:
            return Response({"error": "Kamida bitta Средство защиты tanlang"}, status=status.HTTP_400_BAD_REQUEST)

        issued_at = timezone.now()

        products = list(PPEProduct.objects.filter(id__in=ppeproduct_ids))
        if not products:
            return Response({"error": "Tanlangan Средства защиты topilmadi"}, status=status.HTTP_400_BAD_REQUEST)

        raw_quantities = request.data.get('ppe_quantities', {})
        if raw_quantities is None:
            raw_quantities = {}
        if not isinstance(raw_quantities, dict):
            return Response({"error": "ppe_quantities object bo'lishi kerak"}, status=status.HTTP_400_BAD_REQUEST)

        normalized_quantities = {}
        quantity_by_product_id = {}
        quantity_errors = []
        for product in products:
            max_q = int(product.max_issue_quantity or 1)
            requested_q = get_ppe_issue_quantity(raw_quantities, product.id)
            if requested_q > max_q:
                quantity_errors.append(f"{product.name} — макс. {max_q}")
            quantity = min(requested_q, max_q)
            quantity_by_product_id[product.id] = quantity
            if quantity > 1:
                normalized_quantities[str(product.id)] = quantity

        if quantity_errors:
            return Response(
                {
                    "error": "Превышено максимальное количество за одну выдачу: " + "; ".join(quantity_errors),
                    "error_code": "ppe_quantity_exceeded",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        employee_gender = get_employee_gender_code(source_employee)
        incompatible_products = []
        disallowed_products = []
        if employee_gender:
            for product in products:
                target_gender = str(product.target_gender or PPEProduct.TARGET_GENDER_ALL).strip().upper()
                if target_gender not in {PPEProduct.TARGET_GENDER_ALL, employee_gender}:
                    incompatible_products.append(product.name)

        for product in products:
            if not is_product_allowed_for_employee(product, source_employee):
                disallowed_products.append(product.name)

        if disallowed_products:
            return Response(
                {
                    "error": "Выбраны СИЗ, не разрешённые для должности сотрудника: " + ", ".join(disallowed_products),
                    "error_code": "ppe_not_allowed",
                    "products": disallowed_products,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if incompatible_products:
            return Response(
                {
                    "error": "Выбраны СИЗ, не подходящие по полу сотрудника: " + ", ".join(incompatible_products),
                    "error_code": "ppe_gender_mismatch",
                    "products": incompatible_products,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        group_conflicts = find_ppe_issue_group_conflicts(products)
        if group_conflicts:
            details = "; ".join(" / ".join(names) for names in group_conflicts)
            return Response(
                {
                    "error": f"Из одной группы СИЗ можно выдать только один: {details}",
                    "error_code": "ppe_group_conflict",
                    "products": [name for names in group_conflicts for name in names],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        members_by_product, group_products_by_id = load_ppe_issue_groups(products)
        latest_item_by_product = get_latest_items_for_products(
            Item.objects.filter(employee_service_id=source_employee_id, is_deleted=False),
            {member_id for member_ids in members_by_product.values() for member_id in member_ids},
        )

        blocked_products = []
        for product in products:
            # Same timeline as the add-item page: the latest issue of the product or of
            # any interchangeable product of its issue group.
            last_issue = resolve_ppe_last_issue(
                product,
                get_effective_product_renewal_months(product, source_employee),
                members_by_product.get(product.id, [product.id]),
                latest_item_by_product,
                group_products_by_id,
                source_employee,
            )
            if last_issue is None:
                continue

            source_product, latest_issue_with_product, renewal_months, last_quantity = last_issue
            if renewal_months <= 0:
                continue

            # Last issue of N units postpones the next entitlement by N periods.
            due_date = add_calendar_months(latest_issue_with_product.issued_at, renewal_months * last_quantity - 1)
            if issued_at < due_date:
                months_left = get_months_remaining(issued_at, due_date)
                blocked_products.append({
                    "product_id": product.id,
                    "name": (
                        product.name if source_product.id == product.id
                        else f"{product.name} (выдан {source_product.name})"
                    ),
                    "months_left": months_left,
                    "due_date": timezone.localtime(due_date).strftime('%d.%m.%Y'),
                })

        if blocked_products:
            details = "; ".join(
                f"{entry['name']} — еще {entry['months_left']} мес. (до {entry['due_date']})"
                for entry in blocked_products
            )
            return Response(
                {
                    "error": f"Выдача недоступна: {details}",
                    "error_code": "ppe_not_due",
                    "not_due_products": blocked_products,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_sizes = request.data.get('ppe_sizes', {})
        if raw_sizes is None:
            raw_sizes = {}
        if not isinstance(raw_sizes, dict):
            return Response({"error": "ppe_sizes object bo'lishi kerak"}, status=status.HTTP_400_BAD_REQUEST)

        selected_product_ids = {str(product.id) for product in products}
        normalized_sizes = {}
        for key, value in raw_sizes.items():
            product_id = str(key)
            if product_id not in selected_product_ids:
                continue
            size_value = str(value).strip()
            if size_value:
                normalized_sizes[product_id] = size_value[:64]

        unavailable_sizes = []
        for product in products:
            size_value = normalized_sizes.get(str(product.id), '').strip()
            if not size_value:
                continue

            needed_quantity = quantity_by_product_id.get(product.id, 1)
            remaining_quantity = get_product_size_remaining_quantity(product.id, size_value)
            if remaining_quantity < needed_quantity:
                unavailable_sizes.append({
                    'product_id': product.id,
                    'name': product.name,
                    'size': size_value,
                    'needed': needed_quantity,
                    'remaining': max(remaining_quantity, 0),
                })

        if unavailable_sizes:
            details = '; '.join(
                (
                    f"{entry['name']} (размер {entry['size']}): нужно {entry['needed']}, на складе {entry['remaining']}"
                    if entry['needed'] > 1
                    else f"{entry['name']} (размер {entry['size']}) yo'q"
                )
                for entry in unavailable_sizes
            )
            return Response(
                {
                    'error': f"На складе нет нужного размера: {details}",
                    'error_code': 'ppe_size_out_of_stock',
                    'out_of_stock': unavailable_sizes,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        pending_issue = PendingItemIssue(
            ppeproduct_ids=[p.id for p in products],
            ppe_sizes=normalized_sizes,
            ppe_quantities=normalized_quantities,
            status=PendingItemIssue.STATUS_PENDING,
            created_by=request.user,
        )
        pending_issue.set_employee_snapshot(source_employee)

        verified_image_payload = request.data.get('verified_image')
        if verified_image_payload:
            try:
                if verified_image_payload.startswith('data:image'):
                    header, base64_data = verified_image_payload.split(',', 1)
                else:
                    base64_data = verified_image_payload
                image_data = base64.b64decode(base64_data)
                pending_issue.verified_image.save(
                    f'pending_verified_{source_employee_id}_{timezone.now().strftime("%Y%m%d%H%M%S")}.jpg',
                    ContentFile(image_data),
                    save=False
                )
            except Exception:
                pass

        pending_issue.save()

        return Response({
            'pending_issue_id': pending_issue.id,
            'expires_at': pending_issue.expires_at.isoformat(),
            'redirect_url': f'/signature/{pending_issue.id}',
        }, status=status.HTTP_201_CREATED)


class TelegramBotLookupRequestSerializer(serializers.Serializer):
    phone_number = serializers.CharField(help_text='Xodim Telegram orqali share qilgan telefon raqami.')
    tabel_number = serializers.CharField(help_text='Xodim kiritgan tabel raqami.')


class TelegramBotDepartmentSerializer(serializers.Serializer):
    id = serializers.IntegerField(required=False, allow_null=True)
    name = serializers.CharField(allow_blank=True)
    boss_fullName = serializers.CharField(allow_blank=True, required=False)


class TelegramBotSectionSerializer(serializers.Serializer):
    id = serializers.IntegerField(required=False, allow_null=True)
    name = serializers.CharField(allow_blank=True)
    department_id = serializers.IntegerField(required=False, allow_null=True)


class TelegramBotEmployeeSerializer(serializers.Serializer):
    id = serializers.IntegerField(required=False, allow_null=True)
    external_id = serializers.CharField(allow_blank=True)
    slug = serializers.CharField(allow_blank=True)
    full_name = serializers.CharField(allow_blank=True)
    tabel_number = serializers.CharField(allow_blank=True)
    phone_number_1 = serializers.CharField(allow_blank=True)
    phone_number_2 = serializers.CharField(allow_blank=True)
    position = serializers.CharField(allow_blank=True)
    department = TelegramBotDepartmentSerializer(required=False)
    section = TelegramBotSectionSerializer(required=False)


class TelegramBotLastReceivedProductSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    type_product = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    type_product_display = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    renewal_months = serializers.IntegerField(required=False)
    size = serializers.CharField(allow_blank=True, required=False)
    is_new = serializers.BooleanField(allow_null=True, required=False)


class TelegramBotPPEProductSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    type_product = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    type_product_display = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    renewal_months = serializers.IntegerField()
    can_issue = serializers.BooleanField()
    months_left = serializers.IntegerField()
    remaining_text = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    not_due_message = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    last_issued_at = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    next_due_date = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    default_size = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    size_type = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    default_size_remaining = serializers.IntegerField(allow_null=True, required=False)
    stock_available = serializers.BooleanField(allow_null=True, required=False)
    stock_message = serializers.CharField(allow_blank=True, allow_null=True, required=False)


class TelegramBotLookupErrorSerializer(serializers.Serializer):
    error = serializers.CharField()


class TelegramBotLookupResponseSerializer(serializers.Serializer):
    employee = TelegramBotEmployeeSerializer()
    last_received_at = serializers.CharField(allow_blank=True, allow_null=True, required=False)
    last_received_products = TelegramBotLastReceivedProductSerializer(many=True)
    available_now_products = TelegramBotPPEProductSerializer(many=True)
    upcoming_products = TelegramBotPPEProductSerializer(many=True)
    all_ppe_products = TelegramBotPPEProductSerializer(many=True)
    item = serializers.JSONField()


class TelegramBotEmployeePPELookupApiView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        tags=['Telegram Bot'],
        operation_id='telegram_bot_employee_ppe_lookup',
        summary='Telefon va tabel bo‘yicha xodimning PPE holatini olish',
        description=(
            'Telegram bot integratsiyasi uchun endpoint. '\
            'Xodim avval telefon raqamini share qiladi, keyin tabel raqamini yuboradi. '\
            'Endpoint xodimni employee_service dan topadi va quyidagilarni qaytaradi: '\
            'oxirgi olingan PPE mahsulotlari, hozir olish mumkin bo‘lgan mahsulotlar, '\
            'hamda keyinroq olish mumkin bo‘ladigan mahsulotlar va ularning muddatlari.'
        ),
        request=TelegramBotLookupRequestSerializer,
        responses={
            200: OpenApiResponse(response=TelegramBotLookupResponseSerializer, description='Xodim topildi va PPE maʼlumotlari qaytarildi.'),
            400: OpenApiResponse(response=TelegramBotLookupErrorSerializer, description='So‘rov noto‘g‘ri: phone_number yoki tabel_number yuborilmagan.'),
            404: OpenApiResponse(response=TelegramBotLookupErrorSerializer, description='Xodim topilmadi yoki telefon raqami mos kelmadi.'),
            503: OpenApiResponse(response=TelegramBotLookupErrorSerializer, description='employee_service vaqtincha ishlamayapti.'),
        },
        examples=[
            OpenApiExample(
                'Request example',
                value={'phone_number': '+998901234567', 'tabel_number': 'TG-501'},
                request_only=True,
            ),
            OpenApiExample(
                'Success example',
                value={
                    'employee': {
                        'id': 501,
                        'external_id': '501',
                        'slug': 'telegram-employee-501',
                        'full_name': 'Valiyev Ali Botovich',
                        'tabel_number': 'TG-501',
                        'phone_number_1': '+998 90 123 45 67',
                        'phone_number_2': '',
                        'position': 'Engineer',
                        'department': {'id': 12, 'name': '12-Telegram Department', 'boss_fullName': 'Chief User'},
                        'section': {'id': 3, 'name': 'Bot Section', 'department_id': 12},
                    },
                    'last_received_at': '05.03.2026',
                    'last_received_products': [
                        {'id': 1, 'name': 'Helmet', 'type_product': 'unit', 'type_product_display': 'Штучный', 'renewal_months': 12, 'size': '', 'is_new': False}
                    ],
                    'available_now_products': [
                        {'id': 3, 'name': 'Gloves', 'type_product': 'unit', 'type_product_display': 'Штучный', 'renewal_months': 0, 'can_issue': True, 'months_left': 0, 'remaining_text': None, 'not_due_message': None, 'last_issued_at': None, 'next_due_date': None, 'default_size': None, 'size_type': None, 'default_size_remaining': None, 'stock_available': None, 'stock_message': None}
                    ],
                    'upcoming_products': [
                        {'id': 2, 'name': 'Safety Boots', 'type_product': 'unit', 'type_product_display': 'Штучный', 'renewal_months': 6, 'can_issue': False, 'months_left': 4, 'remaining_text': '4 мес.', 'not_due_message': 'Для получения этого продукта осталось 4 мес.', 'last_issued_at': '05.03.2026', 'next_due_date': '05.08.2026', 'default_size': '42', 'size_type': 'shoe', 'default_size_remaining': 0, 'stock_available': False, 'stock_message': 'Нет на складе'}
                    ],
                    'all_ppe_products': [],
                    'item': {'id': 10, 'issued_at': '2026-03-05T10:00:00Z'},
                },
                response_only=True,
                status_codes=['200'],
            ),
        ],
    )
    @staticmethod
    def post(request, *args, **kwargs):
        phone_number = str(request.data.get('phone_number') or '').strip()
        tabel_number = str(request.data.get('tabel_number') or '').strip()

        if not phone_number:
            return Response({'error': 'phone_number majburiy'}, status=status.HTTP_400_BAD_REQUEST)
        if not tabel_number:
            return Response({'error': 'tabel_number majburiy'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            employee = find_employee_for_telegram_lookup(phone_number, tabel_number)
        except EmployeeServiceClientError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        if not employee:
            return Response({'error': 'Xodim topilmadi yoki telefon raqami mos emas'}, status=status.HTTP_404_NOT_FOUND)

        latest_item, item_payload = build_latest_item_payload_for_employee(employee, request=request)
        ppe_products = build_employee_ppe_products_payload(employee)

        last_received_products = []
        last_received_at = None
        if latest_item is not None:
            last_received_at = format_local_date_value(latest_item.issued_at)
            last_received_products = item_payload.get('ppeproduct_info') or []

        available_now_products = [row for row in ppe_products if row.get('can_issue')]
        upcoming_products = [row for row in ppe_products if not row.get('can_issue')]

        return Response({
            'employee': {
                'id': employee.get('id'),
                'external_id': employee.get('external_id'),
                'slug': employee.get('slug'),
                'full_name': employee.get('full_name'),
                'tabel_number': employee.get('tabel_number'),
                'phone_number_1': employee.get('phone_number_1') or '',
                'phone_number_2': employee.get('phone_number_2') or '',
                'position': employee.get('position') or '',
                'department': employee.get('department') or {},
                'section': employee.get('section') or {},
            },
            'last_received_at': last_received_at,
            'last_received_products': last_received_products,
            'available_now_products': available_now_products,
            'upcoming_products': upcoming_products,
            'all_ppe_products': ppe_products,
            'item': item_payload,
        })


class ItemStockCheckApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def post(request, *args, **kwargs):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        raw_product_id = request.data.get('ppeproduct_id')
        size_value = str(request.data.get('size', '')).strip()

        try:
            product_id = int(raw_product_id)
        except (TypeError, ValueError):
            return Response({'error': 'ppeproduct_id noto\'g\'ri'}, status=status.HTTP_400_BAD_REQUEST)

        if not PPEProduct.objects.filter(id=product_id, is_active=True).exists():
            return Response({'error': 'Средство защиты topilmadi'}, status=status.HTTP_404_NOT_FOUND)

        if not size_value:
            return Response({'error': 'Размер kiriting'}, status=status.HTTP_400_BAD_REQUEST)

        remaining_quantity = get_product_size_remaining_quantity(product_id, size_value)
        return Response(
            {
                'ppeproduct_id': product_id,
                'size': size_value,
                'remaining': remaining_quantity,
                'available': remaining_quantity > 0,
            },
            status=status.HTTP_200_OK,
        )


class ItemAvailableSizesApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def get(request, product_id, *args, **kwargs):
        try:
            product_id = int(product_id)
        except (TypeError, ValueError):
            return Response({'error': 'ppeproduct_id noto\'g\'ri'}, status=status.HTTP_400_BAD_REQUEST)

        if not PPEProduct.objects.filter(id=product_id, is_active=True).exists():
            return Response({'error': 'Средство защиты topilmadi'}, status=status.HTTP_404_NOT_FOUND)

        available_sizes = get_product_available_sizes(product_id)
        return Response({
            'ppeproduct_id': product_id,
            'available_sizes': available_sizes,
        }, status=status.HTTP_200_OK)











































class PendingIssueDetailApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _build_pending_response(request, pending: PendingItemIssue):
        now = timezone.now()

        if pending.status == PendingItemIssue.STATUS_PENDING and now > pending.expires_at:
            pending.status = PendingItemIssue.STATUS_EXPIRED
            pending.save(update_fields=["status"])

        if pending.status == PendingItemIssue.STATUS_EXPIRED:
            return Response({"error": "Время истекло. Начните заново.", "expired": True}, status=status.HTTP_400_BAD_REQUEST)

        if pending.status == PendingItemIssue.STATUS_CONFIRMED:
            return Response({
                "error": "Уже подтверждено",
                "confirmed": True,
                "item_slug": pending.confirmed_item.slug if pending.confirmed_item else None,
            }, status=status.HTTP_400_BAD_REQUEST)

        products = PPEProduct.objects.filter(id__in=pending.ppeproduct_ids)
        products_list = []
        for p in products:
            size = pending.ppe_sizes.get(str(p.id), "")
            products_list.append({
                "id": p.id,
                "name": p.name,
                "type_product_display": p.get_type_product_display() if p.type_product else None,
                "size": size,
            })

        employee_payload = build_employee_snapshot(
            getattr(pending, '_employee_snapshot_override', None) or pending.employee_snapshot
        )
        employee = pending.employee
        time_remaining = max(0, (pending.expires_at - now).total_seconds())

        base_image_url = employee_payload.get('base_image') or employee_payload.get('base_image_url')
        base_image_data = employee_payload.get('base_image_data')

        return Response(
            {
                "id": pending.id,
                "status": pending.status,
                "employee_signature_present": bool(pending.signature_image),
                "warehouse_signature_present": bool(pending.warehouse_signature_image),
                "requires_warehouse_signature": bool(pending.signature_image and not pending.warehouse_signature_image),
                "expires_at": pending.expires_at.isoformat(),
                "time_remaining_seconds": int(time_remaining),
                "employee": {
                    "id": employee.id,
                    "slug": employee.slug,
                    "first_name": employee.first_name,
                    "last_name": employee.last_name,
                    "surname": employee.surname,
                    "full_name": f"{employee.last_name} {employee.first_name} {employee.surname}",
                    "tabel_number": employee.tabel_number,
                    "position": employee.position,
                    "requires_face_id_checkout": employee.requires_face_id_checkout,
                    "base_image": base_image_url,
                    "base_image_data": base_image_data,
                },
                "products": products_list,
                "created_at": pending.created_at.isoformat(),
            }
        )

    @staticmethod
    def get(request, *args, **kwargs):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        pending_id = kwargs.get("pk")
        if not pending_id:
            return Response({"error": "ID not found"}, status=status.HTTP_400_BAD_REQUEST)

        pending = (
            PendingItemIssue.objects.select_related("created_by")
            .filter(id=pending_id)
            .first()
        )
        if not pending:
            return Response({"error": "Запись не найдена"}, status=status.HTTP_404_NOT_FOUND)

        return PendingIssueDetailApiView._build_pending_response(request, pending)


class PendingIssueForEmployeeApiView(APIView):

    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def get(request, *args, **kwargs):
        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        employee_id = kwargs.get("employee_id") or kwargs.get("pk")
        if not employee_id:
            return Response({"pending": None}, status=status.HTTP_200_OK)

        pending = (
            PendingItemIssue.objects.select_related("created_by")
            .filter(employee_service_id=employee_id, status=PendingItemIssue.STATUS_PENDING)
            .order_by("-created_at")
            .first()
        )

        if not pending:
            return Response({"pending": None}, status=status.HTTP_200_OK)

        now = timezone.now()
        if pending.status == PendingItemIssue.STATUS_PENDING and now > pending.expires_at:
            pending.status = PendingItemIssue.STATUS_EXPIRED
            pending.save(update_fields=["status"])
            return Response({"pending": None}, status=status.HTTP_200_OK)

        if pending.status != PendingItemIssue.STATUS_PENDING:
            return Response({"pending": None}, status=status.HTTP_200_OK)

        time_remaining = max(0, (pending.expires_at - now).total_seconds())

        return Response(
            {
                "pending": {
                    "id": pending.id,
                    "expires_at": pending.expires_at.isoformat(),
                    "time_remaining_seconds": int(time_remaining),
                }
            },
            status=status.HTTP_200_OK,
        )


class IssueQRCodeDetailApiView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @staticmethod
    def get(request, *args, **kwargs):
        qr_token = kwargs.get('token')
        if not qr_token:
            return Response({'error': 'QR token not found'}, status=status.HTTP_400_BAD_REQUEST)

        pending = (
            PendingItemIssue.objects
            .select_related('created_by', 'confirmed_item__issued_by')
            .prefetch_related('confirmed_item__ppeproduct')
            .filter(
                qr_token=qr_token,
                status=PendingItemIssue.STATUS_CONFIRMED,
                confirmed_item__isnull=False,
            )
            .first()
        )
        if not pending:
            return Response({'error': 'QR код выдачи не найден'}, status=status.HTTP_404_NOT_FOUND)

        item = pending.confirmed_item
        employee = item.employee
        employee_payload = build_employee_snapshot(
            getattr(item, '_employee_snapshot_override', None) or item.employee_snapshot
        )
        issued_by = item.issued_by or pending.created_by
        issued_by_full_name = ''
        issued_by_position = ''
        issued_by_avatar = None
        if issued_by:
            issued_by_full_name = ' '.join(
                part for part in [issued_by.last_name, issued_by.first_name] if part
            ).strip()
            issued_by_profile = getattr(issued_by, 'role_profile', None)
            if issued_by_profile and issued_by_profile.role:
                issued_by_position = issued_by_profile.get_role_display()
            if issued_by_profile and issued_by_profile.base_avatar:
                try:
                    issued_by_avatar = request.build_absolute_uri(issued_by_profile.base_avatar.url)
                except Exception:
                    issued_by_avatar = None
            if issued_by_profile and issued_by_profile.employee_slug and is_employee_service_enabled():
                try:
                    issuer_employee_payload = get_employee_by_slug(issued_by_profile.employee_slug)
                    issued_by_position = str((issuer_employee_payload or {}).get('position', '')).strip() or issued_by_position
                except EmployeeServiceClientError:
                    pass

        qr_code_image = None
        if pending.qr_code_image:
            try:
                qr_code_image = pending.qr_code_image.url
            except Exception:
                qr_code_image = None

        signature_image = None
        if pending.signature_image:
            try:
                signature_image = pending.signature_image.url
            except Exception:
                signature_image = None

        warehouse_signature_image = None
        if pending.warehouse_signature_image:
            try:
                warehouse_signature_image = pending.warehouse_signature_image.url
            except Exception:
                warehouse_signature_image = None

        size_map = item.ppe_sizes if isinstance(item.ppe_sizes, dict) else {}
        products = [
            {
                'id': product.id,
                'name': product.name,
                'type_product': product.type_product,
                'type_product_display': product.get_type_product_display() if product.type_product else None,
                'renewal_months': int(product.renewal_months or 0) * item.quantity_for(product.id, product.max_issue_quantity),
                'base_renewal_months': int(product.renewal_months or 0),
                'quantity': item.quantity_for(product.id, product.max_issue_quantity),
                'size': size_map.get(str(product.id)) or '',
                'label': format_ppe_product_label(
                    product,
                    size_map.get(str(product.id)) or '',
                    item.quantity_for(product.id, product.max_issue_quantity),
                ),
            }
            for product in item.ppeproduct.all()
        ]

        timeline = [
            {
                'key': 'created',
                'label': 'Заявка на выдачу создана',
                'timestamp': pending.created_at.isoformat() if pending.created_at else None,
                'actor': {
                    'id': pending.created_by.id if pending.created_by else None,
                    'username': pending.created_by.username if pending.created_by else '',
                    'full_name': ' '.join(
                        part for part in [
                            getattr(pending.created_by, 'last_name', ''),
                            getattr(pending.created_by, 'first_name', ''),
                        ] if part
                    ).strip() or (pending.created_by.username if pending.created_by else ''),
                },
                'description': 'Инициирована выдача СИЗ для сотрудника.',
            },
            {
                'key': 'employee_signed',
                'label': 'Сотрудник подписал выдачу',
                'timestamp': pending.employee_signed_at.isoformat() if pending.employee_signed_at else None,
                'actor': {
                    'id': employee.id,
                    'username': employee.tabel_number,
                    'full_name': ' '.join(
                        part for part in [employee.last_name, employee.first_name, employee.surname] if part
                    ).strip(),
                },
                'description': 'Сотрудник подтвердил получение СИЗ своей подписью.',
            },
            {
                'key': 'warehouse_signed',
                'label': 'Кладовщик подтвердил выдачу',
                'timestamp': pending.warehouse_signed_at.isoformat() if pending.warehouse_signed_at else None,
                'actor': {
                    'id': issued_by.id if issued_by else None,
                    'username': issued_by.username if issued_by else '',
                    'full_name': issued_by_full_name or (issued_by.username if issued_by else ''),
                },
                'description': 'Кладовщик завершил оформление и подтвердил выдачу.',
            },
            {
                'key': 'confirmed',
                'label': 'Выдача проведена в системе',
                'timestamp': pending.confirmed_at.isoformat() if pending.confirmed_at else None,
                'actor': {
                    'id': issued_by.id if issued_by else None,
                    'username': issued_by.username if issued_by else '',
                    'full_name': issued_by_full_name or (issued_by.username if issued_by else ''),
                },
                'description': 'Запись сохранена как итоговая выдача СИЗ.',
            },
        ]

        return Response(
            {
                'qr_token': str(pending.qr_token),
                'qr_frontend_path': pending.get_qr_frontend_path(),
                'qr_scan_url': request.build_absolute_uri(pending.get_qr_frontend_path()),
                'qr_code_image': qr_code_image,
                'employee': {
                    'id': employee.id,
                    'slug': employee.slug,
                    'first_name': employee.first_name,
                    'last_name': employee.last_name,
                    'surname': employee.surname,
                    'full_name': ' '.join(
                        part for part in [employee.last_name, employee.first_name, employee.surname] if part
                    ).strip(),
                    'tabel_number': employee.tabel_number,
                    'position': employee.position,
                    'department_name': employee.department.name if getattr(employee, 'department', None) else '',
                    'section_name': employee.section.name if getattr(employee, 'section', None) else '',
                    'base_image': employee_payload.get('base_image') or employee_payload.get('base_image_url'),
                    'base_image_data': employee_payload.get('base_image_data'),
                },
                'issue': {
                    'item_id': item.id,
                    'item_slug': item.slug,
                    'issued_at': item.issued_at.isoformat() if item.issued_at else None,
                    'confirmed_at': pending.confirmed_at.isoformat() if pending.confirmed_at else None,
                    'employee_signed_at': pending.employee_signed_at.isoformat() if pending.employee_signed_at else None,
                    'warehouse_signed_at': pending.warehouse_signed_at.isoformat() if pending.warehouse_signed_at else None,
                    'created_at': pending.created_at.isoformat() if pending.created_at else None,
                    'issued_by_info': {
                        'id': issued_by.id if issued_by else None,
                        'username': issued_by.username if issued_by else '',
                        'full_name': issued_by_full_name or (issued_by.username if issued_by else ''),
                        'first_name': issued_by.first_name if issued_by else '',
                        'last_name': issued_by.last_name if issued_by else '',
                        'position': issued_by_position,
                        'base_avatar': issued_by_avatar,
                    },
                    'created_by_info': {
                        'id': pending.created_by.id if pending.created_by else None,
                        'username': pending.created_by.username if pending.created_by else '',
                        'full_name': ' '.join(
                            part for part in [
                                getattr(pending.created_by, 'last_name', ''),
                                getattr(pending.created_by, 'first_name', ''),
                            ] if part
                        ).strip() or (pending.created_by.username if pending.created_by else ''),
                    },
                    'signature_image': signature_image,
                    'warehouse_signature_image': warehouse_signature_image,
                    'verified_image': item.image.url if item.image else None,
                },
                'products': products,
                'timeline': timeline,
            },
            status=status.HTTP_200_OK,
        )


class EmployeeFaceIdExemptionApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _parse_requires_face_id_filter(raw_value):
        value = str(raw_value or '').strip().lower()
        if value in {'true', '1', 'yes'}:
            return True
        if value in {'false', '0', 'no'}:
            return False
        return None

    @staticmethod
    def get(request, *args, **kwargs):
        permission_error = ensure_can_manage_face_id_control(request)
        if permission_error:
            return permission_error

        requires_face_id_filter = EmployeeFaceIdExemptionApiView._parse_requires_face_id_filter(
            request.query_params.get('requires_face_id_checkout')
        )

        if is_employee_service_enabled():
            try:
                payload = list_face_id_exemptions(
                    search=request.query_params.get('search', '').strip() or None,
                    page=request.query_params.get('page'),
                    page_size=request.query_params.get('page_size'),
                    requires_face_id_checkout=requires_face_id_filter,
                )
                if isinstance(payload, dict):
                    employees = [apply_local_face_id_override(employee) for employee in (payload.get('employees') or payload.get('results') or [])]
                    return Response({
                        'count': payload.get('count', 0),
                        'next': payload.get('next'),
                        'previous': payload.get('previous'),
                        'employees': employees,
                    }, status=status.HTTP_200_OK)
                employees = [apply_local_face_id_override(employee) for employee in (payload if isinstance(payload, list) else [])]
                if requires_face_id_filter is not None:
                    employees = [
                        employee for employee in employees
                        if bool(employee.get('requires_face_id_checkout')) is requires_face_id_filter
                    ]
                return Response({'count': len(employees), 'next': None, 'previous': None, 'employees': employees}, status=status.HTTP_200_OK)
            except EmployeeServiceClientError as exc:
                return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({"count": 0, "next": None, "previous": None, "employees": []}, status=status.HTTP_200_OK)

    @staticmethod
    def patch(request, *args, **kwargs):
        permission_error = ensure_can_manage_face_id_control(request)
        if permission_error:
            return permission_error

        employee_slug = kwargs.get('employee_slug')
        employee_id = kwargs.get('employee_id')
        if not employee_slug and not employee_id:
            return Response(
                {"error": "employee_slug или employee_id не передан"},
                status=status.HTTP_400_BAD_REQUEST
            )

        requires_face_id = request.data.get('requires_face_id_checkout')
        if requires_face_id is None:
            return Response(
                {"error": "requires_face_id_checkout не передан"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            employee = None
            target_slug = str(employee_slug or '').strip()
            if target_slug:
                employee = fetch_employee_by_slug_or_404(target_slug)
            elif employee_id:
                employee = fetch_employee_by_external_id_safe(employee_id)
                target_slug = str((employee or {}).get('slug', '')).strip()

            if not employee or not target_slug:
                return Response({"error": "Сотрудник не найден"}, status=status.HTTP_404_NOT_FOUND)

            remote_payload = update_face_id_exemption(target_slug, bool(requires_face_id))
            return Response(remote_payload, status=status.HTTP_200_OK)
        except EmployeeServiceClientError as exc:
            if should_fallback_from_employee_service_error(exc):
                local_payload = update_local_face_id_exemption(employee or {}, bool(requires_face_id))
                if local_payload is not None:
                    return Response(local_payload, status=status.HTTP_200_OK)
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class PendingIssueConfirmApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _save_signature(image_field, signature_data: str, filename_prefix: str, timestamp):
        if not signature_data:
            raise ValueError("Подпись обязательна")

        if signature_data.startswith('data:image'):
            _, base64_data = signature_data.split(',', 1)
        else:
            base64_data = signature_data

        image_data = base64.b64decode(base64_data)
        image_field.save(
            f'{filename_prefix}_{timestamp.strftime("%Y%m%d%H%M%S")}.png',
            ContentFile(image_data),
            save=False,
        )

    @staticmethod
    def post(request, *args, **kwargs):
        pending_id = kwargs.get('pk')
        if not pending_id:
            return Response({"error": "ID not found"}, status=status.HTTP_400_BAD_REQUEST)

        pending = PendingItemIssue.objects.filter(id=pending_id).first()
        if not pending:
            return Response({"error": "Запись не найдена"}, status=status.HTTP_404_NOT_FOUND)

        now = timezone.now()
        if pending.status == PendingItemIssue.STATUS_PENDING and now > pending.expires_at:
            pending.status = PendingItemIssue.STATUS_EXPIRED
            pending.save(update_fields=['status'])

        if pending.status == PendingItemIssue.STATUS_EXPIRED:
            return Response({"error": "Время истекло. Начните заново.", "expired": True}, status=status.HTTP_400_BAD_REQUEST)

        if pending.status == PendingItemIssue.STATUS_CONFIRMED:
            return Response({
                "error": "Уже подтверждено",
                "confirmed": True,
                "item_slug": pending.confirmed_item.slug if pending.confirmed_item else None
            }, status=status.HTTP_400_BAD_REQUEST)

        signature_data = request.data.get('signature')
        if not signature_data:
            return Response({"error": "Подпись обязательна"}, status=status.HTTP_400_BAD_REQUEST)

        if not pending.signature_image:
            try:
                PendingIssueConfirmApiView._save_signature(
                    pending.signature_image,
                    signature_data,
                    f'signature_employee_{pending.employee_service_id}',
                    now,
                )
                pending.employee_signed_at = now
                pending.save(update_fields=['signature_image', 'employee_signed_at'])
            except Exception as e:
                return Response({"error": f"Ошибка сохранения подписи: {str(e)}"}, status=status.HTTP_400_BAD_REQUEST)

            return Response({
                'success': True,
                'step': 'employee_signed',
                'requires_warehouse_signature': True,
                'message': 'Подпись сотрудника сохранена. Требуется подпись кладовщика.',
            }, status=status.HTTP_200_OK)

        role = get_effective_user_role(request.user)
        if role not in [UserRole.ADMIN, UserRole.IT_CENTER, UserRole.WAREHOUSE_STAFF]:
            return Response(
                {"error": "Только администратор, IT Center или складской рабочий может подтверждать выдачу."},
                status=status.HTTP_403_FORBIDDEN,
            )

        if pending.warehouse_signature_image:
            return Response({"error": "Подпись кладовщика уже сохранена"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            PendingIssueConfirmApiView._save_signature(
                pending.warehouse_signature_image,
                signature_data,
                f'signature_warehouse_{pending.employee_service_id}',
                now,
            )
        except Exception as e:
            return Response({"error": f"Ошибка сохранения подписи: {str(e)}"}, status=status.HTTP_400_BAD_REQUEST)

        products = list(PPEProduct.objects.filter(id__in=pending.ppeproduct_ids))
        if not products:
            return Response({"error": "Средства защиты не найдены"}, status=status.HTTP_400_BAD_REQUEST)

        issued_at = now
        item = Item(
            issued_at=issued_at,
            issued_by=pending.created_by,
            addedUser=pending.created_by,
            updatedUser=pending.created_by,
            ppe_sizes=pending.ppe_sizes,
            ppe_quantities=pending.ppe_quantities or {},
        )
        item.set_employee_snapshot(pending.employee_snapshot)

        if pending.verified_image:
            try:
                item.image.save(
                    f'item_{pending.employee_service_id}_{now.strftime("%Y%m%d%H%M%S")}.jpg',
                    pending.verified_image.file,
                    save=False
                )
            except Exception:
                pass

        item._history_user = pending.created_by
        item.save()
        item.ppeproduct.set(products)
        update_change_reason(item, f"Подтверждено с подписью сотрудника {pending.employee}")

        pending.warehouse_signed_at = now
        try:
            pending.generate_qr_code(request.build_absolute_uri(pending.get_qr_frontend_path()))
        except Exception:
            pass

        pending.status = PendingItemIssue.STATUS_CONFIRMED
        pending.confirmed_at = now
        pending.confirmed_item = item
        pending.save(
            update_fields=[
                'warehouse_signature_image',
                'warehouse_signed_at',
                'qr_code_image',
                'status',
                'confirmed_at',
                'confirmed_item',
            ]
        )

        return Response({
            'success': True,
            'step': 'warehouse_signed',
            'item_slug': item.slug,
            'qr_token': str(pending.qr_token),
            'qr_frontend_path': pending.get_qr_frontend_path(),
            'qr_scan_url': request.build_absolute_uri(pending.get_qr_frontend_path()),
            'message': 'Выдача подтверждена',
        }, status=status.HTTP_200_OK)


class PendingIssueDirectConfirmApiView(APIView):
    authentication_classes = [TokenAuthentication]
    permission_classes = [IsAuthenticated]

    @staticmethod
    def post(request, *args, **kwargs):
        pending_id = kwargs.get('pk')
        if not pending_id:
            return Response({"error": "ID not found"}, status=status.HTTP_400_BAD_REQUEST)

        permission_error = ensure_can_modify(request)
        if permission_error:
            return permission_error

        pending = PendingItemIssue.objects.filter(id=pending_id).first()
        if not pending:
            return Response({"error": "Запись не найдена"}, status=status.HTTP_404_NOT_FOUND)

        now = timezone.now()
        if pending.status == PendingItemIssue.STATUS_PENDING and now > pending.expires_at:
            pending.status = PendingItemIssue.STATUS_EXPIRED
            pending.save(update_fields=['status'])

        if pending.status == PendingItemIssue.STATUS_EXPIRED:
            return Response({"error": "Время истекло. Начните заново.", "expired": True}, status=status.HTTP_400_BAD_REQUEST)

        if pending.status == PendingItemIssue.STATUS_CONFIRMED:
            return Response({
                "error": "Уже подтверждено",
                "confirmed": True,
                "item_slug": pending.confirmed_item.slug if pending.confirmed_item else None,
            }, status=status.HTTP_400_BAD_REQUEST)

        products = list(PPEProduct.objects.filter(id__in=pending.ppeproduct_ids))
        if not products:
            return Response({"error": "Средства защиты не найдены"}, status=status.HTTP_400_BAD_REQUEST)

        item = Item(
            issued_at=now,
            issued_by=request.user,
            addedUser=request.user,
            updatedUser=request.user,
            ppe_sizes=pending.ppe_sizes,
            ppe_quantities=pending.ppe_quantities or {},
        )
        item.set_employee_snapshot(pending.employee_snapshot)

        if pending.verified_image:
            try:
                item.image.save(
                    f'item_{pending.employee_service_id}_{now.strftime("%Y%m%d%H%M%S")}.jpg',
                    pending.verified_image.file,
                    save=False,
                )
            except Exception:
                pass

        item._history_user = request.user
        item.save()
        item.ppeproduct.set(products)
        update_change_reason(item, f"Подтверждено без подписи {pending.employee}")

        pending.employee_signed_at = now
        pending.warehouse_signed_at = now
        try:
            pending.generate_qr_code(request.build_absolute_uri(pending.get_qr_frontend_path()))
        except Exception:
            pass

        pending.status = PendingItemIssue.STATUS_CONFIRMED
        pending.confirmed_at = now
        pending.confirmed_item = item
        pending.save(
            update_fields=[
                'employee_signed_at',
                'warehouse_signed_at',
                'qr_code_image',
                'status',
                'confirmed_at',
                'confirmed_item',
            ]
        )

        return Response({
            'success': True,
            'step': 'direct_confirmed',
            'item_slug': item.slug,
            'qr_token': str(pending.qr_token),
            'qr_frontend_path': pending.get_qr_frontend_path(),
            'qr_scan_url': request.build_absolute_uri(pending.get_qr_frontend_path()),
            'message': 'Выдача подтверждена',
        }, status=status.HTTP_200_OK)













        

