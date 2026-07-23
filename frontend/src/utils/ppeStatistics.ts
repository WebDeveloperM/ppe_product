export type StatisticsRow = {
    product_id: number;
    product_name: string;
    arrived: number;
    issued: number;
    remaining: number;
    low_stock_threshold: number;
};

export type PPEStatGroup = {
    baseName: string;
    rows: StatisticsRow[];
    totals: { arrived: number; issued: number; remaining: number };
    lowStockThreshold: number;
};

export const groupStatisticsRows = (rows: StatisticsRow[]): PPEStatGroup[] => {
    const groups = new Map<string, PPEStatGroup>();

    rows.forEach((row) => {
        const match = row.product_name.match(/^(.+?)\s*\(Размер/);
        const baseName = match ? match[1].trim() : row.product_name;

        if (!groups.has(baseName)) {
            groups.set(baseName, {
                baseName,
                rows: [],
                totals: { arrived: 0, issued: 0, remaining: 0 },
                lowStockThreshold: Number(row.low_stock_threshold || 0),
            });
        }

        const group = groups.get(baseName)!;
        group.rows.push(row);
        group.totals.arrived += row.arrived;
        group.totals.issued += row.issued;
        group.totals.remaining += row.remaining;
        group.lowStockThreshold = Number(row.low_stock_threshold || group.lowStockThreshold || 0);
    });

    return Array.from(groups.values()).sort((a, b) => a.baseName.localeCompare(b.baseName, 'ru'));
};
