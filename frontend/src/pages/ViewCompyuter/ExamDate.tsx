import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { toast } from 'react-toastify';
import { Button, Modal } from 'flowbite-react';
import axios from 'axios';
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

type TestExamEntry = {
  test_name: string;
  date: string;
  protocol_url: string | null;
  video_url: string | null;
};

type TestResultsPayload = {
  full_name: string;
  exams: TestExamEntry[];
};

const TEST_PROTOCOL_API_URL = 'https://192.168.101.119:2000/api/public/protocol/';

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

const TEST_RESULTS_MODAL_THEME = {
  root: {
    sizes: {
      '5xl': 'w-[85vw] max-w-[85vw]',
    },
  },
  content: {
    inner: 'relative flex h-[80vh] max-h-[80vh] flex-col rounded-lg bg-white shadow dark:bg-gray-700',
  },
};

const ExamDate = () => {
  const { slug } = useParams();
  const role = normalizeRole(localStorage.getItem('role'));
  const canEdit = EDIT_ROLES.includes(role);

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [records, setRecords] = useState<ExamRecord[]>([]);
  const [examIntervalMonths, setExamIntervalMonths] = useState<number | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [tabelNumber, setTabelNumber] = useState<string | null>(null);
  const [isTestResultsModalOpen, setIsTestResultsModalOpen] = useState(false);
  const [testResultsLoading, setTestResultsLoading] = useState(false);
  const [testResultsError, setTestResultsError] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<TestResultsPayload | null>(null);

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
        setTabelNumber(response.data?.tabel_number || null);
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

  const openTestResultsModal = () => {
    setIsTestResultsModalOpen(true);
    if (!tabelNumber) {
      setTestResults(null);
      setTestResultsError('Табельный номер сотрудника не найден');
      return;
    }
    setTestResultsLoading(true);
    setTestResultsError(null);
    axios
      .get(TEST_PROTOCOL_API_URL, { params: { tabel: tabelNumber } })
      .then((response) => setTestResults(response.data))
      .catch(() => {
        setTestResults(null);
        setTestResultsError('Не удалось загрузить результаты теста');
      })
      .finally(() => setTestResultsLoading(false));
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

  const openAddModal = () => {
    resetForm();
    setIsModalOpen(true);
  };

  const closeModal = () => {
    setIsModalOpen(false);
    resetForm();
  };

  const startEdit = (record: ExamRecord) => {
    setEditingId(record.id);
    setExamDate(record.exam_date);
    setNextExamDate(record.next_exam_date || '');
    setResult(record.result);
    setIsModalOpen(true);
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
      closeModal();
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
      if (editingId === id) closeModal();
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
      <div className="mb-6 flex justify-end gap-3">
        <Button color="gray" onClick={openTestResultsModal}>
          Результаты теста
        </Button>
        {canEdit && <Button onClick={openAddModal}>+ Добавить</Button>}
      </div>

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

      <Modal show={isModalOpen} onClose={closeModal} className="z-[99999]">
        <Modal.Header>{editingId ? 'Изменить запись экзамена' : 'Добавить запись экзамена'}</Modal.Header>
        <Modal.Body>
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-2 block text-black dark:text-white">Дата экзамена</label>
              <input
                type="date"
                value={examDate}
                onChange={(event) => handleExamDateChange(event.target.value)}
                className={inputClassName}
              />
            </div>
            <div>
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
            <div className="sm:col-span-2">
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
          </div>
        </Modal.Body>
        <Modal.Footer>
          <Button color="gray" onClick={closeModal}>Отмена</Button>
          <Button onClick={handleSubmit} disabled={saving}>
            {saving ? 'Сохранение...' : editingId ? 'Сохранить' : 'Добавить'}
          </Button>
        </Modal.Footer>
      </Modal>

      <Modal
        show={isTestResultsModalOpen}
        onClose={() => setIsTestResultsModalOpen(false)}
        size="5xl"
        theme={TEST_RESULTS_MODAL_THEME}
        className="z-[99999]"
      >
        <Modal.Header>
          Результаты теста
          {testResults?.full_name ? ` — ${testResults.full_name}` : ''}
        </Modal.Header>
        <Modal.Body className="flex-1 overflow-y-auto">
          {testResultsLoading ? (
            <p className="text-black dark:text-white">Загрузка...</p>
          ) : testResultsError ? (
            <p className="text-meta-1">{testResultsError}</p>
          ) : !testResults || testResults.exams.length === 0 ? (
            <p className="text-black dark:text-white">Информация пока отсутствует</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full table-auto">
                <thead>
                  <tr className="border-b border-stroke text-left dark:border-strokedark">
                    <th className="py-2 pr-4">№</th>
                    <th className="py-2 pr-4">По должности</th>
                    <th className="py-2 pr-4">Дата</th>
                    <th className="py-2 pr-4">Протокол</th>
                    <th className="py-2 pr-4">Видео</th>
                  </tr>
                </thead>
                <tbody>
                  {testResults.exams.map((exam, index) => (
                    <tr key={`${exam.test_name}-${exam.date}-${index}`} className="border-b border-stroke dark:border-strokedark">
                      <td className="py-2 pr-4 text-black dark:text-white">{index + 1}</td>
                      <td className="py-2 pr-4 text-black dark:text-white">{exam.test_name}</td>
                      <td className="py-2 pr-4 text-black dark:text-white">{exam.date}</td>
                      <td className="py-2 pr-4">
                        {exam.protocol_url ? (
                          <a href={exam.protocol_url} target="_blank" rel="noopener noreferrer" className="text-primary hover:underline">
                            Смотреть
                          </a>
                        ) : '-'}
                      </td>
                      <td className="py-2 pr-4">
                        {exam.video_url ? (
                          <a href={exam.video_url} target="_blank" rel="noopener noreferrer" className="text-primary hover:underline">
                            Смотреть
                          </a>
                        ) : '-'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Modal.Body>
      </Modal>
    </div>
  );
};

export default ExamDate;
