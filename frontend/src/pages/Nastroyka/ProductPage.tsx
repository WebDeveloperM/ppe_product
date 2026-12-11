import Breadcrumb from '../../components/Breadcrumbs/Breadcrumb';
import { getStoredFeatureAccess, normalizeRole } from '../../utils/pageAccess';
import { FormEvent, useEffect, useMemo, useState } from 'react';
import { toast } from 'react-toastify';
import { useNavigate } from 'react-router-dom';
import axioss from '../../api/axios';
import { Button, Modal } from 'flowbite-react';

type PPEProduct = {
  id: number;
  name: string;
  renewal_months: number;
  low_stock_threshold: number;
  max_issue_quantity: number;
  type_product: 'Комплект' | 'Пара' | 'ШТ' | '';
  target_gender: 'ALL' | 'M' | 'F';
  issue_group?: string;
  is_active: boolean;
};

const PRODUCT_GENDER_OPTIONS = [
  { value: 'ALL', label: 'Для всех' },
  { value: 'M', label: 'Мужской' },
  { value: 'F', label: 'Женский' },
] as const;

const getProductGenderLabel = (value?: string) => {
  return PRODUCT_GENDER_OPTIONS.find((option) => option.value === value)?.label || 'Для всех';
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

const ProductPage = () => {
  const navigate = useNavigate();
  const role = useMemo(() => normalizeRole(localStorage.getItem('role')), []);
  const canEditBaseSettings = getStoredFeatureAccess(role).modify_data;
  const isAdmin = role === 'admin';

  const [loading, setLoading] = useState(true);
  const [products, setProducts] = useState<PPEProduct[]>([]);
  const [productName, setProductName] = useState('');
  const [productRenewalMonths, setProductRenewalMonths] = useState<string>('');
  const [productLowStockThreshold, setProductLowStockThreshold] = useState<string>('');
  const [productMaxQuantity, setProductMaxQuantity] = useState<string>('1');
  const [productType, setProductType] = useState<'Комплект' | 'Пара' | 'ШТ'>('ШТ');
  const [productGender, setProductGender] = useState<'ALL' | 'M' | 'F'>('ALL');
  const [productIssueGroup, setProductIssueGroup] = useState('');
  const [editingProductId, setEditingProductId] = useState<number | null>(null);
  const [isProductModalOpen, setIsProductModalOpen] = useState(false);

  const issueGroupOptions = useMemo(
    () => Array.from(new Set<string>(products.map((item) => (item.issue_group || '').trim()).filter(Boolean)))
      .sort((left, right) => left.localeCompare(right, 'ru')),
    [products],
  );

  const resetProductForm = () => {
    setEditingProductId(null);
    setProductName('');
    setProductRenewalMonths('');
    setProductLowStockThreshold('');
    setProductMaxQuantity('1');
    setProductType('ШТ');
    setProductGender('ALL');
    setProductIssueGroup('');
  };

  const closeProductModal = () => {
    setIsProductModalOpen(false);
    resetProductForm();
  };

  const openCreateProductModal = () => {
    resetProductForm();
    setIsProductModalOpen(true);
  };

  const loadProducts = async () => {
    setLoading(true);
    try {
      const response = await axioss.get('/settings/ppe-products/');
      setProducts(response.data || []);
    } catch (error) {
      toast.error(getBackendError(error, 'Не удалось загрузить данные'));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!canEditBaseSettings) {
      setLoading(false);
      return;
    }
    loadProducts();
  }, [canEditBaseSettings]);

  const handleCreateProduct = async (event: FormEvent) => {
    event.preventDefault();
    if (!productName.trim()) {
      toast.warning('Укажите название СИЗ');
      return;
    }

    try {
      if (editingProductId !== null) {
        const currentProduct = products.find((item) => item.id === editingProductId);
        const response = await axioss.put(`/settings/ppe-products/${editingProductId}/`, {
          name: productName.trim(),
          renewal_months: Number(productRenewalMonths || 0),
          low_stock_threshold: Number(productLowStockThreshold || 0),
          max_issue_quantity: Math.max(1, Number(productMaxQuantity || 1)),
          type_product: productType,
          target_gender: productGender,
          issue_group: productIssueGroup.trim(),
          is_active: currentProduct?.is_active ?? true,
        });
        const updatedProduct = response.data as PPEProduct;
        setProducts((prev) => prev
          .map((item) => (item.id === updatedProduct.id ? updatedProduct : item))
          .sort((left, right) => left.name.localeCompare(right.name, 'ru')));
        toast.success('СИЗ обновлен');
      } else {
        const response = await axioss.post('/settings/ppe-products/', {
          name: productName.trim(),
          renewal_months: Number(productRenewalMonths || 0),
          low_stock_threshold: Number(productLowStockThreshold || 0),
          max_issue_quantity: Math.max(1, Number(productMaxQuantity || 1)),
          type_product: productType,
          target_gender: productGender,
          issue_group: productIssueGroup.trim(),
          is_active: true,
        });
        const createdProduct = response.data as PPEProduct;
        setProducts((prev) => [...prev, createdProduct].sort((left, right) => left.name.localeCompare(right.name, 'ru')));
        toast.success('Средство индивидуальной защиты добавлено');
      }
      closeProductModal();
    } catch (error) {
      toast.error(getBackendError(error, editingProductId !== null ? 'Ошибка при обновлении СИЗ' : 'Ошибка при добавлении СИЗ'));
    }
  };

  const handleEditProduct = (item: PPEProduct) => {
    setEditingProductId(item.id);
    setProductName(item.name || '');
    setProductRenewalMonths(String(item.renewal_months ?? ''));
    setProductLowStockThreshold(String(item.low_stock_threshold ?? ''));
    setProductMaxQuantity(String(item.max_issue_quantity ?? 1));
    setProductType((item.type_product || 'ШТ') as 'Комплект' | 'Пара' | 'ШТ');
    setProductGender((item.target_gender || 'ALL') as 'ALL' | 'M' | 'F');
    setProductIssueGroup(item.issue_group || '');
    setIsProductModalOpen(true);
  };

  const handleDeleteProduct = async (item: PPEProduct) => {
    const isConfirmed = window.confirm(`Удалить СИЗ "${item.name}"?`);
    if (!isConfirmed) return;

    try {
      await axioss.delete(`/settings/ppe-products/${item.id}/`);
      setProducts((prev) => prev.filter((product) => product.id !== item.id));
      if (editingProductId === item.id) {
        closeProductModal();
      }
      toast.success('СИЗ удален');
    } catch (error) {
      toast.error(getBackendError(error, 'Ошибка при удалении СИЗ'));
    }
  };

  const handleCancelEdit = () => {
    closeProductModal();
  };

  if (!canEditBaseSettings) {
    return (
      <>
        <Breadcrumb pageName="Средство инд. защиты" />
        <div className="rounded-sm border border-stroke bg-white p-5 shadow-default dark:border-strokedark dark:bg-boxdark">
          <div className="text-base text-red-600">Нет доступа к странице</div>
          <button
            onClick={() => navigate('/nastroyka')}
            className="mt-4 rounded border border-stroke px-4 py-2 hover:bg-gray-100 dark:border-strokedark dark:hover:bg-gray-700"
          >
            ← Назад
          </button>
        </div>
      </>
    );
  }

  return (
    <>
      <Breadcrumb pageName="Средство инд. защиты" />

      <div className="flex min-h-[calc(100vh-10rem)] flex-col gap-6">
        <div className="flex items-center justify-between gap-4">
          <button
            onClick={() => navigate('/nastroyka')}
            className="rounded border border-stroke px-4 py-2 hover:bg-gray-100 dark:border-strokedark dark:hover:bg-gray-700"
          >
            ← Назад
          </button>
          {isAdmin && (
            <button
              type="button"
              onClick={openCreateProductModal}
              className="rounded bg-primary px-4 py-2 text-white hover:bg-opacity-90"
            >
              + Добавить
            </button>
          )}
        </div>

        {loading && (
          <div className="rounded-sm border border-stroke bg-white p-4 text-sm dark:border-strokedark dark:bg-boxdark">
            Загрузка...
          </div>
        )}

        <div className="flex min-h-0 flex-1 flex-col rounded-sm border border-stroke bg-white p-6 shadow-default dark:border-strokedark dark:bg-boxdark">
          <div className="mb-4 text-sm text-slate-600 dark:text-slate-300">
            Всего СИЗ: {products.length}
          </div>
          <div className="min-h-0 flex-1 overflow-auto">
            {products.length === 0 ? (
              <p className="text-center text-gray-500">Нет данных</p>
            ) : (
              <table className="min-w-full text-sm">
                <thead className="sticky top-0 bg-slate-100 dark:bg-slate-800">
                  <tr>
                    <th className="px-3 py-2 text-left font-semibold">Название</th>
                    <th className="px-3 py-2 text-left font-semibold">Тип</th>
                    <th className="px-3 py-2 text-left font-semibold">Для кого</th>
                    <th className="px-3 py-2 text-left font-semibold">Срок (мес.)</th>
                    <th className="px-3 py-2 text-left font-semibold">Порог</th>
                    <th className="px-3 py-2 text-left font-semibold">Макс. за выдачу</th>
                    <th className="px-3 py-2 text-left font-semibold">Группа выдачи</th>
                    {isAdmin && <th className="px-3 py-2 text-left font-semibold">Действия</th>}
                  </tr>
                </thead>
                <tbody>
                  {products.map((item) => (
                    <tr key={item.id} className="border-t border-stroke dark:border-strokedark">
                      <td className="px-3 py-2">{item.name}</td>
                      <td className="px-3 py-2">{item.type_product}</td>
                      <td className="px-3 py-2">{getProductGenderLabel(item.target_gender)}</td>
                      <td className="px-3 py-2">{item.renewal_months}</td>
                      <td className="px-3 py-2">{item.low_stock_threshold}</td>
                      <td className="px-3 py-2">{item.max_issue_quantity ?? 1}</td>
                      <td className="px-3 py-2">{item.issue_group || '—'}</td>
                      {isAdmin && (
                        <td className="px-3 py-2">
                          <div className="flex items-center gap-2">
                            <button
                              onClick={() => handleEditProduct(item)}
                              className="rounded border border-stroke px-2 py-1 text-xs dark:border-strokedark"
                            >
                              Изменить
                            </button>
                            <button
                              onClick={() => handleDeleteProduct(item)}
                              className="rounded border border-red-400 px-2 py-1 text-xs text-red-600"
                            >
                              Удалить
                            </button>
                          </div>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      </div>

      <Modal show={isProductModalOpen} onClose={handleCancelEdit} size="4xl">
        <Modal.Header>{editingProductId !== null ? 'Изменить СИЗ' : 'Добавить СИЗ'}</Modal.Header>
        <Modal.Body>
          <form id="product-form" onSubmit={handleCreateProduct} className="space-y-3">
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <input
                value={productName}
                onChange={(e) => setProductName(e.target.value)}
                placeholder="Название СИЗ"
                className="w-full rounded border border-stroke bg-transparent px-3 py-2 dark:border-strokedark dark:bg-transparent"
              />
              <select
                value={productType}
                onChange={(e) => setProductType(e.target.value as 'Комплект' | 'Пара' | 'ШТ')}
                className="w-full rounded border border-stroke bg-transparent px-3 py-2 dark:border-strokedark dark:bg-transparent"
              >
                <option value="ШТ">ШТ</option>
                <option value="Комплект">Комплект</option>
                <option value="Пара">Пара</option>
              </select>
            </div>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <select
                value={productGender}
                onChange={(e) => setProductGender(e.target.value as 'ALL' | 'M' | 'F')}
                className="w-full rounded border border-stroke bg-transparent px-3 py-2 dark:border-strokedark dark:bg-transparent"
              >
                {PRODUCT_GENDER_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
              <input
                type="number"
                min={0}
                value={productRenewalMonths}
                onChange={(e) => setProductRenewalMonths(e.target.value)}
                placeholder="Срок обновления (мес.)"
                className="w-full rounded border border-stroke bg-transparent px-3 py-2 dark:border-strokedark dark:bg-transparent"
              />
            </div>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <input
                type="number"
                min={0}
                value={productLowStockThreshold}
                onChange={(e) => setProductLowStockThreshold(e.target.value)}
                placeholder="Порог остатка"
                className="w-full rounded border border-stroke bg-transparent px-3 py-2 dark:border-strokedark dark:bg-transparent"
              />
              <label className="flex flex-col gap-1 text-xs text-slate-500 dark:text-slate-400">
                Макс. количество за одну выдачу
                <input
                  type="number"
                  min={1}
                  value={productMaxQuantity}
                  onChange={(e) => setProductMaxQuantity(e.target.value)}
                  placeholder="1"
                  className="w-full rounded border border-stroke bg-transparent px-3 py-2 text-sm text-slate-700 dark:border-strokedark dark:bg-transparent dark:text-slate-200"
                />
              </label>
            </div>
            <label className="flex flex-col gap-1 text-xs text-slate-500 dark:text-slate-400">
              Группа выдачи (взаимозаменяемые СИЗ)
              <input
                value={productIssueGroup}
                onChange={(e) => setProductIssueGroup(e.target.value)}
                list="ppe-issue-groups"
                placeholder="Например: Мужской костюм с брюками"
                className="w-full rounded border border-stroke bg-transparent px-3 py-2 text-sm text-slate-700 dark:border-strokedark dark:bg-transparent dark:text-slate-200"
              />
              <datalist id="ppe-issue-groups">
                {issueGroupOptions.map((group) => (
                  <option key={group} value={group} />
                ))}
              </datalist>
              <span>
                СИЗ с одинаковой группой выдаются по одному сроку: следующая выдача считается от последней выдачи любого из них. Оставьте пустым, если СИЗ не входит в группу.
              </span>
            </label>
          </form>
        </Modal.Body>
        <Modal.Footer>
          <Button color="gray" onClick={handleCancelEdit}>
            Отмена
          </Button>
          <Button type="submit" form="product-form">
            Сохранить
          </Button>
        </Modal.Footer>
      </Modal>
    </>
  );
};

export default ProductPage;
