import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { toast } from 'react-toastify';
import axioss from '../../api/axios';
import { BASE_URL } from '../../utils/urls';

type NormRow = {
  id: number;
  name: string;
  type_product: string | null;
  target_gender: string | null;
  default_renewal_months: number;
  is_allowed: boolean;
  renewal_months: number;
  has_custom_rule: boolean;
};

type DraftRow = {
  is_allowed: boolean;
  renewal_months: string;
};

const PpeNormsTab = () => {
  const { slug } = useParams();

  const [loading, setLoading] = useState(true);
  const [canEdit, setCanEdit] = useState(false);
  const [rows, setRows] = useState<NormRow[]>([]);
  const [drafts, setDrafts] = useState<Record<number, DraftRow>>({});
  const [savingId, setSavingId] = useState<number | null>(null);

  const loadNorms = () => {
    if (!slug) return;
    setLoading(true);

    axioss
      .get(`${BASE_URL}/item-view/${slug}/ppe-norms/`)
      .then((response) => {
        const results: NormRow[] = response.data?.results || [];
        setRows(results);
        setCanEdit(Boolean(response.data?.can_edit));
        setDrafts(
          Object.fromEntries(
            results.map((row) => [row.id, { is_allowed: row.is_allowed, renewal_months: String(row.renewal_months) }]),
          ),
        );
      })
      .catch(() => toast.error('Не удалось загрузить нормы выдачи'))
      .finally(() => setLoading(false));
  };

  useEffect(loadNorms, [slug]);

  const isDirty = (row: NormRow) => {
    const draft = drafts[row.id];
    if (!draft) return false;
    return draft.is_allowed !== row.is_allowed || Number(draft.renewal_months || 0) !== row.renewal_months;
  };

  const updateDraft = (productId: number, patch: Partial<DraftRow>) => {
    setDrafts((prev) => ({
      ...prev,
      [productId]: { ...prev[productId], ...patch },
    }));
  };

  const handleSave = async (row: NormRow) => {
    if (!slug) return;
    const draft = drafts[row.id];
    if (!draft) return;

    const renewalMonths = Number(draft.renewal_months);
    if (!Number.isFinite(renewalMonths) || renewalMonths < 0) {
      toast.error('Срок выдачи должен быть неотрицательным числом');
      return;
    }

    setSavingId(row.id);
    try {
      const response = await axioss.put(`${BASE_URL}/item-view/${slug}/ppe-norms/${row.id}/`, {
        is_allowed: draft.is_allowed,
        renewal_months: renewalMonths,
      });

      const updated: NormRow = response.data;
      setRows((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      setDrafts((prev) => ({
        ...prev,
        [updated.id]: { is_allowed: updated.is_allowed, renewal_months: String(updated.renewal_months) },
      }));
      toast.success('Норма выдачи обновлена');
    } catch (err: any) {
      toast.error(err?.response?.data?.error || 'Не удалось сохранить норму выдачи');
    } finally {
      setSavingId(null);
    }
  };

  if (loading) {
    return <div className="p-5">Загрузка...</div>;
  }

  return (
    <div className="p-5">
      {!canEdit && (
        <div className="mb-4 rounded border border-dashed border-stroke px-4 py-3 text-sm text-slate-500 dark:border-strokedark dark:text-slate-300">
          У вас нет прав на изменение норм выдачи. Доступен только просмотр.
        </div>
      )}

      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-stroke text-left dark:border-strokedark">
              <th className="px-4 py-3 w-16">№</th>
              <th className="px-4 py-3">Наименование СИЗ</th>
              <th className="px-4 py-3">Ед. изм.</th>
              <th className="px-4 py-3">Разрешено</th>
              <th className="px-4 py-3">Срок выдачи (мес.)</th>
              {canEdit && <th className="px-4 py-3" />}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => {
              const draft = drafts[row.id] || { is_allowed: row.is_allowed, renewal_months: String(row.renewal_months) };
              const dirty = isDirty(row);
              return (
                <tr
                  key={row.id}
                  className={`border-b border-stroke dark:border-strokedark ${index % 2 === 0 ? 'bg-white dark:bg-boxdark' : 'bg-slate-50/40 dark:bg-boxdark-2'}`}
                >
                  <td className="px-4 py-3">{index + 1}</td>
                  <td className="px-4 py-3">{row.name}</td>
                  <td className="px-4 py-3">{row.type_product || '-'}</td>
                  <td className="px-4 py-3">
                    <input
                      type="checkbox"
                      checked={draft.is_allowed}
                      disabled={!canEdit}
                      onChange={(event) => updateDraft(row.id, { is_allowed: event.target.checked })}
                    />
                  </td>
                  <td className="px-4 py-3">
                    <input
                      type="number"
                      min={0}
                      value={draft.renewal_months}
                      disabled={!canEdit}
                      onChange={(event) => updateDraft(row.id, { renewal_months: event.target.value })}
                      className="w-24 rounded-md border-stroke bg-transparent px-2 py-1 text-black outline-none transition focus:border-primary disabled:cursor-default disabled:bg-whiter dark:border-form-strokedark dark:bg-form-input dark:text-white"
                    />
                  </td>
                  {canEdit && (
                    <td className="px-4 py-3">
                      <button
                        type="button"
                        onClick={() => handleSave(row)}
                        disabled={!dirty || savingId === row.id}
                        className="rounded bg-primary px-3 py-1.5 text-xs font-medium text-white hover:bg-opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {savingId === row.id ? 'Сохранение...' : 'Сохранить'}
                      </button>
                    </td>
                  )}
                </tr>
              );
            })}
            {rows.length === 0 && (
              <tr>
                <td colSpan={canEdit ? 6 : 5} className="px-4 py-8 text-center text-gray-500">
                  Для данной должности нет доступных СИЗ.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export default PpeNormsTab;
