import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { toast } from 'react-toastify';
import axioss from '../../api/axios';
import { BASE_URL } from '../../utils/urls';

type Department = {
  id: number;
  name: string;
  boss_fullName: string;
};

type Section = {
  id: number;
  name: string;
  department_id: number;
};

const inputClassName =
  'w-full rounded-md border-stroke bg-transparent py-2 px-3 text-black outline-none transition focus:border-primary active:border-primary disabled:cursor-default disabled:bg-whiter dark:border-form-strokedark dark:bg-form-input dark:text-white dark:focus:border-primary';

const Field = ({
  label,
  value,
  onChange,
  wrapperClassName = 'col-span-3',
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  wrapperClassName?: string;
}) => (
  <div className={wrapperClassName}>
    <label className="mb-2 block text-black dark:text-white">{label}</label>
    <input
      type="text"
      value={value}
      onChange={(event) => onChange(event.target.value)}
      className={inputClassName}
    />
  </div>
);

const toUzPhoneDigits = (raw: string) => {
  let digits = raw.replace(/\D/g, '');
  if (!digits) return '';
  if (!digits.startsWith('998')) {
    if (digits.startsWith('8')) digits = digits.slice(1);
    digits = `998${digits}`;
  }
  return digits.slice(0, 12);
};

const formatUzPhone = (raw: string) => {
  const digits = toUzPhoneDigits(raw);
  if (!digits) return '';
  const national = digits.slice(3);
  let formatted = '+998';
  if (national.length > 0) formatted += ` ${national.slice(0, 2)}`;
  if (national.length > 2) formatted += ` ${national.slice(2, 5)}`;
  if (national.length > 5) formatted += ` ${national.slice(5, 7)}`;
  if (national.length > 7) formatted += ` ${national.slice(7, 9)}`;
  return formatted;
};

const PhoneField = ({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) => (
  <div className="col-span-3">
    <label className="mb-2 block text-black dark:text-white">{label}</label>
    <input
      type="tel"
      value={formatUzPhone(value)}
      onChange={(event) => {
        const digits = toUzPhoneDigits(event.target.value);
        onChange(digits ? `+${digits}` : '');
      }}
      placeholder="+998 90 123 45 67"
      className={inputClassName}
    />
  </div>
);

const EditEmployeeInfo = () => {
  const { slug } = useParams();

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [employeeLabel, setEmployeeLabel] = useState('');
  const [departments, setDepartments] = useState<Department[]>([]);
  const [sections, setSections] = useState<Section[]>([]);

  const [departmentId, setDepartmentId] = useState<number | ''>('');
  const [sectionId, setSectionId] = useState<number | ''>('');
  const [position, setPosition] = useState('');
  const [phoneNumber1, setPhoneNumber1] = useState('');
  const [phoneNumber2, setPhoneNumber2] = useState('');
  const [specialClothingSize, setSpecialClothingSize] = useState('');
  const [shoeSize, setShoeSize] = useState('');
  const [jacketSize, setJacketSize] = useState('');
  const [tshirtSize, setTshirtSize] = useState('');

  useEffect(() => {
    if (!slug) return;

    axioss
      .get(`${BASE_URL}/item-view/${slug}`)
      .then((response) => {
        const data = response.data || {};
        const employee = data.employee || {};

        setDepartments(data.departments || []);
        setSections(data.sections || []);

        setEmployeeLabel(
          [employee.last_name, employee.first_name, employee.surname].filter(Boolean).join(' '),
        );
        setDepartmentId(employee.department?.id ?? '');
        setSectionId(employee.section?.id ?? '');
        setPosition(employee.position || '');
        setPhoneNumber1(employee.phone_number_1 || '');
        setPhoneNumber2(employee.phone_number_2 || '');
        setSpecialClothingSize(employee.special_clothing_size || '');
        setShoeSize(employee.shoe_size || '');
        setJacketSize(employee.jacket_size || '');
        setTshirtSize(employee.tshirt_size || '');
      })
      .catch(() => toast.error('Не удалось загрузить данные сотрудника'))
      .finally(() => setLoading(false));
  }, [slug]);

  const filteredSections = sections.filter((section) => section.department_id === departmentId);

  const handleDepartmentChange = (value: string) => {
    setDepartmentId(value ? Number(value) : '');
    setSectionId('');
  };

  const handleSubmit = async () => {
    if (!slug) return;

    setSaving(true);
    try {
      await axioss.put(`${BASE_URL}/employee-service/employees/${slug}/`, {
        department_id: departmentId || '',
        section_id: sectionId || '',
        position,
        phone_number_1: phoneNumber1,
        phone_number_2: phoneNumber2,
        special_clothing_size: specialClothingSize,
        shoe_size: shoeSize,
        jacket_size: jacketSize,
        tshirt_size: tshirtSize,
      });
      toast.success('Данные сотрудника успешно обновлены');
    } catch (err: any) {
      toast.error(err?.response?.data?.error || 'Не удалось сохранить данные сотрудника');
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return <div className="p-5">Загрузка...</div>;
  }

  return (
    <div className="p-5">
      {employeeLabel && <h2 className="mb-4 font-semibold text-black dark:text-white">{employeeLabel}</h2>}

      <div className="grid sm:grid-cols-12 gap-4">
        <div className="col-span-3">
          <label className="mb-2 block text-black dark:text-white">Цех</label>
          <select
            value={departmentId}
            onChange={(event) => handleDepartmentChange(event.target.value)}
            className={inputClassName}
          >
            <option value="">-</option>
            {departments.map((department) => (
              <option key={department.id} value={department.id}>
                {department.name}
              </option>
            ))}
          </select>
        </div>

        <div className="col-span-3">
          <label className="mb-2 block text-black dark:text-white">Отдел</label>
          <select
            value={sectionId}
            onChange={(event) => setSectionId(event.target.value ? Number(event.target.value) : '')}
            disabled={!departmentId}
            className={inputClassName}
          >
            <option value="">-</option>
            {filteredSections.map((section) => (
              <option key={section.id} value={section.id}>
                {section.name}
              </option>
            ))}
          </select>
        </div>

        <Field label="Должность" value={position} onChange={setPosition} wrapperClassName="col-span-6" />

        <PhoneField label="Телефон 1" value={phoneNumber1} onChange={setPhoneNumber1} />
        <PhoneField label="Телефон 2" value={phoneNumber2} onChange={setPhoneNumber2} />
      </div>

      <hr className="my-5 border-stroke dark:border-strokedark" />

      <div className="grid sm:grid-cols-12 gap-4">
        <Field label="Спецодежды" value={specialClothingSize} onChange={setSpecialClothingSize} />
        <Field label="Обуви" value={shoeSize} onChange={setShoeSize} />
        <Field label="Куртка" value={jacketSize} onChange={setJacketSize} />
        <Field label="Футболка" value={tshirtSize} onChange={setTshirtSize} />
      </div>

      <div className="mt-6 flex justify-end">
        <button
          type="button"
          onClick={handleSubmit}
          disabled={saving}
          className="rounded-md bg-primary py-2 px-6 text-center font-medium text-white hover:bg-opacity-90 disabled:opacity-60"
        >
          {saving ? 'Сохранение...' : 'Сохранить'}
        </button>
      </div>
    </div>
  );
};

export default EditEmployeeInfo;
