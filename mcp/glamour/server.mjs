#!/usr/bin/env node
import { McpServer } from '@modelcontextprotocol/server';
import { StdioServerTransport } from '@modelcontextprotocol/server/stdio';
import * as z from 'zod/v4';

import { REPORT_NAMES, buildReportRequest, describeReports } from './catalog.mjs';
import { GlamourClient, readConfig, render } from './client.mjs';

const client = new GlamourClient(readConfig());
const server = new McpServer({ name: 'glamour', version: '1.0.0' });

const READ_ONLY = { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false };
const date = z.string().regex(/^\d{4}-\d{2}-\d{2}(T.*)?$/, 'YYYY-MM-DD or RFC 3339');
const scalar = z.union([z.string(), z.number(), z.boolean()]);
const page = z.number().int().min(1).optional();
const limit = z.number().int().min(1).max(200).optional();

function tool(name, title, description, shape, handler) {
  server.registerTool(
    name,
    { title, description, inputSchema: z.object(shape), annotations: READ_ONLY },
    async (args) => {
      try {
        return { content: [{ type: 'text', text: render(await handler(args)) }] };
      } catch (err) {
        return { content: [{ type: 'text', text: String(err?.message ?? err) }], isError: true };
      }
    },
  );
}

tool(
  'run_report',
  'Run a GLAMOUR report',
  `Runs one of the system reports and returns its JSON. Money is COP. Without a range most reports cover the current month.\n${describeReports()}`,
  {
    report: z.enum(REPORT_NAMES),
    from: date.optional().describe('Start of the range'),
    to: date.optional().describe('End of the range'),
    branch: z.string().optional().describe('Branch id (see list_branches); omit for all branches'),
    extra: z.record(z.string(), scalar).optional().describe('Report-specific filters listed as extra.*'),
  },
  ({ report, ...filters }) => {
    const request = buildReportRequest(report, filters);
    return client.get(request.service, request.path, request.query);
  },
);

tool('list_branches', 'List branches', 'Branches (points of sale and warehouses) with their ids.', {}, () =>
  client.get('api', '/admin/branches'),
);

tool(
  'search_products',
  'Search the catalog',
  'Searches products by name, SKU or barcode text, including the ones hidden from the online store.',
  { search: z.string().optional(), category: z.string().optional(), brand: z.string().optional(), page, limit },
  (q) => client.get('api', '/products', { ...q, includeHidden: true }),
);

tool(
  'get_product',
  'Get a product',
  'One product with its shades, prices and total stock. Accepts the id or the slug.',
  { idOrSlug: z.string().min(1) },
  ({ idOrSlug }) => client.get('api', `/products/${encodeURIComponent(idOrSlug)}`),
);

tool(
  'branch_stock',
  'Stock per branch',
  'Stock rows per product, shade and branch, with reserved units.',
  { branch: z.string().optional(), search: z.string().optional(), category: z.string().optional(), productId: z.string().optional(), page, limit },
  (q) => client.get('api', '/admin/branch-stock', q),
);

tool(
  'list_orders',
  'List online orders',
  'Online store orders, newest first.',
  { status: z.string().optional(), dateFrom: date.optional(), dateTo: date.optional(), page, limit },
  (q) => client.get('api', '/admin/orders', q),
);

tool('get_order', 'Get an online order', 'One online order with its items, payment and history.', { id: z.string().min(1) }, ({ id }) =>
  client.get('api', `/orders/${encodeURIComponent(id)}`),
);

tool(
  'list_pos_sales',
  'List POS sales',
  'Sales made at the registers.',
  {
    branch: z.string().optional(),
    status: z.string().optional(),
    paymentMethod: z.string().optional(),
    cashierId: z.string().optional(),
    sessionId: z.string().optional(),
    search: z.string().optional().describe('Receipt number or customer'),
    startDate: date.optional(),
    endDate: date.optional(),
    page,
    limit,
  },
  (q) => client.get('pos', '/sales', q),
);

tool(
  'list_cash_sessions',
  'List cash register shifts',
  'Cash register shifts with opening, closing and counted cash.',
  { branch: z.string().optional(), status: z.string().optional(), cashierId: z.string().optional(), startDate: date.optional(), endDate: date.optional(), page, limit },
  (q) => client.get('pos', '/sessions', q),
);

tool(
  'api_get',
  'Read any GLAMOUR endpoint',
  'Escape hatch: GET any route of the API (service "api", base /api/v1) or of the POS backend (service "pos"). Read-only by construction and on the server: the account is refused anything but GET. Examples: api /coupons, api /payroll/periods, api /accounting, api /inventory-loads, pos /purchases, pos /suppliers, pos /sessions/consignaciones.',
  {
    service: z.enum(['api', 'pos']),
    path: z.string().describe('Route starting with "/", without the query string'),
    query: z.record(z.string(), scalar).optional(),
  },
  ({ service, path, query }) => client.get(service, path, query),
);

await server.connect(new StdioServerTransport());
