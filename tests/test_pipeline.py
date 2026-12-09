"""Pruebas automatizadas: python -m unittest discover tests"""
import datetime as dt
import gzip
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import lsw  # noqa: E402
from districts import DISTRICTS  # noqa: E402

RAW = json.loads(gzip.decompress((ROOT / "tests/fixtures/raw_sample.json.gz").read_bytes()))
OFFICIAL = json.loads((ROOT / "pipeline/official.json").read_text(encoding="utf-8"))


def run_time_of(raw):
    return dt.datetime.fromisoformat(raw["_requested_at"])


class TestDistricts(unittest.TestCase):
    def test_50_unicos(self):
        self.assertEqual(len(DISTRICTS), 50)
        self.assertEqual(len({d[0] for d in DISTRICTS}), 50)
        self.assertEqual(len({d[6] for d in DISTRICTS}), 50)
        self.assertEqual(sum(d[2] == "Callao" for d in DISTRICTS), 7)

    def test_puntos_dentro_de_su_distrito(self):
        src = ROOT / "raw/lima_osm.geojson"
        if not src.exists():
            self.skipTest("capa de límites no descargada")
        out = ROOT / "raw/_geo_test.json"
        checks = lsw.build_geo(src, out)
        self.assertTrue(all(checks.values()))
        self.assertEqual(len(json.loads(out.read_text())["features"]), 50)
        out.unlink()


class TestAnalisis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.hist = lsw.analyse(RAW, OFFICIAL, {}, run_time_of(RAW))

    def test_una_fila_por_distrito(self):
        self.assertEqual(len(self.data["distritos"]), 50)

    def test_rangos_fisicos(self):
        for d in self.data["distritos"]:
            for v in d["pronostico"].values():
                self.assertTrue(v is None or v >= 0)
            for blk in d["prob_ens"].values():
                for p in blk.values():
                    self.assertTrue(0 <= p <= 100)
            self.assertIn(d["semaforo"], ("verde", "amarillo", "naranja", "rojo", "gris"))
            self.assertTrue(all(0 <= p <= 100 for p in d["horario"]["ens_prob"]))

    def test_probabilidades_monotonas(self):
        for d in self.data["distritos"]:
            for blk in d["prob_ens"].values():
                vals = [blk[str(t)] for t in lsw.THRESH]
                self.assertEqual(vals, sorted(vals, reverse=True))

    def test_observado_separado_de_pronostico(self):
        d = self.data["distritos"][0]
        self.assertIn("estimado_24h_previas", d)
        self.assertIn("pronostico", d)
        self.assertIn("Precipitación observada en estaciones", self.data["calidad"]["no_disponible"])

    def test_historial_no_sobrescribe(self):
        h = self.hist
        later = run_time_of(RAW) + dt.timedelta(hours=1)
        data2 = json.loads(json.dumps(self.data))
        data2["generado"] = later.isoformat(timespec="seconds")
        h2 = lsw.update_history(h, data2, RAW)
        self.assertEqual(len(h2["corridas"]), 2)
        self.assertEqual(h2["corridas"][0], h["corridas"][0])

    def test_sin_datos_no_publica(self):
        raw = dict(RAW, forecast=None)
        with self.assertRaises(SystemExit):
            lsw.analyse(raw, OFFICIAL, {}, run_time_of(RAW))

    def test_semaforo_rojo(self):
        raw = json.loads(json.dumps(RAW))
        for e in raw["ensemble"]:
            for k, v in e["hourly"].items():
                if k.startswith("precipitation"):
                    e["hourly"][k] = [None if x is None else 2.0 for x in v]
        data, _ = lsw.analyse(raw, OFFICIAL, {}, run_time_of(raw))
        self.assertTrue(all(d["semaforo"] == "rojo" for d in data["distritos"]))


class TestParsers(unittest.TestCase):
    def test_cpc(self):
        w = lsw.parse_cpc_weekly(RAW["cpc_weekly"])
        self.assertGreater(len(w), 100)
        self.assertIn("n12a", w[-1])
        self.assertGreater(len(lsw.parse_oni(RAW["oni"])), 100)
        self.assertGreater(len(lsw.icen_proxy(lsw.parse_cpc_monthly(RAW["cpc_monthly"]))), 100)


if __name__ == "__main__":
    unittest.main()
