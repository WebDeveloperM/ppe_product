import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { toast } from 'react-toastify';
import axioss from '../../api/axios';
import { BASE_URL } from '../../utils/urls';
import { normalizeRole } from '../../utils/pageAccess';

type ExamRecord = {
  id: number;
  exam_date: string;
  next_exam_date: string | null;
  result: 'passed' | 'failed';
  created_by_username: string | null;
  created_at: string;
};

const EDIT_ROLES = ['admin', 'tb_manager', 'warehouse_manager'];

const RESULT_LABELS: Record<string, string> = {
  passed: 'Сдал',
  failed: 'Не сдал',
};

const formatDate = (value?: string | null) => {
  if (!value) return '-';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const day = String(date.getDate()).padStart(2, '0');
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const year = date.getFullYear();
  return `${day}.${month}.${year}`;
};

const addMonthsToDateString = (dateStr: string, months: number) => {
  const date = new Date(dateStr);
  if (Number.isNaN(date.getTime())) return '';
  date.setMonth(date.getMonth() + months);
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
};

const inputClassName =
  'w-full rounded-md border-stroke bg-transparent py-2 px-3 text-black outline-none transition focus:border-primary active:border-primary dark:border-form-strokedark dark:bg-form-input dark:text-white dark:focus:border-primary';

const ExamDate = () => {
  const { slug } = useParams();
  const role = normalizeRole(localStorage.getItem('role'));
  const canEdit = EDIT_ROLES.includes(role);

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [records, setRecords] = useState<ExamRecord[]>([]);
  const [examIntervalMonths, setExamIntervalMonths] = useState<number | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);

  const [examDate, setExamDate] = useState('');
  const [nextExamDate, setNextExamDate] = useState('');
  const [result, setResult] = useState<'passed' | 'failed'>('passed');

  const loadRecords = () => {
    if (!slug) return;
    axioss
      .get(`${BASE_URL}/item-view/${slug}/exam-records/`)
      .then((response) => {
        setRecords(response.data?.results || []);
        setExamIntervalMonths(
          typeof response.data?.exam_interval_months === 'number' ? response.data.exam_interval_months : null,
        );
      })
      .catch(() => toast.error('Не удалось загрузить записи экзаменов'))
      .finally(() => setLoading(false));
  };

  const handleExamDateChange = (value: string) => {
    setExamDate(value);
    if (value && examIntervalMonths !== null) {
      setNextExamDate(addMonthsToDateString(value, examIntervalMonths));
    }
  };

  useEffect(() => {
    loadRecords();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slug]);

  const resetForm = () => {
    setEditingId(null);
    setExamDate('');
    setNextExamDate('');
    setResult('passed');
  };

  const startEdit = (record: ExamRecord) => {
    setEditingId(record.id);
    setExamDate(record.exam_date);
    setNextExamDate(record.next_exam_date || '');
    setResult(record.result);
  };

  const handleSubmit = async () => {
    if (!slug || !examDate) {
      toast.error('Укажите дату экзамена');
      return;
    }

    setSaving(true);
    const payload = {
      exam_date: examDate,
      next_exam_date: nextExamDate || null,
      result,
    };

    try {
      if (editingId) {
        await axioss.put(`${BASE_URL}/item-view/${slug}/exam-records/${editingId}/`, payload);
        toast.success('Запись обновлена');
      } else {
        await axioss.post(`${BASE_URL}/item-view/${slug}/exam-records/`, payload);
        toast.success('Запись добавлена');
      }
      resetForm();
      loadRecords();
    } catch (err: any) {
      toast.error(err?.response?.data?.error || 'Не удалось сохранить запись');
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (id: number) => {
    if (!slug) return;
    try {
      await axioss.delete(`${BASE_URL}/item-view/${slug}/exam-records/${id}/`);
      toast.success('Запись удалена');
      if (editingId === id) resetForm();
      loadRecords();
    } catch (err: any) {
      toast.error(err?.response?.data?.error || 'Не удалось удалить запись');
    }
  };

  if (loading) {
    return <div className="p-5">Загрузка...</div>;
  }

  return (
    <div className="p-5">
      {canEdit && (
        <div className="mb-6 grid gap-4 sm:grid-cols-12">
          <div className="col-span-3">
            <label className="mb-2 block text-black dark:text-white">Дата экзамена</label>
            <input
              type="date"
              value={examDate}
              onChange={(event) => handleExamDateChange(event.target.value)}
              className={inputClassName}
            />
          </div>
          <div className="col-span-3">
            <label className="mb-2 block text-black dark:text-white">
              Следующий экзамен
              {examIntervalMonths !== null && (
                <span className="ml-1 text-xs font-normal text-slate-500">(норма: {examIntervalMonths} мес.)</span>
              )}
            </label>
            <input
              type="date"
              value={nextExamDate}
              onChange={(event) => setNextExamDate(event.target.value)}
              className={inputClassName}
            />
          </div>
          <div className="col-span-3">
            <label className="mb-2 block text-black dark:text-white">Результат</label>
            <select
              value={result}
              onChange={(event) => setResult(event.target.value as 'passed' | 'failed')}
              className={inputClassName}
            >
              <option value="passed">Сдал</option>
              <option value="failed">Не сдал</option>
            </select>
          </div>
          <div className="col-span-3 flex items-end gap-2">
            <button
              type="button"
              onClick={handleSubmit}
              disabled={saving}
              className="rounded-md bg-primary py-2 px-5 text-center font-medium text-white hover:bg-opacity-90 disabled:opacity-60"
            >
              {editingId ? 'Сохранить' : 'Добавить'}
            </button>
            {editingId && (
              <button
                type="button"
                onClick={resetForm}
                className="rounded-md border border-stroke py-2 px-4 text-center font-medium text-black hover:bg-gray-50 dark:border-strokedark dark:text-white"
              >
                Отмена
              </button>
            )}
          </div>
        </div>
      )}

      {records.length === 0 ? (
        <p className="text-black dark:text-white">Записей об экзаменах пока нет</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full table-auto">
            <thead>
              <tr className="border-b border-stroke text-left dark:border-strokedark">
                <th className="py-2 pr-4">Дата экзамена</th>
                <th className="py-2 pr-4">Следующий экзамен</th>
                <th className="py-2 pr-4">Норма (мес.)</th>
                <th className="py-2 pr-4">Результат</th>
                <th className="py-2 pr-4">Добавил</th>
                {canEdit && <th className="py-2 pr-4"></th>}
              </tr>
            </thead>
            <tbody>
              {records.map((record) => (
                <tr key={record.id} className="border-b border-stroke dark:border-strokedark">
                  <td className="py-2 pr-4 text-black dark:text-white">{formatDate(record.exam_date)}</td>
                  <td className="py-2 pr-4 text-black dark:text-white">{formatDate(record.next_exam_date)}</td>
                  <td className="py-2 pr-4 text-black dark:text-white">{examIntervalMonths ?? '-'}</td>
                  <td className={`py-2 pr-4 ${record.result === 'passed' ? 'text-meta-3' : 'text-meta-1'}`}>
                    {RESULT_LABELS[record.result] || record.result}
                  </td>
                  <td className="py-2 pr-4 text-black dark:text-white">{record.created_by_username || '-'}</td>
                  {canEdit && (
                    <td className="py-2 pr-4">
                      <div className="flex gap-3">
                        <button type="button" onClick={() => startEdit(record)} className="text-primary hover:underline">
                          Изменить
                        </button>
                        <button type="button" onClick={() => handleDelete(record.id)} className="text-meta-1 hover:underline">
                          Удалить
                        </button>
                      </div>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};

export default ExamDate;
