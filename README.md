# LIMA STORM WATCH — Inteligencia meteorológica para Lima y Callao

*Anticipa el clima. Protege lo que importa.*

Panel meteorológico de los **50 distritos** de Lima Metropolitana (43) y Callao (7) que se **actualiza solo cada hora**. Todo corre en GitHub Actions (gratis) y se publica en GitHub Pages. No necesita servidor, base de datos ni claves.

```
GitHub Actions (cron horario)
  └─ pipeline/lsw.py ── Open-Meteo: forecast · multimodelo · ensamble · marine
                     ├─ NOAA CPC: Niño 1+2 / 3 / 3.4 / 4 semanal y mensual, ONI
                     ├─ ENFEN / SENAMHI: estado oficial (raspado best-effort)
                     ├─ validación → semáforo → explicación → verificación
                     └─ site/data/{data,history,geo}.json
  └─ commit del historial + despliegue en GitHub Pages
Navegador ── site/index.html (Leaflet + ECharts) vuelve a leer data.json cada 15 min
```

## Puesta en marcha (una sola vez)

1. Crea un repositorio público y sube esta carpeta tal cual (rama `main`).
2. En **Settings → Pages**, en *Source* elige **GitHub Actions**.
3. En **Actions**, abre «Actualización meteorológica» y pulsa **Run workflow**.
4. El enlace queda en `https://<usuario>.github.io/<repo>/`. Desde ahí se actualiza cada hora.

GitHub desactiva los cron de repositorios públicos tras 60 días sin actividad. Aquí no ocurre porque cada corrida hace un commit del historial.

## Ejecución local

```bash
python pipeline/lsw.py --site site            # corrida completa con datos reales
python pipeline/lsw.py --site site --offline  # reprocesa la última respuesta cruda
python -m unittest discover tests -v          # 10 pruebas automatizadas
cd site && python -m http.server 8000         # abrir http://localhost:8000
```

Con cron propio: `7 * * * * cd /ruta/lsw && python3 pipeline/lsw.py --site site`.

## Metodología

| Nivel | Qué se hace |
|---|---|
| 1. Pronóstico directo | Open-Meteo *best match* por distrito (temperatura, humedad, rocío, precipitación, viento, nubosidad). |
| 2. Consenso probabilístico | 122 miembros de ensamble: ECMWF ENS (51), GEFS (31) e ICON-EPS (40). Se calcula la probabilidad de superar 0,1 / 0,5 / 1 / 3 / 5 / 10 mm en 6, 24 y 72 h, más percentiles P10–P90, media, desviación, mínimo y máximo. Se compara con 4 modelos deterministas: ECMWF IFS 9 km, GFS, ICON y JMA. |
| 3. Corrección estadística | No se activa hasta acumular historial suficiente. El pipeline guarda cada pronóstico y calcula POD, FAR, CSI, MAE, Brier y BSS cuando hay al menos 3 días de pares. |
| 4. Espacio-temporal | Pendiente. Requiere observaciones de estación, que hoy no se pueden obtener en forma automática. |

**Semáforo analítico** (independiente de los avisos oficiales):

- **Rojo:** P(≥10 mm/24 h) ≥ 30 %, o al menos 2 modelos con ≥10 mm.
- **Naranja:** P(≥3 mm/24 h) ≥ 40 %, o al menos 2 modelos con ≥3 mm.
- **Amarillo:** P(≥0,5 mm/24 h) ≥ 30 %, P(≥1 mm/72 h) ≥ 30 %, P(≥0,1 mm/72 h) ≥ 50 %, o algún modelo con ≥1 mm en 72 h.
- **Verde:** ninguna de las condiciones anteriores.
- **Gris:** no hay ensamble ni suficientes modelos.

Los umbrales son referencias exploratorias, no umbrales oficiales.

**Confianza:**

- **Alta:** los modelos coinciden, la dispersión del ensamble en 72 h es menor de 1 mm y hay al menos 50 miembros.
- **Media:** hay al menos 2 modelos y 30 miembros.
- **Baja:** cualquier otro caso.

**Explicación «¿Qué está pasando en la atmósfera?»:** reglas transparentes sobre la inversión térmica (max(T925, T850) − T2m), el agua precipitable, la nubosidad baja, la humedad a 700 hPa y el CAPE (GFS en Jesús María). No usa un modelo de lenguaje.

## Diccionario de datos (`site/data/data.json`)

| Campo | Descripción | Unidad |
|---|---|---|
| `generado`, `descargado`, `hora_base` | Hora de procesamiento, de descarga y primera hora del pronóstico (America/Lima) | ISO 8601 |
| `distritos[].actual` | Condición de modelo de la hora actual: `t`, `st` (sensación), `hr`, `td`, `pp`, `wmo`, `nub`, `viento`, `dir`, `rafaga`, `pres` | °C, %, mm, km/h, hPa |
| `distritos[].pronostico` | Acumulado *best match* `h6`, `h24`, `h72`, `d7` | mm |
| `distritos[].prob_ens` | % de miembros que superan cada umbral, por horizonte | % |
| `distritos[].percentiles` | P10…P90, media, de, min, max del acumulado del ensamble | mm |
| `distritos[].modelos` | Acumulados, intensidad máxima, inicio y serie de 72 h por modelo determinista | mm, mm/h |
| `distritos[].estimado_24h_previas` | Precipitación de las 24 h previas **según el modelo** (no es una observación) | mm |
| `distritos[].inicio`, `ventana` | Primera hora con señal y ventana de 6 h de mayor probabilidad | hora local |
| `distritos[].semaforo`, `motivo`, `confianza` | Clasificación analítica y la regla que la produjo | — |
| `distritos[].comparte_celda_ens` | Distritos en la misma celda de 25 km del ensamble (valores idénticos) | — |
| `distritos[].horario` | Series horarias desde la hora base (hasta 7 días) | varias |
| `atmosfera` | Perfil GFS en Jesús María: CAPE, CIN, LI, PWAT, HR y T a 925/850/700/500 hPa, inversión, capa límite | varias |
| `oceano` | TSM frente a Lima, índices Niño semanales, ICEN aproximado, ONI, comparación histórica | °C |
| `oficial` | Estado ENFEN y avisos SENAMHI vigentes y finalizados, con fuente | — |
| `calidad` | Estado de cada fuente, variables no disponibles y advertencias | — |

`history.json` guarda, por corrida, `[id, pron_24h, prob_72h, semáforo, prob_24h, estimado_24h_previas]` de los últimos 10 días, además del registro de verificación. Ningún pronóstico se sobrescribe.

## Registro de fuentes

- Open-Meteo Forecast, Ensemble y Marine API (CC BY 4.0): ECMWF IFS y ENS, NOAA GFS y GEFS, DWD ICON y EPS, JMA.
- NOAA CPC: `wksst9120.for`, `sstoi.indices`, `oni.ascii.txt`.
- ENFEN: comunicados oficiales. Último verificado: N° 21-2026, 30-nov-2026, «Alerta de El Niño Costero».
- SENAMHI: avisos meteorológicos (los últimos verificados figuran en `pipeline/official.json`).
- Límites distritales: © OpenStreetMap (ODbL), unidos por UBIGEO INEI.

## Limitaciones

- **Sin observaciones de estación.** SENAMHI no publica una API abierta en tiempo real. La «precipitación observada» figura como N/D, y la verificación se hace contra la estimación del propio modelo.
- **Sin radar.** Lima no tiene radar con datos públicos. Ninguna capa del mapa es radar.
- **Satélite, caudales (Rímac, Chillón, Lurín), humedad del suelo, huaicos, ondas Kelvin y termoclina** se publican solo en visores o PDF sin servicio abierto. Se enlazan pero no se integran.
- **Resolución.** El ensamble tiene 25 km, así que varios distritos comparten celda y muestran la misma probabilidad. El panel lo indica en cada caso.
- **Llovizna costera.** Los modelos globales representan mal la llovizna bajo inversión. Las probabilidades sin calibrar tienden a sobreestimar lloviznas débiles.
- **ICEN.** El índice oficial lo calcula el IGP con ERSST. Aquí se usa una aproximación con OISST de CPC.
- **Portales oficiales.** Los de ENFEN y SENAMHI pueden bloquear peticiones automáticas. En ese caso se conserva el último estado verificado y se informa en «Calidad de datos».
- **Notificaciones push.** Necesitan un servidor con claves VAPID. El panel muestra las notificaciones dentro de la página.

## Mantenimiento

- **Distritos:** se editan en `pipeline/districts.py`. Las pruebas verifican que sean 50, únicos y que cada punto caiga dentro de su polígono.
- **Avisos oficiales:** si el raspado falla mucho tiempo, actualiza `pipeline/official.json` a mano. Los avisos pasan solos a «finalizados» cuando vence su fecha de fin.
- **Límite de Open-Meteo:** el plan gratuito permite unas 10 000 llamadas al día. Cada corrida consume varios cientos de llamadas ponderadas (por eso el ensamble se pide por celda única y no por distrito). No conviene bajar la frecuencia de 1 hora sin pasar a un plan comercial.
