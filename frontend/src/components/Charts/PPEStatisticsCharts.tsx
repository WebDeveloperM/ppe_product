import { useMemo } from 'react';
import type { ApexOptions } from 'apexcharts';
import ReactApexChart from 'react-apexcharts';
import { PPEStatGroup } from '../../utils/ppeStatistics';

type Props = {
    groupedProducts: PPEStatGroup[];
};

const PPEStatisticsCharts = ({ groupedProducts }: Props) => {
    const groupedBarCategories = useMemo(
        () => groupedProducts.map((group) => group.baseName),
        [groupedProducts],
    );

    const groupedBarSeries = useMemo(
        () => [
            {
                name: 'Поступило',
                data: groupedProducts.map((group) => group.totals.arrived),
            },
            {
                name: 'Выдано',
                data: groupedProducts.map((group) => group.totals.issued),
            },
            {
                name: 'Остаток',
                data: groupedProducts.map((group) => group.totals.remaining),
            },
        ],
        [groupedProducts],
    );

    const groupedBarOptions = useMemo<ApexOptions>(
        () => ({
            chart: {
                type: 'bar',
                toolbar: { show: false },
            },
            colors: ['#3C50E0', '#6577F3', '#0FADCF'],
            plotOptions: {
                bar: {
                    horizontal: false,
                    columnWidth: '55%',
                },
            },
            dataLabels: { enabled: false },
            stroke: {
                show: true,
                width: 1,
                colors: ['transparent'],
            },
            xaxis: {
                categories: groupedBarCategories,
                labels: {
                    rotate: -25,
                    hideOverlappingLabels: true,
                },
            },
            yaxis: {
                min: 0,
            },
            legend: {
                position: 'top',
            },
            tooltip: {
                y: {
                    formatter: (val) => `${val}`,
                },
            },
        }),
        [groupedBarCategories],
    );

    const donutData = useMemo(() => {
        const sorted = [...groupedProducts]
            .sort((left, right) => right.totals.remaining - left.totals.remaining)
            .filter((item) => item.totals.remaining > 0);

        const top = sorted.slice(0, 6);
        const otherSum = sorted.slice(6).reduce((sum, item) => sum + item.totals.remaining, 0);

        const labels = top.map((item) => item.baseName);
        const values = top.map((item) => item.totals.remaining);

        if (otherSum > 0) {
            labels.push('Остальные');
            values.push(otherSum);
        }

        return { labels, values };
    }, [groupedProducts]);

    const donutOptions = useMemo<ApexOptions>(
        () => ({
            chart: {
                type: 'donut',
            },
            labels: donutData.labels,
            legend: {
                position: 'bottom',
                formatter: (seriesName: string, opts: any) => {
                    const value = donutData.values[opts.seriesIndex] ?? 0;
                    return `${seriesName} (${value})`;
                },
            },
            dataLabels: {
                enabled: false,
            },
            plotOptions: {
                pie: {
                    donut: {
                        size: '62%',
                    },
                },
            },
            tooltip: {
                y: {
                    formatter: (val) => `${val}`,
                },
            },
        }),
        [donutData.labels, donutData.values],
    );

    return (
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
            <div className="rounded border border-stroke p-4 dark:border-strokedark">
                <div className="mb-3 text-sm font-semibold">Поступило / Выдано / Остаток</div>
                {groupedProducts.length > 0 ? (
                    <ReactApexChart
                        options={groupedBarOptions}
                        series={groupedBarSeries}
                        type="bar"
                        height={320}
                    />
                ) : (
                    <div className="py-10 text-center text-sm text-slate-500">Нет данных для построения графика</div>
                )}
            </div>

            <div className="rounded border border-stroke p-4 dark:border-strokedark">
                <div className="mb-3 text-sm font-semibold">Остаток по средствам защиты</div>
                {donutData.values.length > 0 ? (
                    <ReactApexChart
                        options={donutOptions}
                        series={donutData.values}
                        type="donut"
                        height={320}
                    />
                ) : (
                    <div className="py-10 text-center text-sm text-slate-500">Остаток равен 0, график не отображается</div>
                )}
            </div>
        </div>
    );
};

export default PPEStatisticsCharts;
