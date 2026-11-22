import importlib.util
from pathlib import Path
import unittest

PATH = Path(__file__).resolve().parents[1] / 'scripts' / 'index_embedded_barcodes.py'
spec = importlib.util.spec_from_file_location('index_embedded_barcodes', PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def product(pid, code, barcodes=None, shades=None, name=None):
    return {'_id': pid, 'name': name or f'P{pid}', 'productCode': code,
            'barcodes': barcodes or [], 'shades': shades or []}


class Plan(unittest.TestCase):
    def plan(self, products, indexed=None, codes=None):
        return mod.plan(products, indexed or {}, codes or {})

    def test_single_shade_code_is_bound_to_the_shade(self):
        p = product(1, 'A-1', shades=[{'_id': 't1', 'name': 'Rojo', 'barcodes': ['770001']},
                                      {'_id': 't2', 'name': 'Rosa', 'barcodes': ['770002']}])
        new_rows, skipped, _ = self.plan([p])
        self.assertEqual(sorted((f['barcode'], f.get('shadeId')) for f in new_rows), [('770001', 't1'), ('770002', 't2')])
        self.assertEqual(skipped, [])

    def test_code_repeated_in_shades_or_single_shade_product_goes_to_the_product(self):
        several = product(1, 'A-1', shades=[{'_id': 't1', 'name': '1', 'barcodes': ['C']},
                                            {'_id': 't2', 'name': '2', 'barcodes': ['C']}])
        single = product(2, 'B-1', shades=[{'_id': 't3', 'name': 'Negro', 'barcodes': ['N']}])
        own = product(3, 'C-1', barcodes=['P'], shades=[{'_id': 't4', 'name': 'x', 'barcodes': ['P']},
                                                        {'_id': 't5', 'name': 'y', 'barcodes': []}])
        new_rows, _, _ = self.plan([several, single, own])
        self.assertEqual(sorted((f['barcode'], 'shadeId' in f) for f in new_rows), [('C', False), ('N', False), ('P', False)])

    def test_shade_without_id_is_not_bound(self):
        p = product(1, 'A-1', shades=[{'name': 'a', 'barcodes': ['X']}, {'_id': 't2', 'name': 'b'}])
        new_rows, _, _ = self.plan([p])
        self.assertEqual(new_rows, [{'barcode': 'X', 'productId': 1}])

    def test_conflicts_are_skipped(self):
        dup_a = product(1, 'S112', shades=[{'_id': 'a', 'name': '1', 'barcodes': ['EAN1']}, {'_id': 'b', 'name': '2'}])
        dup_b = product(2, 'SAMY-117', shades=[{'_id': 'c', 'name': '1', 'barcodes': ['ean1']}, {'_id': 'd', 'name': '2'}])
        other = product(3, 'X-1', barcodes=['YA', 'ya2', 'Z-9'])
        new_rows, skipped, _ = self.plan([dup_a, dup_b, other], indexed={'YA': 99, 'YA2': 98}, codes={'Z-9': {7}})
        self.assertEqual(new_rows, [])
        reasons = {c: m for c, _, m in skipped}
        self.assertIn('several active products', reasons['EAN1'])
        self.assertIn('several active products', reasons['ean1'])
        self.assertIn('another product', reasons['YA'])
        self.assertIn('only in case', reasons['ya2'])
        self.assertIn('productCode', reasons['Z-9'])

    def test_idempotent(self):
        p = product(1, 'A-1', barcodes=[' 123 ', '123', ''])
        new_rows, _, already = self.plan([p])
        self.assertEqual(new_rows, [{'barcode': '123', 'productId': 1}])
        new_rows, _, already = self.plan([p], indexed={'123': 1})
        self.assertEqual((new_rows, already), ([], 1))

    def test_its_own_product_code_is_not_a_conflict(self):
        p = product(1, 'A-1', barcodes=['A-1'])
        new_rows, skipped, _ = self.plan([p], codes={'A-1': {1}})
        self.assertEqual((len(new_rows), skipped), (1, []))


if __name__ == '__main__':
    unittest.main()
