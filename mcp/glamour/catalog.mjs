const POS_RANGE = { from: 'startDate', to: 'endDate', branch: 'branch' };
const LEDGER_RANGE = { from: 'from', to: 'to' };

export const REPORTS = {
  pos_dashboard: { service: 'pos', path: '/reports/dashboard', params: POS_RANGE, about: 'POS headline figures for the range' },
  pos_summary: { service: 'pos', path: '/reports/summary', params: POS_RANGE, about: 'Omnichannel summary: POS and online sales together' },
  pos_finance: { service: 'pos', path: '/reports/finance', params: POS_RANGE, about: 'Consolidated finance: web sales plus cash movements' },
  pos_daily: { service: 'pos', path: '/reports/daily', params: POS_RANGE, about: 'Sales of one day by payment method' },
  pos_period: { service: 'pos', path: '/reports/period', params: POS_RANGE, extra: ['period'], about: 'Sales series by period (extra: period)' },
  pos_top_products: { service: 'pos', path: '/reports/top-products', params: POS_RANGE, extra: ['limit'], about: 'Best selling products at the registers' },
  pos_top_families: { service: 'pos', path: '/reports/top-families', params: POS_RANGE, extra: ['limit'], about: 'Best selling categories at the registers' },
  pos_products: { service: 'pos', path: '/reports/products', params: POS_RANGE, about: 'Profitability and ranking per product, POS plus online' },
  pos_cashiers: { service: 'pos', path: '/reports/cashiers', params: POS_RANGE, about: 'Performance per cashier' },
  pos_hours: { service: 'pos', path: '/reports/hours', params: POS_RANGE, about: 'Sales by hour of the day' },
  pos_inventory: { service: 'pos', path: '/reports/inventory', params: POS_RANGE, about: 'Inventory valuation per branch' },
  pos_stock_health: { service: 'pos', path: '/reports/stock-health', params: POS_RANGE, about: 'Stock health: out of stock, low and stale items' },
  pos_box_closings: { service: 'pos', path: '/reports/box-closings', params: POS_RANGE, extra: ['page', 'limit', 'cashierId'], about: 'Cash register closings with shortages and surpluses' },
  admin_dashboard: { service: 'api', path: '/admin/dashboard', params: { from: 'dateFrom', to: 'dateTo' }, about: 'Admin dashboard: sales today, month and year per point of sale' },
  stock_movements: { service: 'api', path: '/admin/stock/movements', params: { from: 'from', to: 'to', branch: 'branch' }, extra: ['limit', 'productId', 'type'], about: 'Stock ledger (kardex) movements' },
  income_statement: { service: 'api', path: '/accounting/reports/income-statement', params: LEDGER_RANGE, about: 'Accounting: income statement' },
  balance_sheet: { service: 'api', path: '/accounting/reports/balance-sheet', params: LEDGER_RANGE, about: 'Accounting: balance sheet' },
  cash_flow: { service: 'api', path: '/accounting/reports/cash-flow', params: LEDGER_RANGE, about: 'Accounting: cash flow' },
  trial_balance: { service: 'api', path: '/accounting/reports/trial-balance', params: LEDGER_RANGE, about: 'Accounting: trial balance' },
  ledger: { service: 'api', path: '/accounting/reports/ledger', params: LEDGER_RANGE, extra: ['account'], about: 'Accounting: general ledger' },
  journal: { service: 'api', path: '/accounting/reports/journal', params: LEDGER_RANGE, about: 'Accounting: journal of vouchers' },
  tax: { service: 'api', path: '/accounting/reports/tax', params: LEDGER_RANGE, about: 'Accounting: VAT and tax summary' },
  receivables: { service: 'api', path: '/accounting/reports/cartera', params: LEDGER_RANGE, about: 'Accounting: receivables aging' },
};

export const REPORT_NAMES = Object.keys(REPORTS);

export function buildReportRequest(name, { from, to, branch, extra } = {}) {
  const report = REPORTS[name];
  if (!report) throw new Error(`Unknown report "${name}". Known: ${REPORT_NAMES.join(', ')}`);
  const query = { ...(extra ?? {}) };
  const common = { from, to, branch };
  for (const [key, value] of Object.entries(common)) {
    if (value === undefined || value === null || value === '') continue;
    const target = report.params[key];
    if (!target) throw new Error(`Report "${name}" does not take "${key}"`);
    query[target] = value;
  }
  return { service: report.service, path: report.path, query };
}

export function describeReports() {
  return REPORT_NAMES.map((name) => {
    const r = REPORTS[name];
    const filters = [...Object.keys(r.params), ...(r.extra ?? []).map((e) => `extra.${e}`)];
    return `${name} — ${r.about} [${filters.join(', ')}]`;
  }).join('\n');
}
