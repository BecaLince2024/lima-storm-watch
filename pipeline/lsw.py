"""LIMA STORM WATCH — pipeline de extracción, validación y análisis.

Solo usa la biblioteca estándar de Python (corre igual en GitHub Actions,
cron o local). Uso:

    python pipeline/lsw.py --site site            # corrida completa
    python pipeline/lsw.py --site site --offline  # reprocesa la última respuesta cruda

Fuentes automáticas: Open-Meteo (forecast, ensemble, marine), NOAA CPC
(índices Niño semanales, mensuales y ONI), ENFEN y SENAMHI (raspado
best-effort de sus portales para el estado oficial; si falla se conserva el
último estado verificado y se declara la falla).
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import math
import re
import statistics
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from districts import DISTRICTS, PRIORITY  # noqa: E402

TZ = dt.timezone(dt.timedelta(hours=-5))  # America/Lima (sin horario de verano)
UA = "LimaStormWatch/1.0 (+https://github.com/; monitoreo meteorológico ciudadano)"
DET_MODELS = {
    "ecmwf_ifs": ("ECMWF IFS", "9 km", "cada 6 h"),
    "gfs_seamless": ("GFS (NOAA)", "13–25 km", "cada 6 h"),
    "icon_seamless": ("ICON (DWD)", "13 km", "cada 6 h"),
    "jma_seamless": ("JMA GSM", "20–55 km", "cada 6 h"),
}
ENS_MODELS = {
    "ecmwf_ifs025_ensemble": ("ECMWF ENS", "25 km", 51),
    "ncep_gefs025": ("GEFS (NOAA)", "25 km", 31),
    "icon_seamless_eps": ("ICON-EPS", "13–26 km", 40),
}
ENS_QUERY = "ecmwf_ifs025,gfs025,icon_seamless"
THRESH = [0.1, 0.5, 1, 3, 5, 10]
LOG: list[dict] = []


def log(level: str, source: str, msg: str) -> None:
    LOG.append({"t": now_lima().isoformat(timespec="seconds"), "nivel": level, "fuente": source, "msg": msg})
    print(f"[{level}] {source}: {msg}", file=sys.stderr)


def now_lima() -> dt.datetime:
    return dt.datetime.now(TZ)


# ---------------------------------------------------------------- red
def http_get(url: str, *, tries: int = 3, timeout: int = 60, as_json: bool = True):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            text = raw.decode("utf-8", "replace")
            return json.loads(text) if as_json else text
        except Exception as e:  # reintento con espera exponencial
            last = e
            time.sleep(2 ** i * 2)
    raise RuntimeError(f"{url[:90]}… → {last}")


def om_url(base: str, **params) -> str:
    return base + "?" + urllib.parse.urlencode(params, safe=",")


# ---------------------------------------------------------------- geometría
def point_in_ring(x: float, y: float, ring) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-15) + xi:
            inside = not inside
        j = i
    return inside


def point_in_geom(lon: float, lat: float, geom) -> bool:
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    for poly in polys:
        if point_in_ring(lon, lat, poly[0]) and not any(point_in_ring(lon, lat, h) for h in poly[1:]):
            return True
    return False


def build_geo(src: Path, out: Path) -> dict:
    """Recorta límites OSM (admin_level 8) de Lima y Callao, une por UBIGEO, redondea y valida los 50 puntos."""
    data = json.loads(src.read_text(encoding="utf-8"))
    by_ubigeo = {f["properties"].get("pe:ubigeo"): f for f in data["features"]
                 if f["properties"].get("@id", "").startswith("relation") and f.get("geometry")}

    def rnd(c):
        return [rnd(x) for x in c] if isinstance(c[0], list) else [round(c[0], 4), round(c[1], 4)]

    feats, checks = [], {}
    for did, name, *_rest, lat, lon, ubigeo in DISTRICTS:
        f = by_ubigeo.get(ubigeo)
        if f is None:
            raise SystemExit(f"Distrito sin polígono: {name} ({ubigeo})")
        checks[did] = point_in_geom(lon, lat, f["geometry"])
        feats.append({"type": "Feature", "properties": {"id": did, "ubigeo": ubigeo},
                      "geometry": {"type": f["geometry"]["type"], "coordinates": rnd(f["geometry"]["coordinates"])}})
    bad = [k for k, v in checks.items() if not v]
    if bad:
        raise SystemExit(f"Puntos fuera de su distrito: {bad}")
    if len(feats) != 50:
        raise SystemExit("La capa de límites no tiene 50 distritos.")
    geo = {"type": "FeatureCollection",
           "fuente": "Límites distritales © colaboradores de OpenStreetMap (ODbL), unidos por UBIGEO INEI",
           "features": feats}
    out.write_text(json.dumps(geo, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return checks


# ---------------------------------------------------------------- extracción
def lats_lons(points):
    return ",".join(f"{p[0]:.4f}" for p in points), ",".join(f"{p[1]:.4f}" for p in points)


def fetch_all(raw_dir: Path) -> dict:
    pts = [(d[4], d[5]) for d in DISTRICTS]
    la, lo = lats_lons(pts)
    jm = next(d for d in DISTRICTS if d[0] == "jesus-maria")
    cells = sorted({cell25(p) for p in pts})
    cla, clo = lats_lons(cells)
    req = {
        "forecast": om_url("https://api.open-meteo.com/v1/forecast", latitude=la, longitude=lo, timezone="America/Lima",
                           past_days=1, forecast_days=7,
                           current="temperature_2m,relative_humidity_2m,dew_point_2m,apparent_temperature,precipitation,weather_code,cloud_cover,is_day,wind_speed_10m,wind_direction_10m,wind_gusts_10m,pressure_msl",
                           hourly="temperature_2m,relative_humidity_2m,dew_point_2m,precipitation,precipitation_probability,weather_code,cloud_cover,wind_speed_10m,wind_direction_10m,wind_gusts_10m"),
        "models": om_url("https://api.open-meteo.com/v1/forecast", latitude=la, longitude=lo, timezone="America/Lima",
                         forecast_days=7, hourly="precipitation", models=",".join(DET_MODELS)),
        "ensemble": om_url("https://ensemble-api.open-meteo.com/v1/ensemble", latitude=cla, longitude=clo,
                           timezone="America/Lima", forecast_days=7, hourly="precipitation", models=ENS_QUERY),
        "atmos": om_url("https://api.open-meteo.com/v1/forecast", latitude=jm[4], longitude=jm[5], timezone="America/Lima",
                        past_days=2, forecast_days=4, models="gfs_seamless",
                        hourly="temperature_2m,relative_humidity_2m,dew_point_2m,pressure_msl,cape,convective_inhibition,lifted_index,boundary_layer_height,total_column_integrated_water_vapour,cloud_cover_low,cloud_cover_mid,cloud_cover_high,temperature_925hPa,temperature_850hPa,temperature_700hPa,temperature_500hPa,relative_humidity_925hPa,relative_humidity_850hPa,relative_humidity_700hPa,relative_humidity_500hPa,wind_speed_925hPa,wind_speed_850hPa,wind_speed_700hPa,wind_speed_500hPa,wind_direction_850hPa,wind_direction_500hPa,geopotential_height_850hPa,geopotential_height_500hPa,vertical_velocity_700hPa"),
        "marine": om_url("https://marine-api.open-meteo.com/v1/marine", latitude=-12.10, longitude=-77.30,
                         timezone="America/Lima", past_days=60, forecast_days=7,
                         hourly="sea_surface_temperature,wave_height,sea_level_height_msl"),
    }
    texts = {
        "cpc_weekly": "https://www.cpc.ncep.noaa.gov/data/indices/wksst9120.for",
        "cpc_monthly": "https://www.cpc.ncep.noaa.gov/data/indices/sstoi.indices",
        "oni": "https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt",
    }
    out, status = {"_requested_at": now_lima().isoformat(timespec="seconds")}, {}
    for k, url in {**req, **texts}.items():
        t0 = time.time()
        try:
            out[k] = http_get(url, as_json=k in req)
            if isinstance(out[k], dict) and out[k].get("error"):
                raise RuntimeError(out[k].get("reason"))
            status[k] = {"ok": True, "segundos": round(time.time() - t0, 1), "url": url.split("?")[0]}
        except Exception as e:
            out[k] = None
            status[k] = {"ok": False, "error": str(e)[:200], "url": url.split("?")[0]}
            log("ERROR", k, str(e)[:200])
    out["_status"] = status
    out["_cells"] = cells
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "latest.json.gz").write_bytes(gzip.compress(json.dumps(out).encode()))
    return out


def cell25(p):
    return (round(round(p[0] / 0.25) * 0.25, 2), round(round(p[1] / 0.25) * 0.25, 2))


# ---------------------------------------------------------------- oficiales
def scrape_official(official: dict) -> dict:
    """Intenta actualizar el estado ENFEN y avisos SENAMHI. Nunca inventa: si falla, conserva lo verificado."""
    off = json.loads(json.dumps(official))
    chk = off.setdefault("verificacion", {})
    try:
        html = http_get("https://enfen.imarpe.gob.pe/downloads/comunicados/", as_json=False, tries=2, timeout=40)
        m = re.search(r"COMUNICADO OFICIAL ENFEN N[°º]\s*(\d+)\s*-\s*(\d{4}).{0,80}?(\d{1,2}\s+\w+\s+\d{4})", html, re.S | re.I)
        st = re.search(r"(Alerta|Vigilancia|No Activo)[^<]{0,25}(El Ni[ñn]o|La Ni[ñn]a)\s+Coster[oa]", html, re.I)
        if m:
            num = f"{int(m.group(1)):02d}-{m.group(2)}"
            if num != off["enfen"].get("comunicado"):
                off["enfen"]["comunicado"] = num
                off["enfen"]["fecha"] = m.group(3)
                off["enfen"]["titular"] = "Nuevo comunicado detectado automáticamente; revisar el texto oficial."
                off["enfen"]["cambio"] = True
            if st:
                off["enfen"]["estado"] = f"{st.group(1).title()} de {st.group(2).replace('n','ñ') if 'ni' in st.group(2).lower() else st.group(2)} Costero"
        chk["enfen"] = {"ok": bool(m), "t": now_lima().isoformat(timespec="minutes")}
    except Exception as e:
        chk["enfen"] = {"ok": False, "t": now_lima().isoformat(timespec="minutes"), "error": str(e)[:160]}
    try:
        html = http_get("https://www.senamhi.gob.pe/?p=aviso-meteorologico", as_json=False, tries=2, timeout=40)
        found = []
        for m in re.finditer(r"Aviso\s+(?:Meteorol[óo]gico\s+)?N[°º.]*\s*(\d{2,4})[^<]{0,160}", html, re.I):
            txt = re.sub(r"\s+", " ", m.group(0)).strip()
            if re.search(r"Lima|Callao|costa central", txt, re.I):
                found.append(txt[:200])
        chk["senamhi"] = {"ok": True, "t": now_lima().isoformat(timespec="minutes"), "menciones_lima": found[:6]}
    except Exception as e:
        chk["senamhi"] = {"ok": False, "t": now_lima().isoformat(timespec="minutes"), "error": str(e)[:160]}
    # Avisos cuya vigencia ya terminó pasan al historial
    today = now_lima().date().isoformat()
    still, ended = [], off.setdefault("avisos_finalizados", [])
    for a in off.get("avisos_vigentes", []):
        (still if a.get("fin", "9999") >= today else ended).append(a)
    off["avisos_vigentes"] = still
    return off


# ---------------------------------------------------------------- utilidades
def r1(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(x, 1)


def r2(x):
    return None if x is None else round(x, 2)


def pct(vals, q):
    v = sorted(vals)
    if not v:
        return None
    k = (len(v) - 1) * q
    f, c = math.floor(k), math.ceil(k)
    return v[f] + (v[c] - v[f]) * (k - f)


def ssum(a):
    vals = [x for x in a if x is not None]
    return sum(vals) if vals else None


def valid_hour(times, now):
    """Índice de la hora actual (redondeada hacia abajo) en la serie horaria local."""
    key = now.strftime("%Y-%m-%dT%H:00")
    return times.index(key) if key in times else None


def parse_cpc_weekly(txt):
    rows = []
    for line in txt.splitlines():
        m = re.match(r"\s*(\d{2}[A-Z]{3}\d{4})\s+([-\d.\s]+)$", line)
        if not m:
            continue
        nums = [float(x) for x in re.findall(r"-?\d+\.\d", m.group(2))]
        if len(nums) >= 8:
            d = dt.datetime.strptime(m.group(1).title(), "%d%b%Y").date().isoformat()
            rows.append({"semana": d, "n12": nums[0], "n12a": nums[1], "n3": nums[2], "n3a": nums[3],
                         "n34": nums[4], "n34a": nums[5], "n4": nums[6], "n4a": nums[7]})
    return rows


def parse_cpc_monthly(txt):
    rows = []
    for line in txt.splitlines()[1:]:
        p = line.split()
        if len(p) >= 10:
            rows.append({"y": int(p[0]), "m": int(p[1]), "n12": float(p[2]), "n12a": float(p[3]), "n34a": float(p[9])})
    return rows


def parse_oni(txt):
    rows = []
    for line in txt.splitlines()[1:]:
        p = line.split()
        if len(p) == 4:
            rows.append({"seas": p[0], "y": int(p[1]), "anom": float(p[3])})
    return rows


def icen_proxy(monthly):
    """Media móvil de 3 meses de la anomalía Niño 1+2 de CPC (OISST). Aproximación, NO el ICEN oficial (ERSST, IGP)."""
    out = []
    for i in range(1, len(monthly) - 1):
        a = (monthly[i - 1]["n12a"] + monthly[i]["n12a"] + monthly[i + 1]["n12a"]) / 3
        out.append({"y": monthly[i]["y"], "m": monthly[i]["m"], "v": round(a, 2)})
    return out


def icen_cat(v):
    if v is None:
        return "N/D"
    for lim, name in ((3.0, "Cálido extraordinario"), (1.7, "Cálido fuerte"), (1.0, "Cálido moderado"), (0.4, "Cálido débil"),
                      (-1.0, "Neutro"), (-1.2, "Frío débil"), (-1.4, "Frío moderado")):
        if v > lim if lim > 0 else v >= lim:
            return name
    return "Frío fuerte"


# ---------------------------------------------------------------- análisis
def analyse(raw: dict, official: dict, history: dict, run_time: dt.datetime) -> tuple[dict, dict]:
    fc, md, en = raw.get("forecast"), raw.get("models"), raw.get("ensemble")
    fc = fc if isinstance(fc, list) else ([fc] if fc else None)
    md = md if isinstance(md, list) else ([md] if md else None)
    en = en if isinstance(en, list) else ([en] if en else None)
    cells = [tuple(c) for c in raw.get("_cells", [])]
    if not fc or len(fc) != len(DISTRICTS):
        raise SystemExit("Pronóstico base no disponible: no se publica una corrida sin datos reales.")

    times = fc[0]["hourly"]["time"]
    i0 = valid_hour(times, run_time)
    if i0 is None:
        raise SystemExit("La serie horaria no contiene la hora actual de Lima: datos desactualizados.")
    hz = {"h6": 6, "h24": 24, "h72": 72, "d7": len(times) - i0}
    ens_by_cell = {}
    if en and len(en) == len(cells):
        for c, e in zip(cells, en):
            groups = {}
            for k, v in e["hourly"].items():
                if not k.startswith("precipitation"):
                    continue
                model = next((m for m in ENS_MODELS if k.endswith(m)), None)
                if model:
                    groups.setdefault(model, []).append(v)
            ens_by_cell[c] = {"time": e["hourly"]["time"], "groups": groups}

    cell_members: dict = {}
    for d in DISTRICTS:
        cell_members.setdefault(cell25((d[4], d[5])), []).append(d[1])

    out_d, heat, ens_member_counts = [], [], {}
    for idx, d in enumerate(DISTRICTS):
        did, name, prov, zone, lat, lon, _g = d
        f = fc[idx]
        h, cur = f["hourly"], f.get("current", {})
        pr = h["precipitation"]
        past24 = ssum(pr[max(0, i0 - 24):i0])
        best = {k: ssum(pr[i0:i0 + n]) for k, n in hz.items()}
        maxint = max((x for x in pr[i0:i0 + 72] if x is not None), default=None)
        # multimodelo determinista
        mod = {}
        if md and len(md) == len(DISTRICTS):
            mh = md[idx]["hourly"]
            j0 = mh["time"].index(times[i0]) if times[i0] in mh["time"] else None
            for m in DET_MODELS:
                ser = mh.get(f"precipitation_{m}")
                if ser and j0 is not None and any(x is not None for x in ser[j0:j0 + 24]):
                    mod[m] = {"h6": r2(ssum(ser[j0:j0 + 6])), "h24": r2(ssum(ser[j0:j0 + 24])), "h72": r2(ssum(ser[j0:j0 + 72])),
                              "d7": r2(ssum(ser[j0:])), "max": r2(max((x for x in ser[j0:j0 + 72] if x is not None), default=0)),
                              "inicio": next((mh["time"][j0 + k] for k, x in enumerate(ser[j0:j0 + 72]) if x and x >= 0.1), None),
                              "serie": [r2(x) for x in ser[j0:j0 + 72]]}
        # ensamble
        cell = cell25((lat, lon))
        ens = ens_by_cell.get(cell)
        probs, perc, hourly_prob, ens_mean, ens_p10, ens_p90 = {}, {}, [], [], [], []
        if ens and times[i0] in ens["time"]:
            k0 = ens["time"].index(times[i0])
            members = [m for g in ens["groups"].values() for m in g if any(x is not None for x in m[k0:k0 + 24])]
            for g, ms in ens["groups"].items():
                ens_member_counts[g] = len([m for m in ms if any(x is not None for x in m[k0:k0 + 24])])
            if members:
                for key, n in (("h6", 6), ("h24", 24), ("h72", 72)):
                    acc = [ssum(m[k0:k0 + n]) or 0 for m in members]
                    probs[key] = {str(t): round(100 * sum(a >= t for a in acc) / len(acc)) for t in THRESH}
                    perc[key] = {q: r2(pct(acc, v)) for q, v in (("p10", .1), ("p25", .25), ("p50", .5), ("p75", .75), ("p90", .9))}
                    perc[key].update({"min": r2(min(acc)), "max": r2(max(acc)), "media": r2(statistics.fmean(acc)),
                                      "de": r2(statistics.pstdev(acc))})
                for k in range(k0, min(k0 + 168, len(ens["time"]))):
                    vals = [m[k] for m in members if k < len(m) and m[k] is not None]
                    if vals:
                        hourly_prob.append(round(100 * sum(v >= 0.1 for v in vals) / len(vals)))
                        ens_mean.append(r2(statistics.fmean(vals)))
                        ens_p10.append(r2(pct(vals, .1)))
                        ens_p90.append(r2(pct(vals, .9)))
                n_members = len(members)
            else:
                n_members = 0
        else:
            n_members = 0
        heat.append(hourly_prob[:72])
        # hora de inicio y ventana de mayor riesgo
        start = None
        for k in range(min(72, len(hourly_prob))):
            if hourly_prob[k] >= 30 or (pr[i0 + k] or 0) >= 0.1:
                start = times[i0 + k]
                break
        win = None
        if hourly_prob:
            sc = [sum(hourly_prob[k:k + 6]) for k in range(0, max(1, min(72, len(hourly_prob)) - 5))]
            kmax = max(range(len(sc)), key=sc.__getitem__)
            if sc[kmax] / 6 >= 10:
                win = {"desde": times[i0 + kmax], "hasta": times[min(i0 + kmax + 6, len(times) - 1)], "prob_media": round(sc[kmax] / 6)}
        # semáforo analítico
        p24 = probs.get("h24", {})
        p72 = probs.get("h72", {})
        m24 = [v["h24"] for v in mod.values() if v["h24"] is not None]
        m72 = [v["h72"] for v in mod.values() if v["h72"] is not None]
        reasons = []
        if not p24 and len(m24) < 2:
            level = "gris"
            reasons.append("Sin ensamble ni suficientes modelos para clasificar.")
        elif p24.get("10", 0) >= 30 or sum(x >= 10 for x in m24) >= 2:
            level = "rojo"
            reasons.append(f"P(≥10 mm/24 h) = {p24.get('10', 0)} % o ≥2 modelos con ≥10 mm.")
        elif p24.get("3", 0) >= 40 or sum(x >= 3 for x in m24) >= 2:
            level = "naranja"
            reasons.append(f"P(≥3 mm/24 h) = {p24.get('3', 0)} % o ≥2 modelos con ≥3 mm.")
        elif p24.get("0.5", 0) >= 30 or p72.get("1", 0) >= 30 or any(x >= 1 for x in m72) or p72.get("0.1", 0) >= 50:
            level = "amarillo"
            reasons.append(f"P(≥0,5 mm/24 h) = {p24.get('0.5', 0)} %, P(≥0,1 mm/72 h) = {p72.get('0.1', 0)} %"
                           + (f", máx. modelo 72 h = {max(m72):.1f} mm" if m72 else "") + ".")
        else:
            level = "verde"
            reasons.append(f"P(≥0,1 mm/72 h) = {p72.get('0.1', 0)} %; ningún modelo supera 1 mm en 72 h.")
        # confianza: acuerdo entre modelos y dispersión del ensamble
        spread = perc.get("h72", {}).get("de")
        wet = sum(x >= 0.5 for x in m72)
        agree = len(m72) >= 3 and (wet == 0 or wet == len(m72))
        if level == "gris":
            conf = "insuficiente"
        elif agree and (spread is None or spread < 1) and n_members >= 50:
            conf = "alta"
        elif len(m72) >= 2 and n_members >= 30:
            conf = "media"
        else:
            conf = "baja"
        out_d.append({
            "id": did, "nombre": name, "provincia": prov, "zona": zone, "lat": lat, "lon": lon,
            "prioritario": did in PRIORITY,
            "celda_om": [f.get("latitude"), f.get("longitude")], "elev_m": f.get("elevation"),
            "celda_ens": list(cell), "comparte_celda_ens": [n for n in cell_members[cell] if n != name],
            "actual": {"t": r1(cur.get("temperature_2m")), "st": r1(cur.get("apparent_temperature")),
                       "hr": cur.get("relative_humidity_2m"), "td": r1(cur.get("dew_point_2m")),
                       "pp": cur.get("precipitation"), "wmo": cur.get("weather_code"), "nub": cur.get("cloud_cover"),
                       "dia": cur.get("is_day"), "viento": r1(cur.get("wind_speed_10m")), "dir": cur.get("wind_direction_10m"),
                       "rafaga": r1(cur.get("wind_gusts_10m")), "pres": r1(cur.get("pressure_msl")), "hora": cur.get("time")},
            "estimado_24h_previas": r2(past24),
            "pronostico": {k: r2(v) for k, v in best.items()}, "int_max": r2(maxint),
            "prob_om": {"h6": max((x for x in h["precipitation_probability"][i0:i0 + 6] if x is not None), default=None),
                        "h24": max((x for x in h["precipitation_probability"][i0:i0 + 24] if x is not None), default=None),
                        "h72": max((x for x in h["precipitation_probability"][i0:i0 + 72] if x is not None), default=None)},
            "prob_ens": probs, "percentiles": perc, "miembros": n_members, "modelos": mod,
            "inicio": start, "ventana": win, "semaforo": level, "motivo": " ".join(reasons), "confianza": conf,
            "horario": {
                "t": [r1(x) for x in h["temperature_2m"][i0:]], "hr": h["relative_humidity_2m"][i0:],
                "td": [r1(x) for x in h["dew_point_2m"][i0:]], "pp": [r2(x) for x in pr[i0:]],
                "prob": h["precipitation_probability"][i0:], "wmo": h["weather_code"][i0:], "nub": h["cloud_cover"][i0:],
                "v": [r1(x) for x in h["wind_speed_10m"][i0:]], "dir": h["wind_direction_10m"][i0:],
                "raf": [r1(x) for x in h["wind_gusts_10m"][i0:]],
                "ens_prob": hourly_prob, "ens_media": ens_mean, "ens_p10": ens_p10, "ens_p90": ens_p90},
            "pasado24": {"pp": [r2(x) for x in pr[max(0, i0 - 24):i0]], "t": [r1(x) for x in h["temperature_2m"][max(0, i0 - 24):i0]]},
        })

    if len({d["id"] for d in out_d}) != 50:
        raise SystemExit("Validación: no hay exactamente 50 distritos únicos.")
    for d in out_d:  # validación física
        for v in (d["pronostico"] or {}).values():
            assert v is None or v >= 0, f"precipitación negativa en {d['nombre']}"
        for blk in d["prob_ens"].values():
            assert all(0 <= p <= 100 for p in blk.values())

    # atmósfera (Jesús María, GFS)
    atm = None
    a = raw.get("atmos")
    if a:
        ah = a["hourly"]
        ai = valid_hour(ah["time"], run_time) or 0
        rng = slice(max(0, ai - 48), ai + 72)
        inv = [None if (x is None or y is None or z is None) else round(max(x, y) - z, 1)
               for x, y, z in zip(ah["temperature_925hPa"], ah["temperature_850hPa"], ah["temperature_2m"])]
        def sl(k):
            return [r1(x) for x in ah[k][rng]]
        atm = {"modelo": "GFS (NOAA) vía Open-Meteo", "punto": "Jesús María", "idx_ahora": ai - rng.start,
               "time": ah["time"][rng], "inversion": inv[rng], **{k: sl(k) for k in ah if k != "time"}}

    # océano
    ocean = {}
    mr = raw.get("marine")
    if mr:
        days = {}
        for t, v in zip(mr["hourly"]["time"], mr["hourly"]["sea_surface_temperature"]):
            if v is not None:
                days.setdefault(t[:10], []).append(v)
        ocean["sst_diaria"] = [{"d": k, "v": round(statistics.fmean(v), 2)} for k, v in sorted(days.items())]
        ocean["sst_punto"] = "Frente a Lima (12.10°S, 77.30°O) — modelo oceánico vía Open-Meteo Marine"
    if raw.get("cpc_weekly"):
        w = parse_cpc_weekly(raw["cpc_weekly"])
        ocean["semanal"] = w[-78:]
    if raw.get("cpc_monthly"):
        mo = parse_cpc_monthly(raw["cpc_monthly"])
        ip = icen_proxy(mo)
        ocean["icen_proxy"] = ip[-48:]
        hist = {}
        for label, y0 in (("1982-83", 1982), ("1997-98", 1997), ("2015-16", 2015), ("2017 (costero)", 2016), ("2023-24", 2023)):
            seq = [x for x in mo if (x["y"] == y0 and x["m"] >= 1) or (x["y"] == y0 + 1 and x["m"] <= 12)]
            hist[label] = [{"m": i + 1, "v": x["n12a"]} for i, x in enumerate(seq[:24])]
        cur_y = run_time.year
        seq = [x for x in mo if x["y"] in (cur_y, cur_y + 1)]
        hist[f"{cur_y}-{str(cur_y + 1)[2:]} (actual)"] = [{"m": i + 1, "v": x["n12a"]} for i, x in enumerate(seq[:24])]
        ocean["historicos_n12"] = hist
        ocean["mensual_ultimo"] = mo[-1]
    if raw.get("oni"):
        oni = parse_oni(raw["oni"])
        ocean["oni"] = oni[-36:]
        ocean["oni_max_eventos"] = {lbl: max(x["anom"] for x in oni if x["y"] in yrs)
                                    for lbl, yrs in (("1982-83", (1982, 1983)), ("1997-98", (1997, 1998)),
                                                     ("2015-16", (2015, 2016)), ("2023-24", (2023, 2024)))}

    # resumen ciudad
    order = {"rojo": 4, "naranja": 3, "amarillo": 2, "verde": 1, "gris": 0}
    top = sorted(out_d, key=lambda d: (order[d["semaforo"]], (d["prob_ens"].get("h72") or {}).get("0.1", 0),
                                       d["pronostico"]["h72"] or 0), reverse=True)
    counts = {k: sum(d["semaforo"] == k for d in out_d) for k in order}
    city_level = max(out_d, key=lambda d: order[d["semaforo"]])["semaforo"]
    raining_now = [d["nombre"] for d in out_d if (d["actual"]["pp"] or 0) > 0]

    prev = history.get("corridas", [])[-1] if history.get("corridas") else None
    changes = []
    if prev:
        pmap = {r[0]: r for r in prev["d"]}
        for d in out_d:
            p = pmap.get(d["id"])
            if not p:
                continue
            pr72 = (d["prob_ens"].get("h72") or {}).get("0.1")
            if p[3] != d["semaforo"]:
                changes.append({"id": d["id"], "nombre": d["nombre"], "tipo": "semaforo", "antes": p[3], "ahora": d["semaforo"]})
            elif pr72 is not None and p[2] is not None and abs(pr72 - p[2]) >= 20:
                changes.append({"id": d["id"], "nombre": d["nombre"], "tipo": "probabilidad", "antes": p[2], "ahora": pr72})
            if d["pronostico"]["h24"] is not None and p[1] is not None and d["pronostico"]["h24"] - p[1] >= 1:
                changes.append({"id": d["id"], "nombre": d["nombre"], "tipo": "acumulado", "antes": p[1], "ahora": d["pronostico"]["h24"]})

    summary = explain(out_d, atm, ocean, official, counts, city_level, raining_now, changes, prev)
    data = {
        "version": 1,
        "generado": run_time.isoformat(timespec="seconds"),
        "descargado": raw.get("_requested_at"),
        "proxima": (run_time + dt.timedelta(hours=1)).replace(minute=5, second=0).isoformat(timespec="minutes"),
        "zona_horaria": "America/Lima (UTC−5)",
        "hora_base": times[i0],
        "ciudad": {"nivel": city_level, "conteo": counts, "llueve_ahora": raining_now,
                   "top": [d["id"] for d in top[:8]],
                   "prob_max_72h": max(((d["prob_ens"].get("h72") or {}).get("0.1", 0) for d in out_d), default=None),
                   "pp_max_72h": max((d["pronostico"]["h72"] or 0 for d in out_d), default=None)},
        "resumen": summary, "cambios": changes, "distritos": out_d,
        "atmosfera": atm, "oceano": ocean, "oficial": official,
        "modelos_info": {**{m: {"nombre": v[0], "resolucion": v[1], "frecuencia": v[2], "tipo": "determinista"} for m, v in DET_MODELS.items()},
                         **{m: {"nombre": v[0], "resolucion": v[1], "miembros": ens_member_counts.get(m, 0), "tipo": "ensamble"} for m, v in ENS_MODELS.items()}},
        "celdas_ensamble": len(cells),
        "calidad": quality(raw, out_d, atm, ocean, official, cells),
        "registro": LOG,
    }
    history = update_history(history, data, raw)
    data["verificacion"] = history.get("verificacion")
    return data, history


def explain(ds, atm, ocean, official, counts, city_level, raining_now, changes, prev):
    """Explicación con reglas transparentes (no es un modelo de lenguaje)."""
    jm = next(d for d in ds if d["id"] == "jesus-maria")
    li = next(d for d in ds if d["id"] == "lince")
    favor, limit = [], []
    if atm:
        k = atm["idx_ahora"]
        inv = atm["inversion"][k] if k < len(atm["inversion"]) else None
        pw = atm["total_column_integrated_water_vapour"][k] if k < len(atm["total_column_integrated_water_vapour"]) else None
        low = atm["cloud_cover_low"][k] if k < len(atm["cloud_cover_low"]) else None
        cape = atm["cape"][k] if k < len(atm["cape"]) else None
        rh700 = atm["relative_humidity_700hPa"][k] if k < len(atm["relative_humidity_700hPa"]) else None
        if inv is not None and inv > 0:
            limit.append(f"Inversión térmica costera (+{inv:.1f} °C entre la superficie y 925–850 hPa): frena el ascenso del aire y limita la lluvia a lloviznas.")
        elif inv is not None:
            favor.append("La inversión térmica costera está débil o ausente en el modelo, lo que permite más mezcla vertical.")
        if low is not None and low >= 70:
            favor.append(f"Nubosidad baja abundante ({low:.0f} %): puede producir llovizna ligera, típica de Lima.")
        if pw is not None:
            (favor if pw >= 30 else limit).append(f"Agua precipitable de {pw:.0f} mm " + ("(alta para Lima)." if pw >= 30 else "(insuficiente para lluvia significativa)."))
        if rh700 is not None:
            (favor if rh700 >= 70 else limit).append(f"Humedad a 700 hPa de {rh700:.0f} % " + ("(capas medias húmedas)." if rh700 >= 70 else "(capas medias secas)."))
        if cape is not None:
            (favor if cape >= 300 else limit).append(f"CAPE de {cape:.0f} J/kg " + ("(algo de inestabilidad)." if cape >= 300 else "(sin energía para convección profunda)."))
    wet = [m for m, v in jm["modelos"].items() if (v["h72"] or 0) >= 0.5]
    dry = [m for m, v in jm["modelos"].items() if (v["h72"] or 0) < 0.5]
    name = {**{m: v[0] for m, v in DET_MODELS.items()}}
    p72 = (jm["prob_ens"].get("h72") or {}).get("0.1")
    lvl_txt = {"verde": "Sin señales relevantes de lluvia", "amarillo": "Vigilancia: señal débil de lloviznas",
               "naranja": "Atención: señal consistente de lluvia", "rojo": "Posible evento de lluvia importante",
               "gris": "Información insuficiente para determinar el riesgo"}
    q = {
        "llueve": ("Sí, según el modelo hay precipitación en: " + ", ".join(raining_now[:8]) + ". No es una observación de estación.") if raining_now
        else "No hay precipitación en el análisis horario del modelo para ningún distrito. No disponemos de estaciones en tiempo real.",
        "proximas": f"Para Jesús María, la probabilidad de al menos 0,1 mm en 72 h es {p72 if p72 is not None else 'N/D'} % (ensamble) "
                    f"y el acumulado previsto en 24 h es {jm['pronostico']['h24'] or 0:.1f} mm. Lince: {(li['prob_ens'].get('h72') or {}).get('0.1', 'N/D')} % y {li['pronostico']['h24'] or 0:.1f} mm.",
        "inicio": (f"Primera hora con señal en Jesús María: {jm['inicio'][11:16]} del {jm['inicio'][8:10]}/{jm['inicio'][5:7]}." if jm["inicio"] else "No se identifica hora de inicio en las próximas 72 h."),
        "riesgo": "Los acumulados previstos no alcanzan niveles asociados a aniegos ni huaicos en la ciudad." if city_level in ("verde", "amarillo")
        else "Hay distritos con señal de lluvia relevante: revisar drenaje, techos y quebradas cercanas.",
        "oficial": f"ENFEN: {official['enfen']['estado']} (comunicado {official['enfen']['comunicado']}). Avisos SENAMHI vigentes registrados para Lima/Callao: {len(official.get('avisos_vigentes', []))}.",
        "cambios": (f"{len(changes)} cambios materiales frente a la corrida anterior." if changes else ("Sin cambios materiales frente a la corrida anterior." if prev else "Primera corrida registrada: aún no hay comparación.")),
    }
    return {"titular": lvl_txt[city_level], "nivel": city_level, "favorecen": favor, "limitan": limit,
            "modelos_lluvia": [name[m] for m in wet], "modelos_secos": [name[m] for m in dry], "respuestas": q,
            "confianza": jm["confianza"],
            "nota_nino": "El Niño Costero eleva el riesgo estacional (verano), pero no garantiza lluvia en un distrito ni en un día concreto: la lluvia inmediata depende de la atmósfera de las próximas horas."}


def quality(raw, ds, atm, ocean, official, cells):
    st = raw.get("_status", {})
    na = {
        "Precipitación observada en estaciones": "SENAMHI no ofrece una API pública de estaciones en tiempo real; no se inventa.",
        "Caudales Rímac, Chillón y Lurín": "ANA/SENAMHI publican caudales en visores sin API abierta.",
        "ICEN oficial": "Se calcula con ERSST en el IGP/ENFEN; se muestra una aproximación con datos CPC.",
        "Radar meteorológico": "Lima no dispone de radar con datos públicos abiertos; ninguna capa aquí es radar.",
        "Imágenes satelitales": "GOES-16 requiere teselas remotas; se enlaza a fuentes externas.",
        "Humedad del suelo y susceptibilidad a huaicos": "Capas de CENEPRED/SIGRID sin servicio abierto estable.",
        "Ondas Kelvin y termoclina": "Disponibles solo en informes técnicos PDF del ENFEN.",
    }
    return {"fuentes": st, "celdas_ensamble": len(cells), "distritos": len(ds),
            "con_ensamble": sum(1 for d in ds if d["miembros"]), "con_multimodelo": sum(1 for d in ds if len(d["modelos"]) >= 3),
            "no_disponible": na,
            "advertencias": [
                "Las probabilidades provienen de la fracción de miembros de ensamble (ECMWF ENS, GEFS, ICON-EPS) sin calibración local: tienden a sobreestimar lloviznas débiles.",
                "Varios distritos comparten la misma celda de 25 km del ensamble; sus probabilidades son idénticas por construcción.",
                "La precipitación de las 24 h previas es una estimación de modelo, no una medición.",
                "Los modelos globales representan mal la llovizna costera bajo inversión térmica.",
            ]}


def update_history(history, data, raw):
    h = json.loads(json.dumps(history)) if history else {}
    runs = h.setdefault("corridas", [])
    gen = data["generado"]
    if runs and runs[-1]["t"] == gen:
        return h
    runs.append({"t": gen, "base": data["hora_base"],
                 "d": [[d["id"], d["pronostico"]["h24"], (d["prob_ens"].get("h72") or {}).get("0.1"), d["semaforo"],
                        (d["prob_ens"].get("h24") or {}).get("0.1"), d["estimado_24h_previas"]] for d in data["distritos"]]})
    cutoff = (dt.datetime.fromisoformat(gen) - dt.timedelta(days=10)).isoformat()
    h["corridas"] = [r for r in runs if r["t"] >= cutoff]
    # verificación: pronóstico de 24 h emitido hace 24 h vs estimación de las 24 h previas en la corrida actual
    now = dt.datetime.fromisoformat(gen)
    ver = h.setdefault("registro_verificacion", [])
    target = next((r for r in h["corridas"] if abs((now - dt.datetime.fromisoformat(r["t"])).total_seconds() - 86400) < 1800), None)
    if target and not any(v["emitido"] == target["t"] for v in ver):
        cur = {d["id"]: d["estimado_24h_previas"] for d in data["distritos"]}
        for row in target["d"]:
            obs = cur.get(row[0])
            if obs is None or row[1] is None:
                continue
            ver.append({"emitido": target["t"], "id": row[0], "pron": row[1], "prob": row[4], "ref": obs})
    h["registro_verificacion"] = ver[-50 * 60:]
    h["verificacion"] = verify(h["registro_verificacion"])
    return h


def verify(rows):
    if len(rows) < 50 * 3:
        return {"suficiente": False, "n": len(rows), "nota": "Se necesitan al menos 3 días de corridas para evaluar desempeño."}
    hits = sum(r["pron"] >= 0.1 and r["ref"] >= 0.1 for r in rows)
    fa = sum(r["pron"] >= 0.1 and r["ref"] < 0.1 for r in rows)
    miss = sum(r["pron"] < 0.1 and r["ref"] >= 0.1 for r in rows)
    cn = len(rows) - hits - fa - miss
    br = [((r["prob"] or 0) / 100 - (r["ref"] >= 0.1)) ** 2 for r in rows if r["prob"] is not None]
    base = sum(r["ref"] >= 0.1 for r in rows) / len(rows)
    bs = statistics.fmean(br) if br else None
    bs_ref = base * (1 - base)
    return {"suficiente": True, "n": len(rows), "aciertos": hits, "falsas_alarmas": fa, "no_detectados": miss, "correctos_negativos": cn,
            "POD": r2(hits / (hits + miss)) if hits + miss else None, "FAR": r2(fa / (hits + fa)) if hits + fa else None,
            "CSI": r2(hits / (hits + fa + miss)) if hits + fa + miss else None,
            "MAE": r2(statistics.fmean(abs(r["pron"] - r["ref"]) for r in rows)),
            "Brier": r2(bs) if bs is not None else None, "BSS": r2(1 - bs / bs_ref) if bs is not None and bs_ref > 0 else None,
            "referencia": "Estimación del propio modelo para las 24 h previas (no observaciones de estación)."}


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="site")
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args(argv)
    site = Path(a.site)
    ddir = site / "data"
    ddir.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parent.parent
    raw_dir = root / "raw"
    if not (ddir / "geo.json").exists():
        src = raw_dir / "lima_osm.geojson"
        if not src.exists():
            src.write_text(http_get("https://raw.githubusercontent.com/ronaldlvm7/Geolocalizacion_Distritos_Lima/main/lima_districts.geojson", as_json=False), encoding="utf-8")
        build_geo(src, ddir / "geo.json")
    run_time = now_lima()
    raw = json.loads(gzip.decompress((raw_dir / "latest.json.gz").read_bytes())) if a.offline else fetch_all(raw_dir)
    off_path = root / "pipeline" / "official.json"
    official = json.loads(off_path.read_text(encoding="utf-8"))
    if not a.offline:
        official = scrape_official(official)
        off_path.write_text(json.dumps(official, ensure_ascii=False, indent=1), encoding="utf-8")
    hist_path = ddir / "history.json"
    history = json.loads(hist_path.read_text(encoding="utf-8")) if hist_path.exists() else {}
    data, history = analyse(raw, official, history, run_time)
    (ddir / "data.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    hist_path.write_text(json.dumps(history, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"OK {data['generado']} nivel={data['ciudad']['nivel']} conteo={data['ciudad']['conteo']}")


if __name__ == "__main__":
    main()
