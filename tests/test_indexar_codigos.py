import importlib.util
from pathlib import Path
import unittest

RUTA = Path(__file__).resolve().parents[1] / 'scripts' / 'indexar_codigos_embebidos.py'
spec = importlib.util.spec_from_file_location('indexar_codigos_embebidos', RUTA)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def producto(pid, codigo, barcodes=None, tonos=None, nombre=None):
    return {'_id': pid, 'name': nombre or f'P{pid}', 'productCode': codigo,
            'barcodes': barcodes or [], 'shades': tonos or []}


class Planificar(unittest.TestCase):
    def plan(self, productos, indexados=None, codigos=None):
        return mod.planificar(productos, indexados or {}, codigos or {})

    def test_codigo_de_un_tono_queda_atado_al_tono(self):
        p = producto(1, 'A-1', tonos=[{'_id': 't1', 'name': 'Rojo', 'barcodes': ['770001']},
                                      {'_id': 't2', 'name': 'Rosa', 'barcodes': ['770002']}])
        nuevas, saltados, _ = self.plan([p])
        self.assertEqual(sorted((f['barcode'], f.get('shadeId')) for f in nuevas), [('770001', 't1'), ('770002', 't2')])
        self.assertEqual(saltados, [])

    def test_codigo_repetido_en_tonos_o_producto_de_un_tono_va_al_producto(self):
        varios = producto(1, 'A-1', tonos=[{'_id': 't1', 'name': '1', 'barcodes': ['C']},
                                           {'_id': 't2', 'name': '2', 'barcodes': ['C']}])
        uno = producto(2, 'B-1', tonos=[{'_id': 't3', 'name': 'Negro', 'barcodes': ['N']}])
        propio = producto(3, 'C-1', barcodes=['P'], tonos=[{'_id': 't4', 'name': 'x', 'barcodes': ['P']},
                                                           {'_id': 't5', 'name': 'y', 'barcodes': []}])
        nuevas, _, _ = self.plan([varios, uno, propio])
        self.assertEqual(sorted((f['barcode'], 'shadeId' in f) for f in nuevas), [('C', False), ('N', False), ('P', False)])

    def test_tono_sin_id_no_se_ata(self):
        p = producto(1, 'A-1', tonos=[{'name': 'a', 'barcodes': ['X']}, {'_id': 't2', 'name': 'b'}])
        nuevas, _, _ = self.plan([p])
        self.assertEqual(nuevas, [{'barcode': 'X', 'productId': 1}])

    def test_conflictos_se_saltan(self):
        dup_a = producto(1, 'S112', tonos=[{'_id': 'a', 'name': '1', 'barcodes': ['EAN1']}, {'_id': 'b', 'name': '2'}])
        dup_b = producto(2, 'SAMY-117', tonos=[{'_id': 'c', 'name': '1', 'barcodes': ['ean1']}, {'_id': 'd', 'name': '2'}])
        otro = producto(3, 'X-1', barcodes=['YA', 'ya2', 'Z-9'])
        nuevas, saltados, _ = self.plan([dup_a, dup_b, otro], indexados={'YA': 99, 'YA2': 98}, codigos={'Z-9': {7}})
        self.assertEqual(nuevas, [])
        motivos = {c: m for c, _, m in saltados}
        self.assertIn('varios productos', motivos['EAN1'])
        self.assertIn('varios productos', motivos['ean1'])
        self.assertIn('otro producto', motivos['YA'])
        self.assertIn('mayúsculas', motivos['ya2'])
        self.assertIn('productCode', motivos['Z-9'])

    def test_idempotente(self):
        p = producto(1, 'A-1', barcodes=[' 123 ', '123', ''])
        nuevas, _, ya = self.plan([p])
        self.assertEqual(nuevas, [{'barcode': '123', 'productId': 1}])
        nuevas, _, ya = self.plan([p], indexados={'123': 1})
        self.assertEqual((nuevas, ya), ([], 1))

    def test_su_propio_productcode_no_es_conflicto(self):
        p = producto(1, 'A-1', barcodes=['A-1'])
        nuevas, saltados, _ = self.plan([p], codigos={'A-1': {1}})
        self.assertEqual((len(nuevas), saltados), (1, []))


if __name__ == '__main__':
    unittest.main()
