// Roles are an admin-editable catalogue on the server (users.Role), so this is
// a role *code*, not a closed set. The built-in codes below are still named
// explicitly because a few screens compare against them directly.
export type NormalizedRole = string;

export const BUILTIN_ROLES = ['admin', 'it_center', 'warehouse_manager', 'warehouse_staff', 'tb_manager', 'user'] as const;

export type PageAccess = {
  dashboard: boolean;
  ppe_arrival: boolean;
  statistics: boolean;
  settings: boolean;
};

export type FeatureAccess = {
  dashboard_due_cards: boolean;
  dashboard_exam_cards: boolean;
  dashboard_export_excel: boolean;
  dashboard_delete_employee: boolean;
  employee_ppe_tab: boolean;
  face_id_control: boolean;
  ppe_arrival_intake: boolean;
  modify_data: boolean;
  manage_employees: boolean;
  manage_ppe_norms: boolean;
  manage_exam_norms: boolean;
  manage_ppe_products: boolean;
  add_issue_history: boolean;
  manage_employee_photo: boolean;
  daily_ppe_issued: boolean;
  base_image_logs: boolean;
};

const PAGE_ACCESS_STORAGE_KEY = 'page_access';
const FEATURE_ACCESS_STORAGE_KEY = 'feature_access';

// Legacy aliases: older clients stored the Russian label instead of the code.
const ROLE_ALIASES: Record<string, string> = {
  'админ': 'admin',
  'it-center': 'it_center',
  'it center': 'it_center',
  'складской менеджер': 'warehouse_manager',
  'складской рабочий': 'warehouse_staff',
  'тб менеджер': 'tb_manager',
};

export const normalizeRole = (rawRole: string | null): NormalizedRole => {
  const value = String(rawRole || '').trim().toLowerCase();
  if (!value) return 'user';
  // Anything else is passed through as-is: it may be a role an admin created at
  // runtime, and collapsing it to 'user' would silently drop its permissions.
  return ROLE_ALIASES[value] || value;
};

// Mirrors users/models.py: a baseline every role starts from, plus per-role
// deltas for the built-ins. A role created at runtime gets the baseline until
// the server says otherwise, so an unknown code is never more permissive.
const DEFAULT_PAGE_ACCESS: PageAccess = {
  dashboard: true,
  ppe_arrival: false,
  statistics: false,
  settings: false,
};

const DEFAULT_FEATURE_ACCESS: FeatureAccess = {
  dashboard_due_cards: true,
  dashboard_exam_cards: false,
  dashboard_export_excel: true,
  dashboard_delete_employee: false,
  employee_ppe_tab: true,
  face_id_control: false,
  ppe_arrival_intake: false,
  modify_data: false,
  manage_employees: false,
  manage_ppe_norms: false,
  manage_exam_norms: false,
  manage_ppe_products: false,
  add_issue_history: false,
  manage_employee_photo: false,
  daily_ppe_issued: false,
  base_image_logs: false,
};

const BUILTIN_PAGE_ACCESS_OVERRIDES: Record<string, Partial<PageAccess>> = {
  admin: { ppe_arrival: true, statistics: true, settings: true },
  it_center: { ppe_arrival: true, statistics: true, settings: true },
  warehouse_manager: { ppe_arrival: true, statistics: true, settings: true },
  warehouse_staff: { ppe_arrival: true, statistics: true, settings: true },
  tb_manager: { settings: true },
};

const ALL_FEATURES_ENABLED = Object.keys(DEFAULT_FEATURE_ACCESS).reduce(
  (accumulator, key) => ({ ...accumulator, [key]: true }),
  {} as FeatureAccess,
);

const BUILTIN_FEATURE_ACCESS_OVERRIDES: Record<string, Partial<FeatureAccess>> = {
  admin: ALL_FEATURES_ENABLED,
  it_center: {
    dashboard_delete_employee: true,
    ppe_arrival_intake: true,
    modify_data: true,
    manage_employees: true,
  },
  warehouse_manager: {
    dashboard_exam_cards: true,
    face_id_control: true,
    manage_exam_norms: true,
    daily_ppe_issued: true,
    base_image_logs: true,
  },
  warehouse_staff: {
    ppe_arrival_intake: true,
    modify_data: true,
    manage_ppe_norms: true,
    add_issue_history: true,
    manage_employee_photo: true,
    daily_ppe_issued: true,
    base_image_logs: true,
  },
  tb_manager: {
    dashboard_due_cards: false,
    dashboard_exam_cards: true,
    manage_exam_norms: true,
  },
};

export const getDefaultPageAccess = (role: NormalizedRole): PageAccess => ({
  ...DEFAULT_PAGE_ACCESS,
  ...(BUILTIN_PAGE_ACCESS_OVERRIDES[role] || {}),
});

export const getDefaultFeatureAccess = (role: NormalizedRole): FeatureAccess => ({
  ...DEFAULT_FEATURE_ACCESS,
  ...(BUILTIN_FEATURE_ACCESS_OVERRIDES[role] || {}),
});

const mergeBooleanFlags = <T extends Record<string, boolean>>(raw: any, defaults: T): T => {
  if (!raw || typeof raw !== 'object') {
    return defaults;
  }

  return (Object.keys(defaults) as Array<keyof T>).reduce((accumulator, key) => {
    const value = raw[key as string];
    accumulator[key] = (typeof value === 'boolean' ? value : defaults[key]) as T[keyof T];
    return accumulator;
  }, {} as T);
};

export const normalizePageAccess = (rawPageAccess: any, role: NormalizedRole): PageAccess =>
  mergeBooleanFlags(rawPageAccess, getDefaultPageAccess(role));

export const normalizeFeatureAccess = (rawFeatureAccess: any, role: NormalizedRole): FeatureAccess =>
  mergeBooleanFlags(rawFeatureAccess, getDefaultFeatureAccess(role));

export const getStoredPageAccess = (role?: NormalizedRole): PageAccess => {
  const resolvedRole = role || normalizeRole(localStorage.getItem('role'));
  const defaults = getDefaultPageAccess(resolvedRole);
  const rawValue = localStorage.getItem(PAGE_ACCESS_STORAGE_KEY);

  if (!rawValue) {
    return defaults;
  }

  try {
    return normalizePageAccess(JSON.parse(rawValue), resolvedRole);
  } catch {
    return defaults;
  }
};

export const storePageAccess = (pageAccess: PageAccess) => {
  localStorage.setItem(PAGE_ACCESS_STORAGE_KEY, JSON.stringify(pageAccess));
};

export const getStoredFeatureAccess = (role?: NormalizedRole): FeatureAccess => {
  const resolvedRole = role || normalizeRole(localStorage.getItem('role'));
  const defaults = getDefaultFeatureAccess(resolvedRole);
  const rawValue = localStorage.getItem(FEATURE_ACCESS_STORAGE_KEY);

  if (!rawValue) {
    return defaults;
  }

  try {
    return normalizeFeatureAccess(JSON.parse(rawValue), resolvedRole);
  } catch {
    return defaults;
  }
};

export const storeFeatureAccess = (featureAccess: FeatureAccess) => {
  localStorage.setItem(FEATURE_ACCESS_STORAGE_KEY, JSON.stringify(featureAccess));
};

export const clearStoredPageAccess = () => {
  localStorage.removeItem(PAGE_ACCESS_STORAGE_KEY);
  localStorage.removeItem(FEATURE_ACCESS_STORAGE_KEY);
};

export const getFirstAccessibleRoute = (pageAccess: PageAccess) => {
  if (pageAccess.dashboard) return '/';
  if (pageAccess.ppe_arrival) return '/ppe-arrival';
  if (pageAccess.statistics) return '/statistics';
  if (pageAccess.settings) return '/nastroyka';
  return null;
};