import { useEffect, useRef, useState } from 'react';
import axioss from '../../api/axios';

type StockRow = {
  product_id: number;
  product_name: string;
  arrived: number;
  issued: number;
  remaining: number;
  low_stock_threshold: number;
};

type StatsResponse = { rows: StockRow[] };

const REFRESH_SEC = 30;

const getStatus = (rem: number): 'ok' | 'empty' =>
  rem <= 0 ? 'empty' : 'ok';

const CFG = {
  ok:    { label: 'В наличии',     top: '#10b981', bg: '#f0fdf4', border: '#6ee7b7', txt: '#065f46', num: '#059669', badge: '#10b981' },
  empty: { label: 'Нет на складе', top: '#ef4444', bg: '#fff1f2', border: '#fca5a5', txt: '#7f1d1d', num: '#dc2626', badge: '#ef4444' },
};

const optimalCols = (n: number) => {
  if (n <= 3) return 3;
  if (n <= 6) return 3;
  if (n <= 8) return 4;
  if (n <= 15) return 5;
  return 6;
};

const getGroupBaseName = (group: StockRow[]) => {
  const hasSizes = group.some(r => /\(Размер\s*[^)]+\)/.test(r.product_name));
  return hasSizes
    ? group[0].product_name.replace(/\s*\(Размер\s*[^)]+\)/, '').trim()
    : group[0].product_name;
};

const moveGroupAfter = (groups: StockRow[][], moveName: string, afterName: string) => {
  const moveIdx = groups.findIndex(g => getGroupBaseName(g) === moveName);
  if (moveIdx === -1) return groups;
  const result = [...groups];
  const [moved] = result.splice(moveIdx, 1);
  const afterIdx = result.findIndex(g => getGroupBaseName(g) === afterName);
  if (afterIdx === -1) {
    result.splice(moveIdx, 0, moved);
    return result;
  }
  result.splice(afterIdx + 1, 0, moved);
  return result;
};

type WarehouseStatusResponse = { is_open: boolean };

const WAREHOUSE_STATUS_POLL_SEC = 10;

export default function WarehouseInfoPage() {
  const [rows, setRows] = useState<StockRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [cd, setCd] = useState(REFRESH_SEC);
  const [error, setError] = useState<string | null>(null);
  const [warehouseOpen, setWarehouseOpen] = useState<boolean | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const cdRef   = useRef<ReturnType<typeof setInterval> | null>(null);
  const statusPollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const fetchData = async () => {
    try {
      const res = await axioss.get<StatsResponse>('/public/ppe-stock/');
      setRows(res.data?.rows ?? []);
      setLastUpdated(new Date());
      setError(null);
    } catch { setError('Ошибка загрузки данных'); }
    finally { setLoading(false); }
  };

  const fetchWarehouseStatus = async () => {
    try {
      const res = await axioss.get<WarehouseStatusResponse>('/public/warehouse-status/');
      setWarehouseOpen(Boolean(res.data?.is_open));
    } catch {  }
  };

  const resetCd = () => {
    setCd(REFRESH_SEC);
    if (cdRef.current) clearInterval(cdRef.current);
    cdRef.current = setInterval(() => setCd(p => p <= 1 ? REFRESH_SEC : p - 1), 1000);
  };

  useEffect(() => {
    fetchData(); resetCd();
    pollRef.current = setInterval(() => { fetchData(); resetCd(); }, REFRESH_SEC * 1000);
    return () => { [pollRef, cdRef].forEach(r => r.current && clearInterval(r.current)); };
  }, []);

  useEffect(() => {
    fetchWarehouseStatus();
    statusPollRef.current = setInterval(fetchWarehouseStatus, WAREHOUSE_STATUS_POLL_SEC * 1000);
    return () => { if (statusPollRef.current) clearInterval(statusPollRef.current); };
  }, []);

  const allGroups: StockRow[][] = Object.values(
    rows.reduce<Record<number, StockRow[]>>((a, r) => { (a[r.product_id] ??= []).push(r); return a; }, {})
  );

  const availableGroups = moveGroupAfter(
    moveGroupAfter(
      allGroups.filter(g => getStatus(g.reduce((s,r)=>s+r.remaining,0)) === 'ok'),
      'Мужской костюм с брюками (ИТР)',
      'Мужской костюм с брюками (рабочий)',
    ),
    'Женский костюм с брюками (ИТР)',
    'Мужской костюм с брюками (ИТР)',
  );
  const emptyGroups     = allGroups.filter(g => getStatus(g.reduce((s,r)=>s+r.remaining,0)) === 'empty');

  const cols = optimalCols(availableGroups.length);
  const leftoverCols = availableGroups.length > 0 ? (cols - (availableGroups.length % cols)) % cols : 0;

  // const countOk    = availableGroups.length;
  // const countEmpty = emptyGroups.length;

  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 9999, background: '#0f172a', display: 'flex', flexDirection: 'column', fontFamily: 'system-ui,sans-serif' }}>

      {}
      <div style={{ background: '#1e293b', borderBottom: '1px solid #334155', padding: '6px 16px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexShrink: 0 }}>

        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <div style={{ background: '#3b82f6', borderRadius: 8, padding: '4px 8px', display: 'flex', alignItems: 'center', gap: 6 }}>
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="white" strokeWidth="2">
              <path strokeLinecap="round" strokeLinejoin="round" d="M20 7l-8-4-8 4m16 0l-8 4m8-4v10l-8 4m0-10L4 7m8 4v10"/>
            </svg>
            <span style={{ color: 'white', fontWeight: 700, fontSize: 15 }}>Склад СИЗ</span>
          </div>
          <span style={{ color: '#94a3b8', fontSize: 13 }}>Наличие товаров в реальном времени</span>
        </div>

        <div style={{ flex: 1, display: 'flex', justifyContent: 'center' }}>
          {warehouseOpen !== null && (
            <div style={{
              display: 'flex', alignItems: 'center', gap: 7,
              background: warehouseOpen ? 'rgba(16,185,129,0.15)' : 'rgba(239,68,68,0.15)',
              border: `1px solid ${warehouseOpen ? '#10b981' : '#ef4444'}`,
              borderRadius: 20, padding: '3px 14px',
            }}>
              <span style={{ position: 'relative', width: 9, height: 9, display: 'inline-block' }}>
                {warehouseOpen && (
                  <span style={{ position: 'absolute', inset: 0, borderRadius: '50%', background: '#10b981', animation: 'ping 1.5s cubic-bezier(0,0,0.2,1) infinite', opacity: 0.75 }}/>
                )}
                <span style={{ position: 'absolute', inset: 0, borderRadius: '50%', background: warehouseOpen ? '#10b981' : '#ef4444' }}/>
              </span>
              <span style={{ color: warehouseOpen ? '#10b981' : '#ef4444', fontWeight: 800, fontSize: 15 }}>
                {warehouseOpen ? 'Склад открыт' : 'Склад закрыт'}
              </span>
            </div>
          )}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          {/* {[
            { count: countOk,    label: 'в наличии', color: '#10b981', bg: 'rgba(16,185,129,0.15)' },
            { count: countEmpty, label: 'нет на складе', color: '#ef4444', bg: 'rgba(239,68,68,0.15)' },
          ].map(({ count, label, color, bg }) => (
            <div key={label} style={{ background: bg, border: `1px solid ${color}`, borderRadius: 20, padding: '2px 10px', display: 'flex', alignItems: 'center', gap: 5 }}>
              <span style={{ color, fontWeight: 800, fontSize: 17 }}>{count}</span>
              <span style={{ color, fontSize: 13, opacity: 0.85 }}>{label}</span>
            </div>
          ))} */}

          {}
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, background: 'rgba(16,185,129,0.1)', border: '1px solid #10b981', borderRadius: 20, padding: '2px 10px' }}>
            <span style={{ position: 'relative', width: 8, height: 8, display: 'inline-block' }}>
              <span style={{ position: 'absolute', inset: 0, borderRadius: '50%', background: '#10b981', animation: 'ping 1.5s cubic-bezier(0,0,0.2,1) infinite', opacity: 0.75 }}/>
              <span style={{ position: 'absolute', inset: 0, borderRadius: '50%', background: '#10b981' }}/>
            </span>
            <span style={{ color: '#10b981', fontWeight: 700, fontSize: 13 }}>LIVE</span>
            <span style={{ color: '#64748b', fontSize: 12 }}>·</span>
            <span style={{ color: '#94a3b8', fontSize: 12 }}>{cd}с</span>
            {lastUpdated && <span style={{ color: '#64748b', fontSize: 12 }}>· {lastUpdated.toLocaleTimeString('ru-RU')}</span>}
          </div>

          <button
            onClick={() => { fetchData(); resetCd(); }}
            style={{ background: '#334155', border: 'none', borderRadius: 6, color: '#94a3b8', cursor: 'pointer', padding: '4px 10px', fontSize: 15 }}
          >
            ↻
          </button>
        </div>
      </div>

      {}
      {error && (
        <div style={{ background: '#7f1d1d', color: '#fca5a5', padding: '8px 16px', fontSize: 15, flexShrink: 0 }}>{error}</div>
      )}

      {loading ? (
        <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#475569', fontSize: 16 }}>Загрузка...</div>
      ) : allGroups.length === 0 ? (
        <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#475569', fontSize: 16 }}>Нет данных</div>
      ) : (
        <>
        {}
        <div style={{
          flex: 1,
          display: 'grid',
          gridTemplateColumns: `repeat(${cols}, 1fr)`,
          gridAutoRows: '1fr',
          gap: 8,
          padding: '8px 8px 4px',
          overflow: 'hidden',
          minHeight: 0,
        }}>
          {availableGroups.map((sizeRows) => {
            const hasSizes = sizeRows.some(r => /\(Размер\s*[^)]+\)/.test(r.product_name));
            const totalRem = sizeRows.reduce((s, r) => s + r.remaining, 0);
            const totalArr = sizeRows.reduce((s, r) => s + r.arrived, 0);
            const totalIss = sizeRows.reduce((s, r) => s + r.issued, 0);
            const status   = getStatus(totalRem);
            const cfg      = CFG[status];
            const barPct   = totalArr > 0 ? Math.min(100, Math.round((totalRem / totalArr) * 100)) : 0;
            const baseName = hasSizes
              ? sizeRows[0].product_name.replace(/\s*\(Размер\s*[^)]+\)/, '').trim()
              : sizeRows[0].product_name;

            return (
              <div key={sizeRows[0].product_id} style={{
                background: cfg.bg,
                border: `2px solid ${cfg.border}`,
                borderRadius: 10,
                display: 'flex',
                flexDirection: 'column',
                overflow: 'hidden',
                position: 'relative',
                minHeight: 0,
              }}>
                {}
                <div style={{ height: 4, background: cfg.top, flexShrink: 0 }}/>

                <div style={{ flex: 1, display: 'flex', flexDirection: 'column', padding: '8px 12px 10px', minHeight: 0 }}>
                  {}
                  <div style={{ display: 'flex', alignItems: 'center', flexShrink: 0, marginBottom: 5 }}>
                    <span style={{ background: cfg.badge, color: 'white', borderRadius: 20, padding: '2px 10px', fontSize: 18, fontWeight: 700 }}>
                      {cfg.label}
                    </span>
                  </div>

                  {}
                  <div style={{ fontWeight: 700, fontSize: 23, color: '#1e293b', lineHeight: 1.25, flexShrink: 0, marginBottom: 6, overflow: 'hidden', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical' }}>
                    {baseName}
                  </div>

                  {}
                  {hasSizes ? (
                    <div style={{ flex: 1, overflow: 'hidden', marginBottom: 6 }}>
                      <table style={{ width: '100%', borderCollapse: 'collapse' }}>
                        <thead>
                          <tr style={{ borderBottom: '1px solid #e2e8f0' }}>
                            <th style={{ textAlign: 'left',  padding: '2px 6px 4px', fontSize: 15, color: '#9ca3af', fontWeight: 600 }}>Размер</th>
                            <th style={{ textAlign: 'right', padding: '2px 6px 4px', fontSize: 15, color: '#9ca3af', fontWeight: 600 }}>Кол-во</th>
                          </tr>
                        </thead>
                        <tbody>
                          {sizeRows.map((sr) => {
                            const lbl = (sr.product_name.match(/\(Размер\s*([^)]+)\)/) || [])[1] ?? sr.product_name;
                            const sc  = CFG[getStatus(sr.remaining)];
                            return (
                              <tr key={lbl} style={{ borderBottom: '1px solid #f1f5f9' }}>
                                <td style={{ padding: '3px 6px', fontSize: 20, color: '#374151' }}>{lbl}</td>
                                <td style={{ padding: '3px 6px', fontSize: 21, fontWeight: 800, color: sc.num, textAlign: 'right' }}>{sr.remaining} шт</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <div style={{ flex: 1, display: 'flex', alignItems: 'center', minHeight: 0 }}>
                      <span style={{ fontSize: 'clamp(46px, 7vh, 88px)', fontWeight: 900, color: cfg.num, lineHeight: 1 }}>{totalRem}</span>
                      <span style={{ fontSize: 19, color: '#9ca3af', marginLeft: 6, alignSelf: 'flex-end', paddingBottom: 6 }}>шт</span>
                    </div>
                  )}

                  {}
                  <div style={{ flexShrink: 0 }}>
                    {hasSizes && (
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 17, marginBottom: 4 }}>
                        <span style={{ color: '#6b7280' }}>Итого</span>
                        <span style={{ fontWeight: 700, color: cfg.num }}>{totalRem} шт</span>
                      </div>
                    )}
                    <div style={{ height: 6, background: '#e2e8f0', borderRadius: 9999, overflow: 'hidden' }}>
                      <div style={{ height: '100%', width: `${barPct}%`, background: cfg.top, borderRadius: 9999, transition: 'width 0.6s ease' }}/>
                    </div>
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 15, color: '#9ca3af', marginTop: 3 }}>
                      <span>Выдано: {totalIss}</span>
                      <span>Поступило: {totalArr}</span>
                    </div>
                  </div>
                </div>
              </div>
            );
          })}

          {leftoverCols > 0 && emptyGroups.length > 0 && (
            <div style={{
              gridColumn: `span ${leftoverCols}`,
              background: CFG.empty.bg,
              border: `2px solid ${CFG.empty.border}`,
              borderRadius: 10,
              display: 'flex',
              flexDirection: 'column',
              overflow: 'hidden',
              position: 'relative',
              minHeight: 0,
            }}>
              <div style={{ height: 4, background: CFG.empty.top, flexShrink: 0 }}/>
              <div style={{ flex: 1, display: 'flex', flexDirection: 'column', padding: '8px 12px 10px', minHeight: 0 }}>
                <div style={{ display: 'flex', alignItems: 'center', flexShrink: 0, marginBottom: 6 }}>
                  <span style={{ background: CFG.empty.badge, color: 'white', borderRadius: 20, padding: '2px 10px', fontSize: 18, fontWeight: 700 }}>
                    Нет на складе
                  </span>
                </div>
                <div style={{ flex: 1, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 14 }}>
                  {emptyGroups.map((g) => (
                    <div key={g[0].product_id} style={{ fontSize: 20, fontWeight: 700, color: CFG.empty.txt }}>
                      • {getGroupBaseName(g)}
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
        </>
      )}

      <style>{`
        @keyframes ping {
          75%, 100% { transform: scale(2); opacity: 0; }
        }
      `}</style>
    </div>
  );
}
