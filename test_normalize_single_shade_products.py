"""Tests del script normalize_single_shade_products.py.

Usa mongomock si está disponible; si no, monkeypatchea un stub mínimo sobre
pymongo.MongoClient para no depender de una instancia MongoDB corriendo.
Cubre:
  - producto sin shades no se toca
  - producto con 1 shade sí se migra (branchstocks + barcode_lookup + product)
  - producto con 2+ shades no se toca
  - idempotencia: re-ejecutar sobre un producto ya migrado no genera cambios
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent))

import normalize_single_shade_products as mod


class FakeCursor:
    def __init__(self, docs):
        self._docs = docs

    def limit(self, n):
        if n:
            return FakeCursor(self._docs[:n])
        return self

    def __iter__(self):
        return iter(self._docs)


class FakeCollection:
    """Colección mínima: find/find_one/update_one/delete_many/count_documents."""

    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.deleted = []

    def find(self, query, projection=None):
        return FakeCursor(self._filter(query))

    def find_one(self, query):
        for d in self._filter(query):
            return d
        return None

    def update_one(self, query, update):
        for d in self._filter(query):
            for op, payload in update.items():
                if op == "$set":
                    d.update(payload)
                elif op == "$unset":
                    for k in payload:
                        d.pop(k, None)
            return MagicMock(matched_count=1)
        return MagicMock(matched_count=0)

    def count_documents(self, query):
        return len(self._filter(query))

    def delete_many(self, query):
        before = len(self.docs)
        self.docs = [d for d in self.docs if not self._match(query, d)]
        return MagicMock(deleted_count=before - len(self.docs))

    def _filter(self, query):
        return [d for d in self.docs if self._match(query, d)]

    @staticmethod
    def _match(query, doc):
        for k, v in query.items():
            if isinstance(v, dict) and "$in" in v:
                if doc.get(k) not in v["$in"]:
                    return False
            elif doc.get(k) != v:
                return False
        return True


class FakeDB:
    def __init__(self):
        self.products = FakeCollection()
        self.branchstocks = FakeCollection()
        self.barcode_lookup = FakeCollection()


def _prod_with_single_shade(_id, shade_id, shade_name="Único", stock=10):
    return {
        "_id": _id,
        "name": f"prod-{_id}",
        "brand": "TestBrand",
        "shades": [{"_id": shade_id, "name": shade_name, "stock": stock, "hex": "#FF8C6B"}],
        "stock": 0,
        "reserved": 0,
    }


def _branchstock(_id, product_id, branch, stock, shade_stocks):
    return {
        "_id": _id,
        "product": product_id,
        "branch": branch,
        "stock": stock,
        "reserved": 0,
        "shadeStocks": shade_stocks,
    }


def test_skips_product_with_no_shades():
    db = FakeDB()
    p = {"_id": "p1", "name": "P", "brand": "X", "shades": [], "stock": 5}
    db.products.docs = [p]
    assert mod.plan_product(p, db, apply=True) is None
    assert p["shades"] == []


def test_skips_product_with_multiple_shades():
    db = FakeDB()
    p = {"_id": "p1", "name": "P", "brand": "X", "shades": [{"name": "A"}, {"name": "B"}]}
    db.products.docs = [p]
    assert mod.plan_product(p, db, apply=True) is None
    assert len(p["shades"]) == 2


def test_migrates_single_shade_product():
    db = FakeDB()
    shade_id = "sh1"
    prod_id = "p1"
    p = _prod_with_single_shade(prod_id, shade_id, stock=10)
    db.products.docs = [p]
    bs1 = _branchstock("bs1", prod_id, "garagoa", 2, [{"shadeId": shade_id, "name": "Único", "stock": 8, "reserved": 1}])
    bs2 = _branchstock("bs2", prod_id, "guateque", 0, [{"shadeId": shade_id, "name": "Único", "stock": 5, "reserved": 0}])
    db.branchstocks.docs = [bs1, bs2]
    db.barcode_lookup.docs = [{"shadeId": shade_id, "barcode": "B1"}, {"shadeId": "other", "barcode": "B2"}]

    summary = mod.plan_product(p, db, apply=True)
    assert summary is not None
    assert summary["branches"] == 2
    assert summary["barcode_lookup_deleted"] == 1
    assert summary["total_stock"] == 2 + 8 + 5  # branchstock-level + shadeStock movido
    assert summary["total_reserved"] == 1

    assert p["shades"] == []
    assert p["stock"] == summary["total_stock"]
    assert p["reserved"] == 1

    assert bs1["stock"] == 2 + 8
    assert bs1["reserved"] == 0 + 1
    assert bs1["shadeStocks"] == []
    assert bs2["stock"] == 0 + 5
    assert bs2["shadeStocks"] == []

    remaining_barcodes = [b["barcode"] for b in db.barcode_lookup.docs]
    assert remaining_barcodes == ["B2"]


def test_idempotent_second_run():
    db = FakeDB()
    shade_id = "sh1"
    prod_id = "p1"
    p = _prod_with_single_shade(prod_id, shade_id)
    db.products.docs = [p]
    db.branchstocks.docs = [
        _branchstock("bs1", prod_id, "garagoa", 10, [{"shadeId": shade_id, "name": "Único", "stock": 10, "reserved": 0}])
    ]
    db.barcode_lookup.docs = [{"shadeId": shade_id, "barcode": "B1"}]

    mod.plan_product(p, db, apply=True)
    # Segundo run: el producto ya quedó con shades=[], debe ser ignorado.
    summary = mod.plan_product(p, db, apply=True)
    assert summary is None
    # Y branchstocks sigue intacto (no se duplicó stock).
    assert db.branchstocks.docs[0]["stock"] == 20
    assert db.branchstocks.docs[0]["shadeStocks"] == []


def test_preserves_legacy_stock_when_no_branchstocks():
    """Si el producto no tiene branchstocks, NO se debe pisar Product.Stock
    con cero. El admin aún no migró a multi-sucursal; perderíamos stock."""
    db = FakeDB()
    shade_id = "sh1"
    prod_id = "p1"
    p = _prod_with_single_shade(prod_id, shade_id, stock=7)
    p["stock"] = 25  # stock legacy a preservar
    p["reserved"] = 3
    db.products.docs = [p]
    # branchstocks vacío

    summary = mod.plan_product(p, db, apply=True)
    assert summary is not None
    assert summary["branches"] == 0
    assert summary["total_stock"] == 25
    assert summary["total_reserved"] == 3
    assert p["shades"] == []
    assert p["stock"] == 25
    assert p["reserved"] == 3


def test_overrides_with_branchstock_sum_when_branchstocks_exist():
    """Si hay branchstocks, el stock canónico es la suma de branchstocks[].stock
    (post-migración), no el Product.Stock legacy. Coherente con
    syncProductGlobalStock del backend."""
    db = FakeDB()
    shade_id = "sh1"
    prod_id = "p1"
    p = _prod_with_single_shade(prod_id, shade_id, stock=999)  # legacy inflado
    p["stock"] = 999
    db.products.docs = [p]
    db.branchstocks.docs = [
        _branchstock("bs1", prod_id, "garagoa", 0, [{"shadeId": shade_id, "name": "Único", "stock": 4, "reserved": 0}]),
        _branchstock("bs2", prod_id, "guateque", 0, [{"shadeId": shade_id, "name": "Único", "stock": 6, "reserved": 0}]),
    ]

    summary = mod.plan_product(p, db, apply=True)
    assert summary["total_stock"] == 10  # 4 + 6
    assert p["stock"] == 10


def test_dry_run_does_not_write():
    db = FakeDB()
    shade_id = "sh1"
    prod_id = "p1"
    p = _prod_with_single_shade(prod_id, shade_id, stock=7)
    db.products.docs = [p]
    db.branchstocks.docs = [
        _branchstock("bs1", prod_id, "garagoa", 1, [{"shadeId": shade_id, "name": "Único", "stock": 3, "reserved": 0}])
    ]
    db.barcode_lookup.docs = [{"shadeId": shade_id, "barcode": "B1"}]

    summary = mod.plan_product(p, db, apply=False)
    assert summary is not None
    assert summary["barcode_lookup_deleted"] == 1
    # Nada se escribió
    assert len(p["shades"]) == 1
    assert db.branchstocks.docs[0]["stock"] == 1
    assert db.branchstocks.docs[0]["shadeStocks"][0]["stock"] == 3
    assert len(db.barcode_lookup.docs) == 1


def test_matches_by_name_when_shadeId_differs():
    """branchstocks viejos pueden tener shadeId=None o distinto: match por nombre."""
    db = FakeDB()
    shade_id = "sh1"
    prod_id = "p1"
    p = _prod_with_single_shade(prod_id, shade_id, shade_name="Único")
    db.products.docs = [p]
    db.branchstocks.docs = [
        _branchstock("bs1", prod_id, "garagoa", 0, [{"shadeId": None, "name": "Único", "stock": 4, "reserved": 0}])
    ]
    mod.plan_product(p, db, apply=True)
    assert db.branchstocks.docs[0]["stock"] == 4
    assert db.branchstocks.docs[0]["shadeStocks"] == []


if __name__ == "__main__":
    failures = 0
    tests = [
        test_skips_product_with_no_shades,
        test_skips_product_with_multiple_shades,
        test_migrates_single_shade_product,
        test_idempotent_second_run,
        test_dry_run_does_not_write,
        test_matches_by_name_when_shadeId_differs,
        test_preserves_legacy_stock_when_no_branchstocks,
        test_overrides_with_branchstock_sum_when_branchstocks_exist,
    ]
    for t in tests:
        try:
            t()
            print(f"  OK  {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {e}")
        except Exception as e:
            failures += 1
            print(f"  ERR  {t.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failures}/{len(tests)} pasaron")
    sys.exit(1 if failures else 0)
