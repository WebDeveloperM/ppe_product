import Breadcrumb from '../../components/Breadcrumbs/Breadcrumb';
import { FormEvent, useEffect, useMemo, useState } from 'react';
import { toast } from 'react-toastify';
import { useNavigate } from 'react-router-dom';
import { Button, Modal } from 'flowbite-react';
import { FiAlertTriangle } from 'react-icons/fi';
import axioss from '../../api/axios';
import { normalizeRole } from '../../utils/pageAccess';

const EXAM_RULE_MODAL_THEME = {
  root: {
    sizes: {
      '4xl': 'w-[70vw] max-w-[70vw]',
    },
  },
  content: {
    inner: 'relative flex h-[90vh] max-h-[90vh] flex-col rounded-lg bg-white shadow dark:bg-gray-700',
  },
};

type PositionOption = {
  selection_key: string;
  position_name: string;
  position_key: string;
  employee_count: number;
  department_id: number | null;
  department_name: string;
  section_id: number | null;
  section_name: string;
};

type PositionExamRule = {
  id: number;
  department_service_id: number | null;
  department_name: string;
  section_service_id: number | null;
  section_name: string;
  position_name: string;
  interval_months: number;
  updatedAt: string;
};

const getBackendError = (error: any, fallback: string) => {
  const data = error?.response?.data;
  if (!data) return fallback;
  if (typeof data?.error === 'string' && data.error.trim()) return data.error;
  if (typeof data?.detail === 'string' && data.detail.trim()) return data.detail;
  const firstField = Object.values(data)[0];
  if (Array.isArray(firstField) && firstField.length) {
    return String(firstField[0]);
  }
  return fallback;
};

const PositionExamRulePage = () => {
  const navigate = useNavigate();
  const role = useMemo(() => normalizeRole(localStorage.getItem('role')), []);
  const canManage = role === 'admin' || role === 'tb_manager' || role === 'warehouse_manager';

  const [loading, setLoading] = useState(true);
  const [positions, setPositions] = useState<PositionOption[]>([]);
  const [rules, setRules] = useState<PositionExamRule[]>([]);
  const [departmentSearch, setDepartmentSearch] = useState('');
  const [sectionSearch, setSectionSearch] = useState('');
  const [positionSearch, setPositionSearch] = useState('');

  const [isModalOpen, setIsModalOpen] = useState(false);
  const [editingRule, setEditingRule] = useState<PositionExamRule | null>(null);
  const [selectedPositionKeys, setSelectedPositionKeys] = useState<string[]>([]);
  const [modalPositionSearch, setModalPositionSearch] = useState('');
  const [intervalMonths, setIntervalMonths] = useState('');
  const [ruleToDelete, setRuleToDelete] = useState<PositionExamRule | null>(null);
  const [deleteLoading, setDeleteLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  const loadData = () => {
    if (!canManage) {
      setLoading(false);
      return;
    }
    setLoading(true);
    Promise.all([
      axioss.get('/settings/employee-positions/'),
      axioss.get('/settings/position-exam-rules/'),
    ])
      .then(([positionsRes, rulesRes]) => {
        setPositions(positionsRes.data || []);
        setRules(rulesRes.data || []);
      })
      .catch((error) => toast.error(getBackendError(error, 'Не удалось загрузить данные')))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    loadData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const filteredRules = useMemo(() => {
    const normalizedDepartmentSearch = departmentSearch.trim().toLowerCase();
    const normalizedSectionSearch = sectionSearch.trim().toLowerCase();
    const normalizedPositionSearch = positionSearch.trim().toLowerCase();

    return rules
      .filter((rule) => {
        const matchesDepartment = !normalizedDepartmentSearch
          || rule.department_name.toLowerCase().includes(normalizedDepartmentSearch);
        const matchesSection = !normalizedSectionSearch
          || rule.section_name.toLowerCase().includes(normalizedSectionSearch);
        const matchesPosition = !normalizedPositionSearch
          || rule.position_name.toLowerCase().includes(normalizedPositionSearch);
        return matchesDepartment && matchesSection && matchesPosition;
      })
      .sort((left, right) => {
        const departmentCompare = left.department_name.localeCompare(right.department_name, 'ru', { numeric: true });
        if (departmentCompare !== 0) return departmentCompare;
        const sectionCompare = left.section_name.localeCompare(right.section_name, 'ru', { numeric: true });
        if (sectionCompare !== 0) return sectionCompare;
        return left.position_name.localeCompare(right.position_name, 'ru');
      });
  }, [rules, departmentSearch, sectionSearch, positionSearch]);

  const isPositionOccupied = (position: PositionOption) => {
    return rules.some((rule) => (
      (rule.department_service_id ?? null) === (position.department_id ?? null)
      && (rule.section_service_id ?? null) === (position.section_id ?? null)
      && rule.position_name.trim().toLowerCase() === position.position_name.trim().toLowerCase()
      && (editingRule === null || editingRule.id !== rule.id)
    ));
  };

  const selectablePositions = useMemo(
    () => positions
      .filter((position) => !isPositionOccupied(position))
      .sort((left, right) => {
        const departmentCompare = (left.department_name || '').localeCompare(right.department_name || '', 'ru', { numeric: true });
        if (departmentCompare !== 0) return departmentCompare;
        const sectionCompare = (left.section_name || '').localeCompare(right.section_name || '', 'ru', { numeric: true });
        if (sectionCompare !== 0) return sectionCompare;
        return left.position_name.localeCompare(right.position_name, 'ru');
      }),
    [positions, rules, editingRule],
  );

  const departmentTree = useMemo(() => {
    const grouped = new Map<string, { id: number | null; name: string; positions: PositionOption[] }>();

    selectablePositions.forEach((position) => {
      const key = `${position.department_id ?? 'none'}:${position.department_name}`;
      const existing = grouped.get(key);
      if (existing) {
        existing.positions.push(position);
        return;
      }
      grouped.set(key, {
        id: position.department_id,
        name: position.department_name || 'Без цеха',
        positions: [position],
      });
    });

    return Array.from(grouped.values())
      .map((department) => ({
        ...department,
        positions: [...department.positions].sort((left, right) => left.position_name.localeCompare(right.position_name, 'ru')),
      }))
      .sort((left, right) => left.name.localeCompare(right.name, 'ru', { numeric: true }));
  }, [selectablePositions]);

  const filteredDepartmentTree = useMemo(() => {
    const normalizedSearch = modalPositionSearch.trim().toLowerCase();
    if (!normalizedSearch) return departmentTree;

    return departmentTree
      .map((department) => ({
        ...department,
        positions: department.positions.filter((position) => (
          position.position_name.toLowerCase().includes(normalizedSearch)
          || department.name.toLowerCase().includes(normalizedSearch)
          || (position.section_name || '').toLowerCase().includes(normalizedSearch)
        )),
      }))
      .filter((department) => department.positions.length > 0);
  }, [departmentTree, modalPositionSearch]);

  const isDepartmentChecked = (department: { positions: PositionOption[] }) => (
    department.positions.length > 0
    && department.positions.every((position) => selectedPositionKeys.includes(position.selection_key))
  );

  const isDepartmentIndeterminate = (department: { positions: PositionOption[] }) => {
    const selectedCount = department.positions.filter((position) => selectedPositionKeys.includes(position.selection_key)).length;
    return selectedCount > 0 && selectedCount < department.positions.length;
  };

  const toggleDepartmentPositions = (department: { positions: PositionOption[] }) => {
    const departmentKeys = department.positions.map((position) => position.selection_key);
    setSelectedPositionKeys((prev) => {
      const current = new Set(prev);
      const shouldClear = departmentKeys.every((key) => current.has(key));
      if (shouldClear) {
        departmentKeys.forEach((key) => current.delete(key));
      } else {
        departmentKeys.forEach((key) => current.add(key));
      }
      return Array.from(current);
    });
  };

  const selectedPosition = useMemo(
    () => positions.find((position) => position.selection_key === selectedPositionKeys[0]) || null,
    [positions, selectedPositionKeys],
  );

  const openAddModal = () => {
    setEditingRule(null);
    setSelectedPositionKeys([]);
    setModalPositionSearch('');
    setIntervalMonths('');
    setIsModalOpen(true);
  };

  const openEditModal = (rule: PositionExamRule) => {
    const matchedPosition = positions.find(
      (position) => (position.department_id ?? null) === (rule.department_service_id ?? null)
        && (position.section_id ?? null) === (rule.section_service_id ?? null)
        && position.position_name.trim().toLowerCase() === rule.position_name.trim().toLowerCase(),
    );
    setEditingRule(rule);
    setSelectedPositionKeys(matchedPosition ? [matchedPosition.selection_key] : []);
    setModalPositionSearch('');
    setIntervalMonths(String(rule.interval_months));
    setIsModalOpen(true);
  };

  const closeModal = () => {
    setIsModalOpen(false);
    setEditingRule(null);
    setSelectedPositionKeys([]);
    setModalPositionSearch('');
    setIntervalMonths('');
  };

  const togglePosition = (selectionKey: string) => {
    if (editingRule) {
      setSelectedPositionKeys((prev) => (prev.includes(selectionKey) ? [] : [selectionKey]));
      return;
    }
    setSelectedPositionKeys((prev) => (
      prev.includes(selectionKey)
        ? prev.filter((key) => key !== selectionKey)
        : [...prev, selectionKey]
    ));
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();

    const parsedInterval = Number(String(intervalMonths).trim());
    if (!Number.isFinite(parsedInterval) || parsedInterval < 0) {
      toast.warning('Укажите корректный период (в месяцах)');
      return;
    }

    setSaving(true);
    try {
      if (editingRule) {
        if (!selectedPosition) {
          toast.warning('Выберите должность');
          setSaving(false);
          return;
        }

        await axioss.put(`/settings/position-exam-rules/${editingRule.id}/`, {
          department_service_id: selectedPosition.department_id,
          department_name: selectedPosition.department_name,
          section_service_id: selectedPosition.section_id,
          section_name: selectedPosition.section_name,
          position_name: selectedPosition.position_name,
          interval_months: parsedInterval,
        });
        toast.success('Норма обновлена');
      } else {
        const selectedPositions = positions.filter((position) => selectedPositionKeys.includes(position.selection_key));
        if (selectedPositions.length === 0) {
          toast.warning('Выберите хотя бы одну должность');
          setSaving(false);
          return;
        }

        await Promise.all(selectedPositions.map((position) => axioss.post('/settings/position-exam-rules/', {
          department_service_id: position.department_id,
          department_name: position.department_name,
          section_service_id: position.section_id,
          section_name: position.section_name,
          position_name: position.position_name,
          interval_months: parsedInterval,
        })));
        toast.success('Норма добавлена');
      }

      closeModal();
      loadData();
    } catch (error) {
      toast.error(getBackendError(error, 'Не удалось сохранить норму'));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!ruleToDelete) return;
    setDeleteLoading(true);
    try {
      await axioss.delete(`/settings/position-exam-rules/${ruleToDelete.id}/`);
      toast.success('Норма удалена');
      setRuleToDelete(null);
      loadData();
    } catch (error) {
      toast.error(getBackendError(error, 'Не удалось удалить норму'));
    } finally {
      setDeleteLoading(false);
    }
  };

  if (!canManage) {
    return (
      <>
        <Breadcrumb pageName="Нормы экзамена по должностям" />
        <div className="rounded-sm border border-stroke bg-white p-6 dark:border-strokedark dark:bg-boxdark">
          У вас нет доступа к этой странице.
        </div>
      </>
    );
  }

  return (
    <>
      <Breadcrumb pageName="Нормы экзамена по должностям" />

      <div className="rounded-sm border border-stroke bg-white p-6 dark:border-strokedark dark:bg-boxdark">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <button
            type="button"
            onClick={() => navigate('/nastroyka')}
            className="rounded border border-stroke px-4 py-2 text-sm text-black hover:bg-gray-100 dark:border-strokedark dark:text-white dark:hover:bg-gray-700"
          >
            ← Назад
          </button>
          <Button onClick={openAddModal}>+ Добавить</Button>
        </div>

        <div className="mb-4 grid gap-3 md:grid-cols-3">
          <input
            type="text"
            value={departmentSearch}
            onChange={(event) => setDepartmentSearch(event.target.value)}
            placeholder="Поиск по цеху"
            className="w-full rounded border border-stroke bg-transparent px-3 py-2 dark:border-strokedark dark:bg-transparent"
          />
          <input
            type="text"
            value={sectionSearch}
            onChange={(event) => setSectionSearch(event.target.value)}
            placeholder="Поиск по отделу"
            className="w-full rounded border border-stroke bg-transparent px-3 py-2 dark:border-strokedark dark:bg-transparent"
          />
          <input
            type="text"
            value={positionSearch}
            onChange={(event) => setPositionSearch(event.target.value)}
            placeholder="Поиск по должности"
            className="w-full rounded border border-stroke bg-transparent px-3 py-2 dark:border-strokedark dark:bg-transparent"
          />
        </div>

        {loading ? (
          <div>Загрузка...</div>
        ) : filteredRules.length === 0 ? (
          <p className="text-black dark:text-white">Норм пока нет</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full table-auto">
              <thead>
                <tr className="border-b border-stroke text-left dark:border-strokedark">
                  <th className="py-2 pr-4">Цех</th>
                  <th className="py-2 pr-4">Отдел</th>
                  <th className="py-2 pr-4">Должность</th>
                  <th className="py-2 pr-4">Период сдачи экзамена (мес.)</th>
                  <th className="py-2 pr-4">Действия</th>
                </tr>
              </thead>
              <tbody>
                {filteredRules.map((rule) => (
                  <tr key={rule.id} className="border-b border-stroke dark:border-strokedark">
                    <td className="py-2 pr-4 text-black dark:text-white">{rule.department_name || 'Без цеха'}</td>
                    <td className="py-2 pr-4 text-black dark:text-white">{rule.section_name || 'Без отдела'}</td>
                    <td className="py-2 pr-4 text-black dark:text-white">{rule.position_name}</td>
                    <td className="py-2 pr-4 text-black dark:text-white">{rule.interval_months}</td>
                    <td className="py-2 pr-4">
                      <div className="flex gap-3">
                        <button type="button" onClick={() => openEditModal(rule)} className="text-primary hover:underline">
                          Изменить
                        </button>
                        <button type="button" onClick={() => setRuleToDelete(rule)} className="text-meta-1 hover:underline">
                          Удалить
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <Modal show={isModalOpen} onClose={closeModal} size="4xl" theme={EXAM_RULE_MODAL_THEME} className="z-[99999]">
        <Modal.Header>{editingRule ? 'Изменить норму экзамена' : 'Добавить норму экзамена'}</Modal.Header>
        <Modal.Body className="flex-1 overflow-y-auto">
          <form id="position-exam-rule-form" onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="mb-2 block text-black dark:text-white">
                Цех / Отдел / Должность
                {editingRule
                  ? (selectedPosition && ` (выбрано: ${selectedPosition.section_name ? `${selectedPosition.position_name} | ${selectedPosition.section_name}` : selectedPosition.position_name})`)
                  : (selectedPositionKeys.length > 0 && ` (выбрано: ${selectedPositionKeys.length})`)}
              </label>
              <input
                type="text"
                value={modalPositionSearch}
                onChange={(event) => setModalPositionSearch(event.target.value)}
                placeholder="Поиск по цеху, отделу или должности"
                className="mb-2 w-full rounded border border-stroke bg-transparent px-3 py-2 dark:border-strokedark dark:bg-transparent"
              />
              <div className="max-h-[60vh] space-y-2 overflow-y-auto rounded border border-stroke p-2 dark:border-strokedark">
                {filteredDepartmentTree.length === 0 ? (
                  <div className="p-3 text-sm text-slate-500">Должности не найдены</div>
                ) : (
                  filteredDepartmentTree.map((department) => (
                    <div key={`${department.id ?? 'none'}:${department.name}`} className="rounded border border-stroke/70 p-2 dark:border-strokedark/70">
                      <label className="flex items-start gap-2 text-sm font-semibold text-black dark:text-white">
                        {!editingRule && (
                          <input
                            type="checkbox"
                            checked={isDepartmentChecked(department)}
                            ref={(input) => {
                              if (input) {
                                input.indeterminate = isDepartmentIndeterminate(department);
                              }
                            }}
                            onChange={() => toggleDepartmentPositions(department)}
                            className="mt-1"
                          />
                        )}
                        <span>{department.name}</span>
                      </label>

                      <div className="mt-2 space-y-1 pl-6">
                        {department.positions.map((position) => (
                          <label
                            key={position.selection_key}
                            className="flex cursor-pointer items-start gap-2 py-1 text-sm text-black dark:text-white"
                          >
                            <input
                              type={editingRule ? 'radio' : 'checkbox'}
                              name={editingRule ? 'edit-position' : undefined}
                              checked={selectedPositionKeys.includes(position.selection_key)}
                              onChange={() => togglePosition(position.selection_key)}
                              className="mt-1"
                            />
                            <span>
                              {position.section_name
                                ? `${position.position_name} | ${position.section_name}`
                                : position.position_name}
                            </span>
                          </label>
                        ))}
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>
            <div>
              <label className="mb-2 block text-black dark:text-white">Период сдачи экзамена (мес.)</label>
              <input
                type="number"
                min={0}
                value={intervalMonths}
                onChange={(event) => setIntervalMonths(event.target.value)}
                className="w-full rounded border border-stroke bg-transparent px-3 py-2 dark:border-strokedark dark:bg-transparent"
              />
            </div>
          </form>
        </Modal.Body>
        <Modal.Footer>
          <Button color="gray" onClick={closeModal}>Отмена</Button>
          <Button type="submit" form="position-exam-rule-form" disabled={saving}>
            {saving ? 'Сохранение...' : 'Сохранить'}
          </Button>
        </Modal.Footer>
      </Modal>

      <Modal show={ruleToDelete !== null} onClose={() => setRuleToDelete(null)} className="z-[99999]">
        <Modal.Header>Удалить норму</Modal.Header>
        <Modal.Body>
          <div className="flex items-start gap-3">
            <FiAlertTriangle className="mt-1 text-2xl text-meta-1" />
            <p>
              Удалить норму экзамена для должности «{ruleToDelete?.position_name}»
              {ruleToDelete?.department_name ? ` (${ruleToDelete.department_name}${ruleToDelete?.section_name ? ` / ${ruleToDelete.section_name}` : ''})` : ''}?
            </p>
          </div>
        </Modal.Body>
        <Modal.Footer>
          <Button color="gray" onClick={() => setRuleToDelete(null)}>Отмена</Button>
          <Button color="failure" onClick={handleDelete} disabled={deleteLoading}>
            {deleteLoading ? 'Удаление...' : 'Удалить'}
          </Button>
        </Modal.Footer>
      </Modal>
    </>
  );
};

export default PositionExamRulePage;
