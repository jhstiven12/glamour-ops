#!/usr/bin/env python3
"""Datos de PRUEBA para Contabilidad → Bancos.

Los movimientos de una cuenta bancaria no se guardan aparte: salen de los
comprobantes contables que tocan su código PUC (BankService.Movements). Por eso
este script crea, en este orden:

  1. Una subcuenta PUC de movimiento por banco, hija de 1110 (111005, 111010,
     111015). Así sus movimientos no se mezclan con los reales de 1110.
  2. Las cuentas bancarias, ligadas a esas subcuentas.
  3. Comprobantes desde el 1 de julio hasta hoy: consignaciones, recaudos,
     pagos a proveedores, arriendo, nómina, servicios, comisiones, 4×1000 y
     traslados entre cuentas. Con las mismas reglas que voucher_service
     (cuadrados, una sola columna por línea, cuentas de movimiento) y los
     mismos consecutivos (colección counters).
  4. Marcas de conciliación: julio y agosto conciliados, septiembre a medias.

Todo lo que crea lleva source.type = "prueba_bancos" y la descripción empieza
por "[PRUEBA]". Es idempotente: una segunda corrida no duplica nada.

Los comprobantes son inmutables (regla 3): NO se borran. Para retirarlos del
saldo, --reversar genera la nota contable inversa de cada uno, igual que el
botón «Reversar» del admin, y desactiva las cuentas de prueba.

    python3 ops/scripts/seed_bancos_prueba.py              # dry-run
    python3 ops/scripts/seed_bancos_prueba.py --apply
    python3 ops/scripts/seed_bancos_prueba.py --reversar --apply
"""
import argparse
import os
import random
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from pymongo import MongoClient, ReturnDocument

FUENTE = 'prueba_bancos'
PREFIJO = '[PRUEBA] '
DESDE = date(2026, 7, 1)
BOGOTA = timezone(timedelta(hours=-5))

BANCOS = [
    {'clave': 'bcol', 'puc': '111005', 'pucName': 'Bancolombia ahorros (prueba)',
     'name': 'Bancolombia Ahorros (prueba)', 'bankName': 'Bancolombia',
     'accountNumber': 'PRUEBA-236-000001', 'accountType': 'savings', 'initialBalance': 8_500_000},
    {'clave': 'davi', 'puc': '111010', 'pucName': 'Davivienda corriente (prueba)',
     'name': 'Davivienda Corriente (prueba)', 'bankName': 'Davivienda',
     'accountNumber': 'PRUEBA-457-000002', 'accountType': 'checking', 'initialBalance': 3_200_000},
    {'clave': 'nequi', 'puc': '111015', 'pucName': 'Nequi negocios (prueba)',
     'name': 'Nequi Negocios (prueba)', 'bankName': 'Nequi',
     'accountNumber': 'PRUEBA-300-000003', 'accountType': 'savings', 'initialBalance': 450_000},
]

# Contrapartidas: todas cuentas de movimiento del PUC actual.
CLIENTES, VENTAS, PROVEEDORES = '1305', '4135', '2205'
SERVICIOS, DIVERSOS, SALARIOS = '5135', '5195', '2505'
PUC_BANCO = {b['puc']: b['clave'] for b in BANCOS}
PUC_DE = {b['clave']: b['puc'] for b in BANCOS}
PROVEEDORES_NOMBRES = ['Samy Cosmetics', 'Prosa Colombia', 'Lula Beauty', 'Atenea Profesional', 'Elaya', 'Bloom']


def redondo(v):
    """A la centena, como los valores reales de un extracto en pesos."""
    return float(int(round(v / 100.0)) * 100)


def al_mediodia(d):
    # Mediodía de Bogotá: la fecha no cambia de día al pasar a UTC.
    return datetime(d.year, d.month, d.day, 12, 0, tzinfo=BOGOTA).astimezone(timezone.utc)


def fin_de_mes(d):
    siguiente = date(d.year + (d.month // 12), d.month % 12 + 1, 1)
    return siguiente - timedelta(days=1)


def generar(hasta):
    """Lista cronológica de movimientos. Determinista (semilla fija)."""
    r = random.Random(2026)
    movs = []
    n = defaultdict(int)

    def mov(dia, tipo, banco, descripcion, cuenta, valor, entra, extra=None):
        """entra=True → débito al banco; False → crédito al banco."""
        n[banco] += 1
        valor = redondo(valor)
        puc = next(b['puc'] for b in BANCOS if b['clave'] == banco)
        lineas = [
            {'account': puc, 'debit': valor if entra else 0.0, 'credit': 0.0 if entra else valor, 'description': descripcion},
            {'account': cuenta, 'debit': 0.0 if entra else valor, 'credit': valor if entra else 0.0, 'description': descripcion},
        ]
        movs.append({'dia': dia, 'tipo': tipo, 'banco': banco, 'descripcion': descripcion,
                     'lineas': lineas, 'id': f'{banco}-{dia:%Y%m%d}-{n[banco]:03d}', **(extra or {})})

    d = DESDE
    while d <= hasta:
        habil = d.weekday() < 5
        # Ventas con datáfono: el banco abona casi a diario lo del día anterior.
        if habil:
            mov(d, 'ingreso', 'bcol', f'Abono ventas datáfono {d - timedelta(days=1):%d/%m}', VENTAS, r.uniform(350_000, 1_450_000), True)
        if d.weekday() < 6 and r.random() < 0.55:
            mov(d, 'ingreso', 'nequi', 'Pagos Nequi de clientes tienda', VENTAS, r.uniform(40_000, 320_000), True)
        if habil and r.random() < 0.18:
            mov(d, 'ingreso', 'davi', 'Recaudo cartera cliente mayorista', CLIENTES, r.uniform(600_000, 2_400_000), True)
        # Pagos a proveedores (dos o tres por semana).
        if habil and r.random() < 0.45:
            prov = r.choice(PROVEEDORES_NOMBRES)
            banco = 'davi' if r.random() < 0.6 else 'bcol'
            mov(d, 'egreso', banco, f'Pago factura proveedor {prov}', PROVEEDORES, r.uniform(450_000, 2_100_000), False)
        # Fijos del mes.
        if d.day == 1:
            mov(d, 'egreso', 'bcol', f'Arriendo local Garagoa {d:%m/%Y}', SERVICIOS, 1_800_000, False)
            mov(d, 'egreso', 'bcol', f'Arriendo local Guateque {d:%m/%Y}', SERVICIOS, 1_500_000, False)
        if d.day == 10:
            mov(d, 'egreso', 'davi', f'Servicios públicos {d:%m/%Y}', SERVICIOS, r.uniform(380_000, 520_000), False)
            mov(d, 'egreso', 'davi', f'Internet y telefonía {d:%m/%Y}', SERVICIOS, 189_900, False)
        if d.day in (15, 30):
            mov(d, 'egreso', 'davi', f'Nómina quincena {d:%d/%m/%Y}', SALARIOS, 2_950_000, False)
        # Tesorería: Bancolombia recibe las ventas y fondea la corriente, de
        # donde salen nómina y proveedores; Nequi se barre a fin de mes.
        if d.day in (14, 28):
            mov(d, 'nota_contabilidad', 'bcol', 'Traslado a Davivienda para pagos', PUC_DE['davi'], 6_500_000, False)
        if d.day == 20:
            mov(d, 'nota_contabilidad', 'bcol', 'Traslado a Nequi para caja menor', PUC_DE['nequi'], 300_000, False)
        if d.day == 26:
            mov(d, 'nota_contabilidad', 'nequi', 'Traslado de Nequi a Bancolombia', PUC_DE['bcol'], 2_500_000, False)
        if d.weekday() == 5:
            gasto = r.choice(['Domicilios y mensajería', 'Papelería y bolsas', 'Aseo y cafetería'])
            mov(d, 'egreso', 'nequi', f'{gasto} (caja menor)', DIVERSOS, r.uniform(35_000, 140_000), False)
        if d == fin_de_mes(d):
            for b in BANCOS:
                if b['clave'] != 'nequi':
                    mov(d, 'egreso', b['clave'], f'Cuota de manejo y comisiones {d:%m/%Y}', DIVERSOS, 32_900 if b['clave'] == 'bcol' else 45_600, False)
            movs.append({'gmf': True, 'dia': d})  # 4×1000: se calcula al cerrar el mes
        d += timedelta(days=1)
    return movs


def resolver(movs):
    """Aplica el 4×1000 sobre las salidas reales del mes y evita saldos negativos."""
    saldo = {b['clave']: b['initialBalance'] for b in BANCOS}
    salidas_mes = defaultdict(float)
    out, n_gmf = [], 0
    for m in movs:
        if m.get('gmf'):
            for b in BANCOS:
                base = salidas_mes[(b['clave'], m['dia'].month)]
                if b['clave'] == 'nequi' or base <= 0:
                    continue
                n_gmf += 1
                v = redondo(base * 0.004)
                desc = f'GMF 4x1000 {m["dia"]:%m/%Y}'
                out.append({'dia': m['dia'], 'tipo': 'egreso', 'banco': b['clave'], 'descripcion': desc,
                            'id': f'{b["clave"]}-{m["dia"]:%Y%m%d}-gmf',
                            'lineas': [{'account': b['puc'], 'debit': 0.0, 'credit': v, 'description': desc},
                                       {'account': DIVERSOS, 'debit': v, 'credit': 0.0, 'description': desc}]})
                saldo[b['clave']] -= v
            continue
        banco_linea = m['lineas'][0]
        neto = banco_linea['debit'] - banco_linea['credit']
        if neto < 0 and saldo[m['banco']] + neto < 200_000:
            continue  # sin fondos: en la vida real ese pago se habría aplazado
        saldo[m['banco']] += neto
        if neto < 0:
            salidas_mes[(m['banco'], m['dia'].month)] += -neto
        # Un traslado también abona en la cuenta destino.
        destino = PUC_BANCO.get(m['lineas'][1]['account'])
        if destino:
            saldo[destino] += -neto
        out.append(m)
    return out, saldo


def conciliado(dia, hoy, r):
    if dia <= date(2026, 8, 31):
        return True, fin_de_mes(dia)
    if dia <= date(2026, 9, 15) and r.random() < 0.7:
        return True, date(2026, 9, 15)
    return False, None


def validar(lineas):
    """Las mismas reglas que voucher_service.validateLines."""
    assert len(lineas) >= 2
    for l in lineas:
        assert (l['debit'] > 0) != (l['credit'] > 0), l
    assert abs(sum(l['debit'] for l in lineas) - sum(l['credit'] for l in lineas)) < 0.01


def siguiente(db, tipo):
    doc = db.counters.find_one_and_update({'_id': f'voucher_{tipo}'}, {'$inc': {'seq': 1}},
                                          upsert=True, return_document=ReturnDocument.AFTER)
    return int(doc['seq'])


def sembrar(db, apply):
    ahora = datetime.now(timezone.utc)
    hoy = datetime.now(BOGOTA).date()

    # 1. Subcuentas PUC
    padre = db.accounts.find_one({'code': '1110'})
    if not padre:
        sys.exit('No existe la cuenta PUC 1110 (Bancos): corre primero el seed del PUC.')
    for b in BANCOS:
        existe = db.accounts.find_one({'code': b['puc']})
        print(f"PUC {b['puc']} {b['pucName']}: {'ya existe' if existe else 'se crea'}")
        if apply and not existe:
            db.accounts.insert_one({'code': b['puc'], 'name': b['pucName'], 'type': 'asset', 'level': 6,
                                    'parentCode': '1110', 'acceptsEntries': True, 'active': True,
                                    'createdAt': ahora, 'updatedAt': ahora})

    # 2. Cuentas bancarias
    ids = {}
    for b in BANCOS:
        existe = db.bank_accounts.find_one({'accountNumber': b['accountNumber']})
        print(f"Cuenta {b['name']} ({b['puc']}): {'ya existe' if existe else 'se crea'}")
        if existe:
            ids[b['clave']] = existe['_id']
        elif apply:
            ids[b['clave']] = db.bank_accounts.insert_one({
                'name': b['name'], 'bankName': b['bankName'], 'accountNumber': b['accountNumber'],
                'accountType': b['accountType'], 'pucCode': b['puc'], 'initialBalance': float(b['initialBalance']),
                'active': True, 'createdAt': ahora, 'updatedAt': ahora}).inserted_id

    # 3. Comprobantes + 4. conciliación
    movs, saldo = resolver(generar(hoy))
    ya = {v['source']['id'] for v in db.vouchers.find({'source.type': FUENTE}, {'source.id': 1})}
    r = random.Random(7)
    resumen = defaultdict(lambda: {'n': 0, 'entra': 0.0, 'sale': 0.0, 'conc': 0})
    nuevos = 0
    for m in movs:
        validar(m['lineas'])
        res = resumen[m['banco']]
        res['n'] += 1
        banco_linea = m['lineas'][0]
        res['entra'] += banco_linea['debit']
        res['sale'] += banco_linea['credit']
        ok, extracto = conciliado(m['dia'], hoy, r)
        res['conc'] += ok
        destino = PUC_BANCO.get(m['lineas'][1]['account'])
        if destino:
            resumen[destino]['n'] += 1
            resumen[destino]['entra'] += banco_linea['credit']
            resumen[destino]['conc'] += ok
        if m['id'] in ya:
            continue
        nuevos += 1
        if not apply:
            continue
        v_id = db.vouchers.insert_one({
            'type': m['tipo'], 'consecutive': siguiente(db, m['tipo']),
            'description': PREFIJO + m['descripcion'], 'date': al_mediodia(m['dia']),
            'lines': m['lineas'], 'source': {'type': FUENTE, 'id': m['id'], 'label': 'Dato de prueba — bancos'},
            'status': 'active', 'createdAt': ahora, 'updatedAt': ahora}).inserted_id
        if ok:
            # El traslado se concilia en las dos cuentas que toca.
            bancos = [m['banco']] + ([destino] if destino else [])
            for bc in bancos:
                db.bank_reconciliations.update_one(
                    {'bankAccount': ids[bc], 'voucher': v_id},
                    {'$set': {'reconciled': True, 'statementDate': al_mediodia(extracto), 'updatedAt': ahora},
                     '$setOnInsert': {'bankAccount': ids[bc], 'voucher': v_id, 'createdAt': ahora}},
                    upsert=True)

    print(f'\nComprobantes: {len(movs)} en total (los traslados cuentan en las dos cuentas), {nuevos} nuevos, {len(movs) - nuevos} ya existían.')
    print(f"{'Cuenta':32} {'movs':>5} {'entradas':>14} {'salidas':>14} {'saldo final':>14} {'conciliados':>11}")
    for b in BANCOS:
        x = resumen[b['clave']]
        print(f"{b['name']:32} {x['n']:>5} {x['entra']:>14,.0f} {x['sale']:>14,.0f} {saldo[b['clave']]:>14,.0f} {x['conc']:>11}")
    if not apply:
        print('\n(dry-run: no se escribió nada; usa --apply)')


def reversar(db, apply):
    ahora = datetime.now(timezone.utc)
    activos = list(db.vouchers.find({'source.type': FUENTE, 'status': 'active'}))
    print(f'Comprobantes de prueba activos: {len(activos)} → se reversan con nota contable inversa.')
    for v in activos:
        if not apply:
            continue
        nota = {
            'type': 'nota_contabilidad', 'consecutive': siguiente(db, 'nota_contabilidad'),
            'description': f"Reversión comprobante #{v['consecutive']}: retiro de datos de prueba",
            # Misma fecha del original: con la de hoy, el mes en curso cargaba
            # −65M de ventas y −13M de gastos que nunca ocurrieron en él.
            'date': v['date'],
            'lines': [{'account': l['account'], 'debit': l['credit'], 'credit': l['debit'], 'description': l.get('description', '')} for l in v['lines']],
            'status': 'active', 'reversedVoucherId': v['_id'], 'createdAt': ahora, 'updatedAt': ahora,
        }
        nota_id = db.vouchers.insert_one(nota).inserted_id
        db.vouchers.update_one({'_id': v['_id']}, {'$set': {'status': 'reversed', 'reversalVoucherId': nota_id, 'updatedAt': ahora}})
    cuentas = [b['accountNumber'] for b in BANCOS]
    print(f"Cuentas bancarias de prueba a desactivar: {db.bank_accounts.count_documents({'accountNumber': {'$in': cuentas}, 'active': True})}")
    if apply:
        db.bank_accounts.update_many({'accountNumber': {'$in': cuentas}}, {'$set': {'active': False, 'updatedAt': ahora}})
    else:
        print('(dry-run: no se escribió nada; usa --apply)')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--apply', action='store_true', help='escribe en la base (por defecto dry-run)')
    ap.add_argument('--dry-run', action='store_true', help='sólo muestra lo que haría (por defecto)')
    ap.add_argument('--reversar', action='store_true', help='reversa los comprobantes de prueba y desactiva las cuentas')
    ap.add_argument('--uri', default=os.environ.get('MONGODB_URI', 'mongodb://localhost:27017/glamour'))
    ap.add_argument('--db', default=os.environ.get('MONGODB_NAME', 'glamour'))
    args = ap.parse_args()
    apply = args.apply and not args.dry_run
    db = MongoClient(args.uri)[args.db]
    (reversar if args.reversar else sembrar)(db, apply)


if __name__ == '__main__':
    main()
