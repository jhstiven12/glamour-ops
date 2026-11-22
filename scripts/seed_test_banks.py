#!/usr/bin/env python3
"""TEST data for Contabilidad → Bancos.

The movements of a bank account are not stored separately: they come from the
accounting vouchers that touch its PUC code (BankService.Movements). That is why
this script creates, in this order:

  1. One PUC posting sub-account per bank, child of 1110 (111005, 111010,
     111015). That way their movements do not mix with the real ones in 1110.
  2. The bank accounts, linked to those sub-accounts.
  3. Vouchers from July 1st until today: deposits, collections,
     supplier payments, rent, payroll, utilities, fees, 4×1000 and
     transfers between accounts. With the same rules as voucher_service
     (balanced, a single column per line, posting accounts) and the
     same consecutive numbers (counters collection).
  4. Reconciliation marks: July and August reconciled, September half-way.

Everything it creates carries source.type = "prueba_bancos" and the description
starts with "[PRUEBA]". It is idempotent: a second run duplicates nothing.

Vouchers are immutable (rule 3): they are NOT deleted. To remove them from the
balance, --reversar generates the inverse accounting note for each one, just like
the admin's «Reversar» button, and deactivates the test accounts.

    python3 ops/scripts/seed_test_banks.py              # dry-run
    python3 ops/scripts/seed_test_banks.py --apply
    python3 ops/scripts/seed_test_banks.py --reversar --apply
"""
import argparse
import os
import random
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from pymongo import MongoClient, ReturnDocument

SOURCE = 'prueba_bancos'
PREFIX = '[PRUEBA] '
START_DATE = date(2026, 7, 1)
BOGOTA = timezone(timedelta(hours=-5))

BANKS = [
    {'key': 'bcol', 'puc': '111005', 'pucName': 'Bancolombia ahorros (prueba)',
     'name': 'Bancolombia Ahorros (prueba)', 'bankName': 'Bancolombia',
     'accountNumber': 'PRUEBA-236-000001', 'accountType': 'savings', 'initialBalance': 8_500_000},
    {'key': 'davi', 'puc': '111010', 'pucName': 'Davivienda corriente (prueba)',
     'name': 'Davivienda Corriente (prueba)', 'bankName': 'Davivienda',
     'accountNumber': 'PRUEBA-457-000002', 'accountType': 'checking', 'initialBalance': 3_200_000},
    {'key': 'nequi', 'puc': '111015', 'pucName': 'Nequi negocios (prueba)',
     'name': 'Nequi Negocios (prueba)', 'bankName': 'Nequi',
     'accountNumber': 'PRUEBA-300-000003', 'accountType': 'savings', 'initialBalance': 450_000},
]

# Counterpart accounts: all of them posting accounts of the current PUC.
CUSTOMERS, SALES, SUPPLIERS = '1305', '4135', '2205'
SERVICES, MISCELLANEOUS, SALARIES = '5135', '5195', '2505'
BANK_BY_PUC = {b['puc']: b['key'] for b in BANKS}
PUC_OF = {b['key']: b['puc'] for b in BANKS}
SUPPLIER_NAMES = ['Samy Cosmetics', 'Prosa Colombia', 'Lula Beauty', 'Atenea Profesional', 'Elaya', 'Bloom']


def round_hundred(v):
    """To the hundred, like the real values of a statement in pesos."""
    return float(int(round(v / 100.0)) * 100)


def at_noon(d):
    # Bogota noon: the date does not change day when converted to UTC.
    return datetime(d.year, d.month, d.day, 12, 0, tzinfo=BOGOTA).astimezone(timezone.utc)


def month_end(d):
    next_month = date(d.year + (d.month // 12), d.month % 12 + 1, 1)
    return next_month - timedelta(days=1)


def generate(until):
    """Chronological list of movements. Deterministic (fixed seed)."""
    r = random.Random(2026)
    movs = []
    n = defaultdict(int)

    def mov(day, kind, bank, description, account, value, incoming, extra=None):
        """incoming=True → debit to the bank; False → credit to the bank."""
        n[bank] += 1
        value = round_hundred(value)
        puc = next(b['puc'] for b in BANKS if b['key'] == bank)
        lines = [
            {'account': puc, 'debit': value if incoming else 0.0, 'credit': 0.0 if incoming else value, 'description': description},
            {'account': account, 'debit': 0.0 if incoming else value, 'credit': value if incoming else 0.0, 'description': description},
        ]
        movs.append({'day': day, 'type': kind, 'bank': bank, 'description': description,
                     'lines': lines, 'id': f'{bank}-{day:%Y%m%d}-{n[bank]:03d}', **(extra or {})})

    d = START_DATE
    while d <= until:
        business_day = d.weekday() < 5
        # Card-terminal sales: the bank credits almost daily the previous day's amount.
        if business_day:
            mov(d, 'ingreso', 'bcol', f'Abono ventas datáfono {d - timedelta(days=1):%d/%m}', SALES, r.uniform(350_000, 1_450_000), True)
        if d.weekday() < 6 and r.random() < 0.55:
            mov(d, 'ingreso', 'nequi', 'Pagos Nequi de clientes tienda', SALES, r.uniform(40_000, 320_000), True)
        if business_day and r.random() < 0.18:
            mov(d, 'ingreso', 'davi', 'Recaudo cartera cliente mayorista', CUSTOMERS, r.uniform(600_000, 2_400_000), True)
        # Supplier payments (two or three a week).
        if business_day and r.random() < 0.45:
            supplier = r.choice(SUPPLIER_NAMES)
            bank = 'davi' if r.random() < 0.6 else 'bcol'
            mov(d, 'egreso', bank, f'Pago factura proveedor {supplier}', SUPPLIERS, r.uniform(450_000, 2_100_000), False)
        # Fixed monthly items.
        if d.day == 1:
            mov(d, 'egreso', 'bcol', f'Arriendo local Garagoa {d:%m/%Y}', SERVICES, 1_800_000, False)
            mov(d, 'egreso', 'bcol', f'Arriendo local Guateque {d:%m/%Y}', SERVICES, 1_500_000, False)
        if d.day == 10:
            mov(d, 'egreso', 'davi', f'Servicios públicos {d:%m/%Y}', SERVICES, r.uniform(380_000, 520_000), False)
            mov(d, 'egreso', 'davi', f'Internet y telefonía {d:%m/%Y}', SERVICES, 189_900, False)
        if d.day in (15, 30):
            mov(d, 'egreso', 'davi', f'Nómina quincena {d:%d/%m/%Y}', SALARIES, 2_950_000, False)
        # Treasury: Bancolombia receives the sales and funds the checking account,
        # from which payroll and suppliers are paid; Nequi is swept at month end.
        if d.day in (14, 28):
            mov(d, 'nota_contabilidad', 'bcol', 'Traslado a Davivienda para pagos', PUC_OF['davi'], 6_500_000, False)
        if d.day == 20:
            mov(d, 'nota_contabilidad', 'bcol', 'Traslado a Nequi para caja menor', PUC_OF['nequi'], 300_000, False)
        if d.day == 26:
            mov(d, 'nota_contabilidad', 'nequi', 'Traslado de Nequi a Bancolombia', PUC_OF['bcol'], 2_500_000, False)
        if d.weekday() == 5:
            expense = r.choice(['Domicilios y mensajería', 'Papelería y bolsas', 'Aseo y cafetería'])
            mov(d, 'egreso', 'nequi', f'{expense} (caja menor)', MISCELLANEOUS, r.uniform(35_000, 140_000), False)
        if d == month_end(d):
            for b in BANKS:
                if b['key'] != 'nequi':
                    mov(d, 'egreso', b['key'], f'Cuota de manejo y comisiones {d:%m/%Y}', MISCELLANEOUS, 32_900 if b['key'] == 'bcol' else 45_600, False)
            movs.append({'gmf': True, 'day': d})  # 4×1000: computed when the month closes
        d += timedelta(days=1)
    return movs


def resolve(movs):
    """Applies the 4×1000 on the month's real outflows and avoids negative balances."""
    balance = {b['key']: b['initialBalance'] for b in BANKS}
    monthly_outflows = defaultdict(float)
    out, n_gmf = [], 0
    for m in movs:
        if m.get('gmf'):
            for b in BANKS:
                base = monthly_outflows[(b['key'], m['day'].month)]
                if b['key'] == 'nequi' or base <= 0:
                    continue
                n_gmf += 1
                v = round_hundred(base * 0.004)
                desc = f'GMF 4x1000 {m["day"]:%m/%Y}'
                out.append({'day': m['day'], 'type': 'egreso', 'bank': b['key'], 'description': desc,
                            'id': f'{b["key"]}-{m["day"]:%Y%m%d}-gmf',
                            'lines': [{'account': b['puc'], 'debit': 0.0, 'credit': v, 'description': desc},
                                      {'account': MISCELLANEOUS, 'debit': v, 'credit': 0.0, 'description': desc}]})
                balance[b['key']] -= v
            continue
        bank_line = m['lines'][0]
        net = bank_line['debit'] - bank_line['credit']
        if net < 0 and balance[m['bank']] + net < 200_000:
            continue  # no funds: in real life that payment would have been postponed
        balance[m['bank']] += net
        if net < 0:
            monthly_outflows[(m['bank'], m['day'].month)] += -net
        # A transfer also credits the target account.
        target = BANK_BY_PUC.get(m['lines'][1]['account'])
        if target:
            balance[target] += -net
        out.append(m)
    return out, balance


def reconciled(day, today, r):
    if day <= date(2026, 8, 31):
        return True, month_end(day)
    if day <= date(2026, 9, 15) and r.random() < 0.7:
        return True, date(2026, 9, 15)
    return False, None


def validate(lines):
    """The same rules as voucher_service.validateLines."""
    assert len(lines) >= 2
    for l in lines:
        assert (l['debit'] > 0) != (l['credit'] > 0), l
    assert abs(sum(l['debit'] for l in lines) - sum(l['credit'] for l in lines)) < 0.01


def next_consecutive(db, kind):
    doc = db.counters.find_one_and_update({'_id': f'voucher_{kind}'}, {'$inc': {'seq': 1}},
                                          upsert=True, return_document=ReturnDocument.AFTER)
    return int(doc['seq'])


def seed(db, apply):
    now = datetime.now(timezone.utc)
    today = datetime.now(BOGOTA).date()

    # 1. PUC sub-accounts
    parent = db.accounts.find_one({'code': '1110'})
    if not parent:
        sys.exit('PUC account 1110 (Bancos) does not exist: run the PUC seed first.')
    for b in BANKS:
        existing = db.accounts.find_one({'code': b['puc']})
        print(f"PUC {b['puc']} {b['pucName']}: {'already exists' if existing else 'will be created'}")
        if apply and not existing:
            db.accounts.insert_one({'code': b['puc'], 'name': b['pucName'], 'type': 'asset', 'level': 6,
                                    'parentCode': '1110', 'acceptsEntries': True, 'active': True,
                                    'createdAt': now, 'updatedAt': now})

    # 2. Bank accounts
    ids = {}
    for b in BANKS:
        existing = db.bank_accounts.find_one({'accountNumber': b['accountNumber']})
        print(f"Account {b['name']} ({b['puc']}): {'already exists' if existing else 'will be created'}")
        if existing:
            ids[b['key']] = existing['_id']
        elif apply:
            ids[b['key']] = db.bank_accounts.insert_one({
                'name': b['name'], 'bankName': b['bankName'], 'accountNumber': b['accountNumber'],
                'accountType': b['accountType'], 'pucCode': b['puc'], 'initialBalance': float(b['initialBalance']),
                'active': True, 'createdAt': now, 'updatedAt': now}).inserted_id

    # 3. Vouchers + 4. reconciliation
    movs, balance = resolve(generate(today))
    already = {v['source']['id'] for v in db.vouchers.find({'source.type': SOURCE}, {'source.id': 1})}
    r = random.Random(7)
    summary = defaultdict(lambda: {'n': 0, 'in': 0.0, 'out': 0.0, 'reconciled': 0})
    new_count = 0
    for m in movs:
        validate(m['lines'])
        res = summary[m['bank']]
        res['n'] += 1
        bank_line = m['lines'][0]
        res['in'] += bank_line['debit']
        res['out'] += bank_line['credit']
        ok, statement_date = reconciled(m['day'], today, r)
        res['reconciled'] += ok
        target = BANK_BY_PUC.get(m['lines'][1]['account'])
        if target:
            summary[target]['n'] += 1
            summary[target]['in'] += bank_line['credit']
            summary[target]['reconciled'] += ok
        if m['id'] in already:
            continue
        new_count += 1
        if not apply:
            continue
        v_id = db.vouchers.insert_one({
            'type': m['type'], 'consecutive': next_consecutive(db, m['type']),
            'description': PREFIX + m['description'], 'date': at_noon(m['day']),
            'lines': m['lines'], 'source': {'type': SOURCE, 'id': m['id'], 'label': 'Dato de prueba — bancos'},
            'status': 'active', 'createdAt': now, 'updatedAt': now}).inserted_id
        if ok:
            # The transfer is reconciled in both accounts it touches.
            banks = [m['bank']] + ([target] if target else [])
            for bk in banks:
                db.bank_reconciliations.update_one(
                    {'bankAccount': ids[bk], 'voucher': v_id},
                    {'$set': {'reconciled': True, 'statementDate': at_noon(statement_date), 'updatedAt': now},
                     '$setOnInsert': {'bankAccount': ids[bk], 'voucher': v_id, 'createdAt': now}},
                    upsert=True)

    print(f'\nVouchers: {len(movs)} in total (transfers count in both accounts), {new_count} new, {len(movs) - new_count} already existed.')
    print(f"{'Account':32} {'movs':>5} {'inflows':>14} {'outflows':>14} {'final balance':>14} {'reconciled':>11}")
    for b in BANKS:
        x = summary[b['key']]
        print(f"{b['name']:32} {x['n']:>5} {x['in']:>14,.0f} {x['out']:>14,.0f} {balance[b['key']]:>14,.0f} {x['reconciled']:>11}")
    if not apply:
        print('\n(dry-run: nothing was written; use --apply)')


def reverse(db, apply):
    now = datetime.now(timezone.utc)
    active = list(db.vouchers.find({'source.type': SOURCE, 'status': 'active'}))
    print(f'Active test vouchers: {len(active)} → reversed with an inverse accounting note.')
    for v in active:
        if not apply:
            continue
        note = {
            'type': 'nota_contabilidad', 'consecutive': next_consecutive(db, 'nota_contabilidad'),
            'description': f"Reversión comprobante #{v['consecutive']}: retiro de datos de prueba",
            # Same date as the original: with today's date, the current month carried
            # −65M of sales and −13M of expenses that never happened in it.
            'date': v['date'],
            'lines': [{'account': l['account'], 'debit': l['credit'], 'credit': l['debit'], 'description': l.get('description', '')} for l in v['lines']],
            'status': 'active', 'reversedVoucherId': v['_id'], 'createdAt': now, 'updatedAt': now,
        }
        note_id = db.vouchers.insert_one(note).inserted_id
        db.vouchers.update_one({'_id': v['_id']}, {'$set': {'status': 'reversed', 'reversalVoucherId': note_id, 'updatedAt': now}})
    account_numbers = [b['accountNumber'] for b in BANKS]
    print(f"Test bank accounts to deactivate: {db.bank_accounts.count_documents({'accountNumber': {'$in': account_numbers}, 'active': True})}")
    if apply:
        db.bank_accounts.update_many({'accountNumber': {'$in': account_numbers}}, {'$set': {'active': False, 'updatedAt': now}})
    else:
        print('(dry-run: nothing was written; use --apply)')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--apply', action='store_true', help='writes to the database (dry-run by default)')
    ap.add_argument('--dry-run', action='store_true', help='only shows what it would do (default)')
    ap.add_argument('--reversar', dest='reverse', action='store_true', help='reverses the test vouchers and deactivates the accounts')
    ap.add_argument('--uri', default=os.environ.get('MONGODB_URI', 'mongodb://localhost:27017/glamour'))
    ap.add_argument('--db', default=os.environ.get('MONGODB_NAME', 'glamour'))
    args = ap.parse_args()
    apply = args.apply and not args.dry_run
    db = MongoClient(args.uri)[args.db]
    (reverse if args.reverse else seed)(db, apply)


if __name__ == '__main__':
    main()
