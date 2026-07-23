import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import Breadcrumb from '../../components/Breadcrumbs/Breadcrumb';
import ComputerTable from '../../components/Tables/DataTable';
import axioss from '../../api/axios';
import { BASE_URL } from '../../utils/urls';
import { Compyuter } from '../../types/compyuters';

const PPEIssuancePage = () => {
    const navigate = useNavigate();
    const [searchParams, setSearchParams] = useSearchParams();
    const filterKey = searchParams.get('filter') || '';
    const dueMonths = Number(searchParams.get('dueMonths')) || 1;

    const [allEmployeeCount, setAllEmployeeCount] = useState(0);
    const [computerData, setComputerData] = useState<Compyuter[]>([]);
    const [loadingFilter, setLoadingFilter] = useState(false);
    const [deleteCompForChecked, setDeleteCompForChecked] = useState(false);

    useEffect(() => {
        axioss
            .get(`${BASE_URL}/info-employee/`, {
                params: {
                    ppe_product_name: 'Спецодежда',
                    due_days: dueMonths * 30,
                },
            })
            .then((response) => setAllEmployeeCount(response.data?.all_employee_count ?? 0))
            .catch((err) => console.error(err));
    }, [dueMonths]);

    useEffect(() => {
        if (!filterKey) {
            setComputerData([]);
            return;
        }

        setLoadingFilter(true);

        const payload: Record<string, string | number> = { key: filterKey };
        if (filterKey !== 'Все сотрудники') {
            payload.due_days = dueMonths * 30;
            if (filterKey.startsWith('ppe:')) {
                const parsed = Number(filterKey.split(':')[1]);
                if (Number.isFinite(parsed)) {
                    payload.ppe_product_id = parsed;
                }
            }
        }

        axioss
            .post(`${BASE_URL}/filter-data/`, payload)
            .then((response) => setComputerData([...response.data]))
            .catch((err) => console.error(err))
            .finally(() => setLoadingFilter(false));
    }, [filterKey, dueMonths, deleteCompForChecked]);

    const handleShowAllEmployees = () => {
        const next = new URLSearchParams(searchParams);
        next.delete('filter');
        setSearchParams(next, { replace: true });
    };

    return (
        <>
            <Breadcrumb pageName="Выдача СИЗ" />

            <ComputerTable
                checkedComputer={computerData}
                setDeleteCompForChecked={setDeleteCompForChecked}
                isFiltered={!!filterKey}
                loadingFilter={loadingFilter}
                allEmployeeCount={allEmployeeCount}
                onShowAllEmployees={handleShowAllEmployees}
                filterKey={filterKey}
                onBack={() => navigate('/')}
            />
        </>
    );
};

export default PPEIssuancePage;
