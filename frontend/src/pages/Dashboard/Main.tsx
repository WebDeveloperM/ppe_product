import React, { useEffect, useState } from 'react';
import CardDataStats from '../../components/CardDataStats';
import { BASE_URL } from '../../utils/urls';
import { InfoComputerData } from '../../types/compyuters';
import axioss from '../../api/axios';
import { isAuthenticated } from '../../utils/auth';
import { Navigate, useNavigate } from 'react-router-dom';
import Skeleton from '../../components/Skeleton/Skeleton';
import { getStoredFeatureAccess, getStoredPageAccess, normalizeRole } from '../../utils/pageAccess';
import PPEStatisticsCharts from '../../components/Charts/PPEStatisticsCharts';
import { StatisticsRow, PPEStatGroup, groupStatisticsRows } from '../../utils/ppeStatistics';

const PPEHelmetGogglesIcon: React.FC<{ className?: string }> = ({ className }) => (
    <svg
        viewBox="0 0 64 64"
        aria-hidden="true"
        className={className}
        fill="currentColor"
    >
        <path d="M32 8c-11.6 0-21 9.4-21 21v3h42v-3c0-11.6-9.4-21-21-21zm-8 4h16v16H24V12z" />
        <rect x="8" y="33" width="48" height="8" rx="4" />
        <rect x="14" y="44" width="6" height="8" />
        <rect x="44" y="44" width="6" height="8" />
        <rect x="20" y="41" width="24" height="17" rx="8" />
        <rect x="24" y="45" width="16" height="9" rx="4" fill="white" />
    </svg>
);

const OverdueWarningIcon: React.FC<{ className?: string }> = ({ className }) => (
    <svg
        viewBox="0 0 24 24"
        aria-hidden="true"
        className={className}
        fill="currentColor"
    >
        <path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-2h2v2zm0-4h-2V7h2v6z" />
    </svg>
);

const ExamIcon: React.FC<{ className?: string }> = ({ className }) => (
    <svg
        viewBox="0 0 24 24"
        aria-hidden="true"
        className={className}
        fill="none"
    >
        <path d="M12 3L19 6V11C19 15.4183 16.1402 19.3007 12 21C7.85979 19.3007 5 15.4183 5 11V6L12 3Z" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" />
        <path d="M12 8V12L14.5 14" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
);

const Main: React.FC = () => {
    const navigate = useNavigate();
    const [dueMonths, setDueMonths] = useState<number>(1);

    const role = normalizeRole(localStorage.getItem('role'));
    const featureAccess = getStoredFeatureAccess(role);
    const pageAccess = getStoredPageAccess(role);
    const canViewDueCards = featureAccess.dashboard_due_cards;
    const canViewExamCards = featureAccess.dashboard_exam_cards;
    const canViewStatistics = pageAccess.statistics;

    const formatMonthWord = (count: number) => {
        const mod10 = count % 10;
        const mod100 = count % 100;
        if (mod10 === 1 && mod100 !== 11) return 'месяц';
        if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return 'месяца';
        return 'месяцев';
    };

    const goToPpeIssuance = (key: string | null) => {
        const params = new URLSearchParams();
        if (key) params.set('filter', key);
        params.set('dueMonths', String(dueMonths));
        navigate(`/ppe-issuance?${params.toString()}`);
    };

    const [infoCompData, setInfoCompData] = useState<InfoComputerData | null>()
    const [isRefetching, setIsRefetching] = useState(false);
    const [groupedProducts, setGroupedProducts] = useState<PPEStatGroup[]>([]);
    const token = localStorage.getItem('token')

    useEffect(() => {
        if (!token) return

        setIsRefetching(true);
        axioss
            .get(`${BASE_URL}/info-employee/`, {
                params: {
                    ppe_product_name: 'Спецодежда',
                    due_days: dueMonths * 30,
                },
            })
            .then((response) => {
                setInfoCompData(response.data);
            })
            .catch((err) => console.log(err))
            .finally(() => setIsRefetching(false));
    }, [token, dueMonths]);

    useEffect(() => {
        if (!token || !canViewStatistics) return;

        axioss
            .get(`${BASE_URL}/statistics/ppe/`)
            .then((response) => {
                const rows: StatisticsRow[] = response.data?.rows ?? [];
                setGroupedProducts(groupStatisticsRows(rows));
            })
            .catch((err) => console.log(err));
    }, [token, canViewStatistics]);


    if (!isAuthenticated()) {
        return <Navigate to="/auth/signin" />
    }

    return (
        <>
            {infoCompData ?
                <>
                    <div className="mb-4 flex flex-col gap-2 md:flex-row md:items-center md:justify-between">
                        {(canViewDueCards || canViewExamCards) ? (
                            <div>
                                <div className="text-base font-medium text-black dark:text-white text-[20px]">
                                    До истечения срока осталось {dueMonths} {formatMonthWord(dueMonths)}
                                </div>
                                {canViewDueCards && (
                                    <div className="text-sm text-slate-500 dark:text-slate-300">
                                        Откройте детальный список, чтобы увидеть сотрудника, размер и нужный СИЗ.
                                    </div>
                                )}
                            </div>
                        ) : (
                            <span></span>
                        )}
                        {(canViewDueCards || canViewExamCards) ? (
                            <div className="flex flex-wrap items-center gap-2">
                                <span className="text-sm text-slate-600 dark:text-slate-300">Период:</span>
                                <select
                                    value={dueMonths}
                                    disabled={isRefetching}
                                    onChange={(event) => {
                                        setDueMonths(Number(event.target.value));
                                    }}
                                    className="rounded border border-stroke bg-white px-3 py-1.5 text-sm disabled:opacity-60 dark:border-strokedark dark:bg-boxdark"
                                >
                                    <option value={1}>1 месяц</option>
                                    <option value={2}>2 месяца</option>
                                    <option value={3}>3 месяца</option>
                                    <option value={6}>6 месяцев</option>
                                    <option value={12}>12 месяцев</option>
                                </select>
                                {isRefetching && (
                                    <div className="h-4 w-4 animate-spin rounded-full border-2 border-primary border-t-transparent" />
                                )}
                                {canViewDueCards && (
                                    <button
                                        type="button"
                                        onClick={() => navigate(`/dashboard/due-soon?dueMonths=${dueMonths}`)}
                                        className="rounded border border-primary px-3 py-1.5 text-sm font-medium text-primary transition hover:bg-primary hover:text-white"
                                    >
                                        Детальный список
                                    </button>
                                )}
                            </div>
                        ) : null}
                    </div>



                    <div className="hidden lg:grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6 2xl:grid-cols-7">
                        {canViewDueCards && (
                            <>
                                {(infoCompData?.due_products || []).map((product) => {
                                    const cardKey = `ppe:${product.id}`;
                                    const count = product.due_count ?? 0;

                                    return (
                                        <CardDataStats
                                            key={cardKey}
                                            title={product.name}
                                            total={`${count}`}
                                            clickKey={cardKey}
                                            setSelectKey={goToPpeIssuance}
                                        >
                                            <PPEHelmetGogglesIcon className="h-7 w-7 text-primary dark:text-white" />
                                        </CardDataStats>
                                    );
                                })}

                                {}
                                <CardDataStats
                                    key="overdue"
                                    title="Срок истек"
                                    total={`${infoCompData?.overdue_count ?? 0}`}
                                    clickKey="overdue"
                                    setSelectKey={goToPpeIssuance}
                                    titleClassName="text-red-500 dark:text-red-400"
                                >
                                    <OverdueWarningIcon className="h-7 w-7 text-red-500 dark:text-red-400" />
                                </CardDataStats>
                            </>
                        )}

                        {canViewExamCards && (
                            <>
                                <CardDataStats
                                    key="exam_due"
                                    title="Экзамен"
                                    total={`${infoCompData?.exam_due_count ?? 0}`}
                                    clickKey="exam_due"
                                    setSelectKey={goToPpeIssuance}
                                >
                                    <ExamIcon className="h-7 w-7 text-primary dark:text-white" />
                                </CardDataStats>

                                <CardDataStats
                                    key="exam_overdue"
                                    title="Экзамен просрочен"
                                    total={`${infoCompData?.exam_overdue_count ?? 0}`}
                                    clickKey="exam_overdue"
                                    setSelectKey={goToPpeIssuance}
                                    titleClassName="text-red-500 dark:text-red-400"
                                >
                                    <OverdueWarningIcon className="h-7 w-7 text-red-500 dark:text-red-400" />
                                </CardDataStats>
                            </>
                        )}
                    </div>

                    {canViewStatistics && (
                        <div className="mt-6">
                            <PPEStatisticsCharts groupedProducts={groupedProducts} />
                        </div>
                    )}
                </> :

                <div className='grid grid-cols-12'>
                    <div className='col-span-3 '>
                        <Skeleton />
                    </div>
                    <div className='col-span-3 '>
                        <Skeleton />
                    </div>
                    <div className='col-span-3 '>
                        <Skeleton />
                    </div>
                    <div className='col-span-3 '>
                        <Skeleton />
                    </div>
                </div>

            }


        </>
    );
};

export default Main;
