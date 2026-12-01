#!/usr/bin/env python3
"""
Actualiza la hoja de Google «ParkUN estadística de plazas» (tarea semanal de Ubi).

Uso (ver la tarea programada):
  python3 hoja.py build  DIR   -> lee DIR/{meta,datos,series,lect,cambios,minutos}.json
                                  y escribe DIR/hoja.xlsx y DIR/plan.json
  python3 hoja.py requests DIR '{"Datos":123,...}'
                               -> imprime las peticiones batchUpdate (JSON) que copian
                                  las pestañas temporales sobre las de verdad
  python3 hoja.py charts       -> imprime las peticiones updateChartSpec (solo hace falta
                                  si se cambia la disposición de las pestañas)

meta.json   = spreadsheets.get con includeGridData de las pestañas pequeñas
              (Huecos por minuto, Franjas Pamplona, Huecos ISMAEL/ARQUITECTURA/CIMA, Minutos CIMA)
datos.json  = values.get Datos!A1:O     series.json = values.get Series!A1:ZZ
lect.json   = D1: SELECT fecha f, hora h, code c, MAX(libres) l, MAX(electricas) e, COUNT(*) n
                  FROM lecturas WHERE fecha >= <último día de la hoja> AND hora BETWEEN '07:00' AND '21:00'
                  GROUP BY fecha, hora, code
cambios.json= D1: SELECT ts_ms, fecha, hora, code, libres, electricas, libres_antes FROM cambios
                  WHERE fecha >= '2026-11-19' AND code IN ('P02','P08','P09') ORDER BY ts_ms
minutos.json= D1: SELECT ts_ms, fecha, hora, lecturas, fallos FROM minutos WHERE fecha >= '2026-11-19'
"""
import json, re, sys, os, datetime as dt
from zoneinfo import ZoneInfo

Z = ZoneInfo("Europe/Madrid")
CODES = [f"P{i:02d}" for i in range(1, 14)]
NOMBRES = {"P01": "COMEDORES", "P02": "ISMAEL", "P03": "POLI", "P04": "TEOLOGÍA", "P05": "AMIGOS", "P06": "FCOM",
           "P07": "MUSEO", "P08": "CIMA", "P09": "ARQUITECTURA", "P10": "MADRID", "P11": "SS · IBAETA",
           "P12": "SS · MIRAMÓN", "P13": "SS · IGARA"}
ELEC = ["P01", "P02", "P03", "P04", "P05", "P08", "P10", "P11", "P12"]   # con columnas de eléctricas en Series
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
CORTE = "2026-11-24"     # último día con notas escritas a mano; lo posterior se anota solo
SHEET_IDS = {"Datos": 928698821, "Series": 343080776, "Huecos por minuto": 5000, "Franjas Pamplona": 988197211,
             "Huecos ISMAEL": 1074712134, "Huecos ARQUITECTURA": 686115061, "Huecos CIMA": 1074712199,
             "Minutos CIMA": 376329865}
NUEVA = "Minutos CIMA"   # desde el 1-dic-2026 (antes, columnas G–M de «Huecos CIMA»)

# ---------------- utilidades ----------------
def corto(f):            # '2026-11-25' -> '25-nov'
    y, m, d = f.split("-"); return f"{int(d)}-{MESES[int(m)-1]}"
def largo(c):            # '25-nov' -> '2026-11-25'  (año: nov/dic 2026, resto 2027)
    d, m = c.split("-"); mi = MESES.index(m) + 1
    return f"{2026 if mi >= 11 else 2027}-{mi:02d}-{int(d):02d}"
def lista_dias(fechas):  # ['2026-11-11',...] -> '11, 12 y 13 nov y 1 dic'
    grupos = []
    for f in fechas:
        m = MESES[int(f[5:7]) - 1]; d = str(int(f[8:]))
        if grupos and grupos[-1][0] == m: grupos[-1][1].append(d)
        else: grupos.append((m, [d]))
    def g(ds): return ds[0] if len(ds) == 1 else ", ".join(ds[:-1]) + " y " + ds[-1]
    partes = [f"{g(ds)} {m}" for m, ds in grupos]
    return partes[0] if len(partes) == 1 else ", ".join(partes[:-1]) + " y " + partes[-1]
def hms(ms): return dt.datetime.fromtimestamp(ms / 1000, Z).strftime("%H:%M:%S")
def sod(ms):
    d = dt.datetime.fromtimestamp(ms / 1000, Z); return d.hour * 3600 + d.minute * 60 + d.second
def hm(m, cero=False): return (f"{m//60:02d}" if cero else str(m // 60)) + f":{m%60:02d}"
def num(s):
    if s is None or s == "": return None
    if isinstance(s, (int, float)): return s
    try: return int(s)
    except ValueError:
        try: return float(s.replace(",", "."))
        except ValueError: return s
def d1(path):
    d = json.load(open(path)); return d[0]["results"] if isinstance(d, list) else d["results"]
def festivos(repo):
    txt = open(os.path.join(repo, "estadistica", "index.js"), encoding="utf-8").read()
    blk = re.search(r"FESTIVOS\s*=\s*new Set\(\[(.*?)\]\)", txt, re.S).group(1)
    return set(re.findall(r"\d{4}-\d{2}-\d{2}", blk))

# ---------------- lectura de la hoja actual ----------------
def tabs(meta):
    out = {}
    for s in meta["content"]["sheets"] if "content" in meta else meta["sheets"]:
        t = s["properties"]["title"]; rows = []
        for blk in s.get("data", []):
            for r in blk.get("rowData", []):
                fila = []
                for v in r.get("values", []):
                    uv = v.get("userEnteredValue") or {}
                    val = uv.get("numberValue", uv.get("stringValue", uv.get("boolValue")))
                    bg = (v.get("userEnteredFormat") or {}).get("backgroundColor") or {}
                    amarillo = round(bg.get("blue", 1), 2) == 0.8 and round(bg.get("green", 1), 2) == 0.95
                    fila.append((val, amarillo, "formulaValue" in uv))
                rows.append(fila)
        out[t] = rows
    return out
def cel(rows, i, j):
    return rows[i][j] if i < len(rows) and j < len(rows[i]) else (None, False, False)

def leer_rejilla(rows, prefijo):
    """columnas con cabecera '<prefijo> dd-mmm' -> {fecha: {etiqueta_fila: valor}}"""
    res = {}
    if not rows: return res
    for j, (h, _, _) in enumerate(rows[0]):
        if isinstance(h, str) and h.startswith(prefijo + " ") and re.fullmatch(r"\d{1,2}-[a-z]{3}", h[len(prefijo)+1:]):
            f = largo(h[len(prefijo)+1:]); col = {}
            for i in range(1, len(rows)):
                et = cel(rows, i, 0)[0]
                if not isinstance(et, str) or not re.fullmatch(r"\d{1,2}:\d{2}", et): continue
                col[et] = num(cel(rows, i, j)[0])
            res[f] = col
    return res

def leer_huecos(rows):
    """-> {fecha: {'llena': str|None, 'ev': {hora: (dur, amarillo)}}}"""
    res = {}
    if not rows: return res
    for j, (h, _, _) in enumerate(rows[0]):
        if isinstance(h, str) and h.startswith("Duración (s) "):
            f = largo(h[13:]); d = {"llena": cel(rows, 1, j)[0], "ev": {}}
            for i in range(2, len(rows)):
                et = cel(rows, i, 0)[0]
                if not isinstance(et, str) or not re.fullmatch(r"\d{2}:\d{2}:\d{2}", et): continue
                v, am, _ = cel(rows, i, j)
                if v not in (None, ""): d["ev"][et] = (num(v), am)
            res[f] = d
    return res

# ---------------- cálculos con los datos de D1 ----------------
def timeline(cambios, f, code):
    return [(sod(r["ts_ms"]), r["libres"], r["ts_ms"]) for r in cambios
            if r["fecha"] == f and r["code"] == code and r["libres"] is not None]

def minuto_si(tl, m0, m1):
    out = {}
    for m in range(m0, m1 + 1):
        a, b = m * 60, m * 60 + 60
        pre = [x for x in tl if x[0] < a]; dentro = [x[1] for x in tl if a <= x[0] < b]
        vals = ([pre[-1][1]] if pre else []) + dentro
        out[hm(m)] = None if not vals else (1 if any(v > 0 for v in vals) else 0)
    return out

def huecos(tl, a, b, fin):
    """franja [a,b) en segundos del día; los huecos abiertos se cuentan hasta `fin` (s del día)."""
    if not tl: return None, {}
    pre = [x for x in tl if x[0] < a]; resto = [x for x in tl if x[0] >= a]
    if pre: st = pre[-1][1]
    elif resto: st = resto[0][1]; resto = resto[1:]
    else: return None, {}
    llena = "ya" if st == 0 else None
    prev, abierto, ev = st, None, {}
    for t, l, ms in resto:
        if prev > 0 and l == 0:
            if abierto is not None: ev[hms(abierto)] = (t - sod(abierto), False); abierto = None
            elif llena is None: llena = hms(ms)
        if prev == 0 and l > 0 and t < b and abierto is None: abierto = ms
        prev = l
    if abierto is not None: ev[hms(abierto)] = (fin - sod(abierto), True)
    return llena, ev

# ---------------- construcción del libro ----------------
def build(DIR, repo):
    import openpyxl
    from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
    AZUL = PatternFill("solid", fgColor="1F4E78"); AMAR = PatternFill("solid", fgColor="FFF1CC")
    FCAB = Font(name="Arial", bold=True, color="FFFFFF"); F = Font(name="Arial"); FB = Font(name="Arial", bold=True)
    LADO = Side(style="thin", color="000000"); BORDE = Border(left=LADO, right=LADO, top=LADO, bottom=LADO)
    CEN = Alignment(horizontal="center"); CABAL = Alignment(horizontal="center", wrap_text=True)
    SINO = '"Sí";"-";"No"'

    meta = tabs(json.load(open(f"{DIR}/meta.json")))
    datos = json.load(open(f"{DIR}/datos.json"))["values"]
    series = json.load(open(f"{DIR}/series.json"))["values"]
    lect = d1(f"{DIR}/lect.json"); cambios = d1(f"{DIR}/cambios.json"); minutos = d1(f"{DIR}/minutos.json")
    fest = festivos(repo)

    # --- Datos actuales ---
    cab = datos[0]; filas_viejas = [r for r in datos[1:] if r and re.fullmatch(r"\d{4}-\d{2}-\d{2}", r[0] or "")]
    nota_datos = next((r[0] for r in datos[1:] if r and r[0].startswith("Notas:")), "")
    ultimo = max(r[0] for r in filas_viejas)
    ahora = dt.datetime.now(Z); hoy = ahora.strftime("%Y-%m-%d")
    lk = {}
    for r in lect: lk.setdefault(r["f"], {})[(r["h"], r["c"])] = r
    def completo(f): return f < hoy or (f == hoy and ahora.hour * 60 + ahora.minute >= 21 * 60 + 5)
    nuevos = sorted(f for f in lk if f > ultimo and f not in fest and completo(f)
                    and dt.date.fromisoformat(f).weekday() < 5)
    filas_nuevas = []
    for f in nuevos:
        horas = sorted({h for (h, c) in lk[f]})
        for h in horas:
            fila = [f, h] + [("" if lk[f].get((h, c)) is None or lk[f][(h, c)]["l"] is None else lk[f][(h, c)]["l"]) for c in cab[2:]]
            filas_nuevas.append(fila)
    todas = [[r[0], r[1]] + [num(x) if x != "" else "" for x in (r[2:] + [""] * (len(cab) - len(r)))] for r in filas_viejas] + filas_nuevas
    dias_datos = sorted({r[0] for r in todas})
    # minutos sin lectura de los días posteriores al CORTE (los anteriores ya están en la nota)
    falt = []
    for f in [d for d in dias_datos if d > CORTE]:
        hs = {r[1] for r in todas if r[0] == f}
        mins = [m for m in range(7 * 60, 21 * 60 + 1) if hm(m, True) not in hs]
        if mins:
            tramos = []; ini = prev = mins[0]
            for m in mins[1:] + [None]:
                if m is not None and m == prev + 1: prev = m; continue
                tramos.append(hm(ini, True) if ini == prev else f"{hm(ini, True)}–{hm(prev, True)}")
                if m is not None: ini = prev = m
            falt.append(f"{corto(f)} {', '.join(tramos)}")
    base = nota_datos.split(" Desde el 25-nov:")[0]
    nota_datos = base + (" Desde el 25-nov: minutos sin lectura: " + "; ".join(falt) + "." if falt else " Desde el 25-nov no falta ningún minuto.")

    # días de las pestañas derivadas (desde el 11-nov: el 10-nov es parcial)
    dias = [d for d in dias_datos if d >= "2026-11-11"]
    val = {}   # (fecha, hora, code) -> libres  (desde Datos)
    for r in todas:
        for j, c in enumerate(cab[2:], 2):
            if r[j] != "": val[(r[0], r[1], c)] = r[j]

    wb = openpyxl.Workbook(); wb.remove(wb.active); plan = {}
    def cabecera(ws, fila, bordes=True):
        ws.append(fila)
        for c in ws[ws.max_row]:
            if c.value not in (None, ""):
                c.fill = AZUL; c.font = FCAB; c.alignment = CABAL
                if bordes: c.border = BORDE
    def notas(ws, lineas):
        ws.append([])
        for t in lineas: ws.append([t]); ws.cell(ws.max_row, 1).font = F
    def L(n):
        from openpyxl.utils import get_column_letter; return get_column_letter(n)

    # ===== Datos =====
    ws = wb.create_sheet("Datos"); cabecera(ws, cab)
    for r in todas: ws.append(r)
    for row in ws.iter_rows(min_row=2):
        for c in row: c.font = F
    notas(ws, [nota_datos])
    plan["Datos"] = {"rows": ws.max_row, "cols": len(cab), "anchos": [83] + [60] * (len(cab) - 1)}

    # ===== Series =====  A Hora | B..AN percentiles | bloques por parking
    hs_ser = [hm(m, True) for m in range(7 * 60, 21 * 60 + 1)]
    old = {}
    sh = series[0]
    for j, h in enumerate(sh):
        p = h.split(" ")
        if len(p) == 3 and p[1] in ("libres", "eléctricas"):
            for i in range(1, len(series)):
                v = series[i][j] if j < len(series[i]) else ""
                old[(p[0], p[1], largo(p[2]), series[i][0])] = num(v)
    def elec(f, h, c):
        r = lk.get(f, {}).get((h, c)); return None if r is None else r["e"]
    bloques = []   # (code, tipo, [fechas])
    for c in CODES:
        bloques.append((c, "libres"));
        if c in ELEC: bloques.append((c, "eléctricas"))
    cabs = ["Hora"]
    for c in CODES: cabs += [f"{c} percentil 10", f"{c} mediana", f"{c} percentil 90"]
    col = len(cabs) + 1; rango = {}
    for c, t in bloques:
        rango[(c, t)] = (col, col + len(dias) - 1)
        cabs += [f"{c} {t} {corto(f)}" for f in dias]; col += len(dias)
    ws = wb.create_sheet("Series"); cabecera(ws, cabs)
    for i, h in enumerate(hs_ser, 2):
        fila = [h]
        for c in CODES:
            a, b = rango[(c, "libres")]; R = f"{L(a)}{i}:{L(b)}{i}"
            fila += [f'=IFERROR(PERCENTILE({R},0.1),"")', f'=IFERROR(MEDIAN({R}),"")', f'=IFERROR(PERCENTILE({R},0.9),"")']
        for c, t in bloques:
            for f in dias:
                if (c, t, f, h) in old: v = old[(c, t, f, h)]
                elif t == "libres": v = val.get((f, h, c))
                else: v = elec(f, h, c)
                fila.append("" if v is None else v)
        ws.append(fila)
    for row in ws.iter_rows(min_row=2):
        for c in row: c.font = F
    plan["Series"] = {"rows": ws.max_row, "cols": len(cabs), "anchos": [60] * len(cabs)}

    # ===== Huecos por minuto =====  A Minuto | B Ismael | C Arq | D,E días con dato | F | P02 días | G | P09 días
    hpm = meta.get("Huecos por minuto", [])
    viejo = {c: leer_rejilla(hpm, c) for c in ("P02", "P09")}
    mins = list(range(9 * 60, 9 * 60 + 26))
    ws = wb.create_sheet("Huecos por minuto")
    c02 = 7; c09 = c02 + len(dias) + 1
    cabs = ["Minuto", "Ismael", "Arq", "P02 días con dato", "P09 días con dato", ""] + [f"P02 {corto(f)}" for f in dias] + [""] + [f"P09 {corto(f)}" for f in dias]
    cabecera(ws, cabs, bordes=False)
    calc = {(c, f): minuto_si(timeline(cambios, f, c), mins[0], mins[-1]) for c in ("P02", "P09") for f in dias if f not in viejo[c]}
    for i, m in enumerate(mins, 2):
        k = hm(m); fila = [k]
        r02 = f"{L(c02)}{i}:{L(c02+len(dias)-1)}{i}"; r09 = f"{L(c09)}{i}:{L(c09+len(dias)-1)}{i}"
        fila += [f'=IF(D{i}=0,"",SUM({r02})/D{i})', f'=IF(E{i}=0,"",SUM({r09})/E{i})', f"=COUNT({r02})", f"=COUNT({r09})", ""]
        for c in ("P02", "P09"):
            for f in dias:
                v = viejo[c][f].get(k) if f in viejo[c] else calc[(c, f)][k]
                fila.append("" if v is None else v)
            if c == "P02": fila.append("")
        ws.append(fila)
        for j, cc in enumerate(ws[ws.max_row], 1):
            cc.font = F
            if j in (2, 3): cc.number_format = "0%"; cc.font = FB; cc.alignment = CEN
            elif j in (4, 5): cc.alignment = CEN
            elif j >= c02: cc.number_format = SINO; cc.alignment = CEN
    rap = [d for d in dias if d >= "2026-11-11"]
    fallos = {}
    for r in minutos:
        fallos.setdefault(r["fecha"], [0, 0]); fallos[r["fecha"]][0] += r["fallos"] or 0; fallos[r["fecha"]][1] += r["lecturas"] or 0
    def nota_fallos():
        xs = [f"{corto(f)}: {v[0]} de {v[1]:,}".replace(",", ".") for f, v in sorted(fallos.items()) if f > CORTE and f in dias and v[0] > 0]
        return ("Lecturas rápidas fallidas desde el 25-nov: " + "; ".join(xs) + ".") if xs else ""
    lineas = ["Cada minuto va de :00,00 a :59,99. «Sí» = en algún momento de ese minuto hubo al menos una plaza libre; «No» = estuvo lleno todo el minuto. Celda vacía = sin dato.",
              f"Porcentaje = días con «Sí» entre los días con dato de ese minuto. Días: laborables con lectura cada 2 s ({lista_dias(rap)}).",
              "Fuente: tablas cambios y minutos de la base parkun-estadistica (lecturas cada 2 s: de 8:45 a 9:30 hasta el 18-nov; de 8:00 a 9:59 desde el 19-nov). Cada minuto quedan unos 4 s sin lectura (de :43 a :47), así que un hueco muy corto puede no aparecer.",
              "16-nov: completado con las lecturas cada 2 s (17-nov). En P02 de 09:00 a 09:07 y en P09 de 09:05 a 09:17 estuvo lleno todo el tiempo. 20-nov: fallaron 116 de las 3.360 lecturas rápidas (3 %)."]
    if nota_fallos(): lineas.append(nota_fallos())
    notas(ws, lineas)
    plan["Huecos por minuto"] = {"rows": ws.max_row, "cols": len(cabs), "anchos": [70, 70, 70, 95, 95, 20] + [95] * (len(cabs) - 6)}

    # ===== Franjas Pamplona =====  A Franja | B FCOM | C Museo | D | P06 días | | P07 días
    fr = meta.get("Franjas Pamplona", [])
    viejo = {c: leer_rejilla(fr, c) for c in ("P06", "P07")}
    slots = list(range(8 * 60, 10 * 60, 5))
    ws = wb.create_sheet("Franjas Pamplona")
    c06 = 5; c07 = c06 + len(dias) + 1
    cabs = ["Franja", "FCOM", "Museo", ""] + [f"P06 {corto(f)}" for f in dias] + [""] + [f"P07 {corto(f)}" for f in dias]
    cabecera(ws, cabs)
    for i, s in enumerate(slots, 2):
        k = hm(s); fila = [k]
        r6 = f"{L(c06)}{i}:{L(c06+len(dias)-1)}{i}"; r7 = f"{L(c07)}{i}:{L(c07+len(dias)-1)}{i}"
        fila += [f'=IF(COUNT({r6})=0,"",AVERAGE({r6}))', f'=IF(COUNT({r7})=0,"",AVERAGE({r7}))', ""]
        for c in ("P06", "P07"):
            for f in dias:
                if f in viejo[c]: v = viejo[c][f].get(k)
                else:
                    vs = [val[(f, hm(m, True), c)] for m in range(s, s + 5) if (f, hm(m, True), c) in val]
                    v = None if not vs else (1 if any(x > 0 for x in vs) else 0)
                fila.append("" if v is None else v)
            if c == "P06": fila.append("")
        ws.append(fila)
        for j, cc in enumerate(ws[ws.max_row], 1):
            cc.font = F
            if j in (2, 3): cc.number_format = "0%"; cc.font = FB; cc.alignment = CEN
            elif j >= c06: cc.number_format = SINO; cc.alignment = CEN
    notas(ws, ["Cada fila es una franja de 5 minutos (8:00 = de 8:00:00 a 8:04:59). «Sí» = en alguna de las lecturas de esa franja (una por minuto) había al menos una plaza libre; «No» = lleno en las 5. Celda vacía = sin dato.",
               f"Porcentaje = días con «Sí» entre los días con dato. Días laborables: {lista_dias(dias)}. 20-nov 8:40: falta la lectura de las 8:41 (la página solo mostró las eléctricas).",
               "Solo se usa una lectura por minuto (tabla lecturas): una plaza que se libera y se ocupa dentro del mismo minuto no aparece.",
               "Parkings de Pamplona que se llenan casi siempre, sin Ismael, Arquitectura ni Cima (que tienen su propia hoja con lecturas cada 2 s). Amigos se quitó el 24-nov (ya no interesa)."])
    plan["Franjas Pamplona"] = {"rows": ws.max_row, "cols": len(cabs), "anchos": [55, 60, 60, 20] + [60] * (len(cabs) - 4)}

    # ===== Huecos ISMAEL / ARQUITECTURA / CIMA =====
    def hoja_huecos(titulo, code, a, b, ini_txt, dias_h, notas_fijas):
        viejo = leer_huecos(meta.get(titulo, []))
        datos_h = {}
        for f in dias_h:
            if f in viejo: datos_h[f] = viejo[f]; continue
            ll, ev = huecos(timeline(cambios, f, code), a, b, 10 * 3600)
            datos_h[f] = {"llena": (f"ya lleno a las {ini_txt}" if ll == "ya" else ll), "ev": ev}
        ws = wb.create_sheet(titulo)
        cabecera(ws, ["Hora de liberación"] + [f"Duración (s) {corto(f)}" for f in dias_h])
        ws.append(["se llena"] + [datos_h[f]["llena"] or "" for f in dias_h])
        for c in ws[ws.max_row]: c.font = FB
        horas = sorted({h for f in dias_h for h in datos_h[f]["ev"]})
        amarillas = []
        for h in horas:
            ws.append([h] + [datos_h[f]["ev"][h][0] if h in datos_h[f]["ev"] else "" for f in dias_h])
            for j, f in enumerate(dias_h, 2):
                c = ws.cell(ws.max_row, j); c.font = F
                if h in datos_h[f]["ev"] and datos_h[f]["ev"][h][1]:
                    c.fill = AMAR
                    if f > CORTE: amarillas.append(f"{corto(f)} {h}")
            ws.cell(ws.max_row, 1).font = F
        extra = []
        if amarillas: extra.append("Desde el 25-nov, celdas amarillas (siguen libres a las 10:00:00, fin de las lecturas cada 2 s; la duración es un mínimo): " + ", ".join(amarillas) + ".")
        nf = nota_fallos()
        if nf: extra.append(nf)
        notas(ws, notas_fijas + extra)
        plan[titulo] = {"rows": ws.max_row, "cols": 1 + len(dias_h), "anchos": [153] * (1 + len(dias_h))}

    comunes = ["Duración en segundos; la hora de liberación es la del cambio 0→≥1 (tablas cambios y minutos, segundo exacto). Cada minuto quedan unos 4 s sin lectura (de :43 a :47).",
               "«ya lleno a las 8:45»: libres ya era 0 a las 8:45 (hasta el 18-nov, en la primera lectura de la franja, 8:45:4x)."]
    hoja_huecos("Huecos ISMAEL", "P02", 8 * 3600 + 45 * 60, 9 * 3600 + 30 * 60, "8:45", dias,
                ["Franja 8:45–9:30. Hueco = intervalo desde que libres pasa de 0 a ≥1 hasta que vuelve a 0 (solo los que empiezan con 0→≥1 dentro de la franja)."] + comunes + [
                 "Celdas amarillas (13-nov 09:28:12, 16-nov 09:26:39 y 17-nov 09:21:17): siguen libres al terminar la franja; duración contada hasta las 9:30:00, es un mínimo. Desde el 19-nov hay lecturas hasta las 9:59, así que la duración es la real aunque pase de las 9:30 (p. ej. 20-nov 09:18:23: 1.286 s, hasta las 09:39:49).",
                 "12-nov: P02 tenía 1 libre al empezar la franja (8:45:47) hasta 08:58:09; no cuenta como hueco (no empieza en 0→≥1).",
                 "16-nov 09:08:47: la plaza se liberó en los 4 s sin lectura de ese minuto (entre 09:08:43 y 09:08:47); 2 s es un mínimo. 18-nov 09:07:47: igual (4 s es un mínimo)."])
    hoja_huecos("Huecos ARQUITECTURA", "P09", 8 * 3600 + 45 * 60, 9 * 3600 + 30 * 60, "8:45", dias,
                ["Franja 8:45–9:30. Hueco = intervalo desde que libres pasa de 0 a ≥1 hasta que vuelve a 0 (solo los que empiezan con 0→≥1 dentro de la franja)."] + comunes + [
                 "Celdas amarillas: siguen libres al final de las lecturas, así que la duración es un mínimo (17-nov 09:06:51 y 18-nov 09:17:53, contadas hasta las 9:30:00; 19-nov 09:19:51, contada hasta las 9:59:45). Desde el 19-nov, la duración es la real aunque pase de las 9:30.",
                 "12-nov: P09 empezó con 3 libres (8:45:47), se llena a 08:50:05; ese tramo no cuenta como hueco.",
                 "Empezó con plazas y se llenó después: 16-nov (4 libres, lleno a 09:00:41), 17-nov (5, a 08:54:33), 18-nov (8, a 09:00:57), 19-nov (9, a 09:14:51), 23-nov (7, a 09:02:09), 24-nov (4, a 08:58:17); esos tramos no cuentan como hueco. Desde el 25-nov, la fila «se llena» da la hora.",
                 "16-nov 09:18:47: la plaza se liberó en los 4 s sin lectura de ese minuto (entre 09:18:43 y 09:18:47); 10 s es un mínimo."])
    dias_cima = [d for d in dias if d >= "2026-11-19"]
    hoja_huecos("Huecos CIMA", "P08", 8 * 3600, 10 * 3600, "8:00", dias_cima,
                ["Franja 8:00–9:59, con lecturas cada 2 s desde el 19-nov. Hueco = intervalo desde que libres pasa de 0 a ≥1 hasta que vuelve a 0.",
                 "Duración en segundos; la hora de liberación es la del cambio 0→≥1 (tabla cambios, segundo exacto). Cada minuto quedan unos 4 s sin lectura (de :43 a :47), así que un hueco muy corto puede no aparecer.",
                 "«ya lleno a las 8:00»: libres era 0 en la primera lectura (8:00:4x). 19-nov: tenía 3 libres a las 8:00:47 y se llenó a las 08:03:50; ese tramo no cuenta como hueco.",
                 "Celda amarilla (20-nov 09:59:07): sigue libre al terminar las lecturas; la duración (hasta las 9:59:45) es un mínimo.",
                 "Muchos huecos duran 2 s: la plaza aparece libre en una lectura y ya está ocupada en la siguiente. 20-nov: fallaron 116 de las 3.360 lecturas rápidas (3 %), así que pueden faltar huecos ese día.",
                 "La tabla por minutos del gráfico «huecos CIMA (8-10)» está en la pestaña «Minutos CIMA»."])

    # ===== Minutos CIMA =====  A Minuto | B Cima | C días con dato | D | P08 días
    src = meta.get(NUEVA) or meta.get("Huecos CIMA", [])
    if NUEVA not in meta:   # disposición antigua: rejilla en G–M de «Huecos CIMA»
        src = [[x for x in r[6:]] for r in src]
    viejo = leer_rejilla(src, "P08")
    ws = wb.create_sheet(NUEVA)
    c08 = 5; mins = list(range(8 * 60, 10 * 60))
    cabs = ["Minuto", "Cima", "P08 días con dato", ""] + [f"P08 {corto(f)}" for f in dias_cima]
    cabecera(ws, cabs, bordes=False)
    calc = {f: minuto_si(timeline(cambios, f, "P08"), mins[0], mins[-1]) for f in dias_cima if f not in viejo}
    for i, m in enumerate(mins, 2):
        k = hm(m); R = f"{L(c08)}{i}:{L(c08+len(dias_cima)-1)}{i}"
        fila = [k, f'=IF(C{i}=0,"",SUM({R})/C{i})', f"=COUNT({R})", ""]
        for f in dias_cima:
            v = viejo[f].get(k) if f in viejo else calc[f][k]
            fila.append("" if v is None else v)
        ws.append(fila)
        for j, cc in enumerate(ws[ws.max_row], 1):
            cc.font = F
            if j == 2: cc.number_format = "0%"; cc.font = FB; cc.alignment = CEN
            elif j == 3: cc.alignment = CEN
            elif j >= c08: cc.number_format = SINO; cc.alignment = CEN
    lineas = ["Tabla del gráfico «huecos CIMA (8-10)»: «Sí» = en algún momento de ese minuto (de :00 a :59) hubo al menos una plaza libre, según las lecturas cada 2 s.",
              f"Porcentaje = días con «Sí» entre los días con dato ({lista_dias(dias_cima)}). El minuto 8:00 cuenta desde la primera lectura (8:00:47)."]
    if nota_fallos(): lineas.append(nota_fallos())
    notas(ws, lineas)
    plan[NUEVA] = {"rows": ws.max_row, "cols": len(cabs), "anchos": [70, 70, 95, 20] + [95] * (len(cabs) - 4)}

    wb.save(f"{DIR}/hoja.xlsx")
    plan["_nuevos"] = nuevos; plan["_dias"] = [dias[0], dias[-1], len(dias)]; plan["_existe_minutos_cima"] = NUEVA in meta
    json.dump(plan, open(f"{DIR}/plan.json", "w"), ensure_ascii=False, indent=1)
    print(json.dumps({"nuevos": nuevos, "dias": plan["_dias"], "filas_datos": len(todas)}, ensure_ascii=False))

# ---------------- peticiones batchUpdate ----------------
def requests(DIR, temp_ids, real_ids):
    plan = json.load(open(f"{DIR}/plan.json")); rq = []
    for t, tid in temp_ids.items():
        p = plan[t]; rid = real_ids[t]
        rq.append({"updateSheetProperties": {"properties": {"sheetId": rid, "gridProperties": {"rowCount": p["rows"] + 5, "columnCount": max(p["cols"], 2)}}, "fields": "gridProperties.rowCount,gridProperties.columnCount"}})
        rq.append({"updateCells": {"range": {"sheetId": rid}, "fields": "userEnteredValue,userEnteredFormat"}})
        rq.append({"copyPaste": {"source": {"sheetId": tid, "startRowIndex": 0, "endRowIndex": p["rows"], "startColumnIndex": 0, "endColumnIndex": p["cols"]},
                                 "destination": {"sheetId": rid, "startRowIndex": 0, "endRowIndex": p["rows"], "startColumnIndex": 0, "endColumnIndex": p["cols"]},
                                 "pasteType": "PASTE_NORMAL"}})
        # anchos de columna, agrupando los iguales
        a = p["anchos"]; i = 0
        while i < len(a):
            j = i
            while j + 1 < len(a) and a[j + 1] == a[i]: j += 1
            rq.append({"updateDimensionProperties": {"range": {"sheetId": rid, "dimension": "COLUMNS", "startIndex": i, "endIndex": j + 1}, "properties": {"pixelSize": a[i]}, "fields": "pixelSize"}})
            i = j + 1
    for tid in temp_ids.values(): rq.append({"deleteSheet": {"sheetId": tid}})
    return rq

# ---------------- gráficos (una sola vez, al cambiar la disposición) ----------------
CHART_IDS = {"P01": 1107054316, "P02": 1638101012, "P03": 401959572, "P04": 458861227, "P05": 1181970230, "P06": 272187300,
             "P07": 941048436, "P08": 683107057, "P09": 635423222, "P10": 1041676577, "P11": 421173187, "P12": 605346005, "P13": 1539378726}
def charts(minutos_cima_id):
    def rng(sid, c, r1): return {"sourceRange": {"sources": [{"sheetId": sid, "startRowIndex": 0, "endRowIndex": r1, "startColumnIndex": c, "endColumnIndex": c + 1}]}}
    def rgb(r, g, b): return {"red": r, "green": g, "blue": b}
    def axis(x, y, pct=False):
        ax = [{"position": "BOTTOM_AXIS", "title": x, "format": {"fontFamily": "Roboto"}},
              {"position": "LEFT_AXIS", "title": y, "format": {"fontFamily": "Roboto"}}]
        if pct: ax[1]["viewWindowOptions"] = {"viewWindowMin": 0, "viewWindowMax": 1, "viewWindowMode": "EXPLICIT"}
        return ax
    def spec(title, ax, dom, series):
        return {"title": title, "fontName": "Roboto", "titleTextFormat": {"fontFamily": "Roboto"}, "hiddenDimensionStrategy": "SKIP_HIDDEN_ROWS_AND_COLUMNS",
                "basicChart": {"chartType": "LINE", "legendPosition": "BOTTOM_LEGEND", "headerCount": 1, "axis": ax, "domains": [{"domain": dom}], "series": series}}
    rq = []; S = SHEET_IDS["Series"]; claro = rgb(0.61960787, 0.7490196, 0.8784314); oscuro = rgb(0.11764706, 0.30980393, 0.46666667)
    for k, c in enumerate(CODES):
        b = 1 + 3 * k
        ser = [{"series": rng(S, b, 842), "targetAxis": "LEFT_AXIS", "color": claro, "lineStyle": {"type": "MEDIUM_DASHED", "width": 2}},
               {"series": rng(S, b + 1, 842), "targetAxis": "LEFT_AXIS", "color": oscuro, "lineStyle": {"type": "SOLID", "width": 3}},
               {"series": rng(S, b + 2, 842), "targetAxis": "LEFT_AXIS", "color": claro, "lineStyle": {"type": "MEDIUM_DASHED", "width": 2}}]
        rq.append({"updateChartSpec": {"chartId": CHART_IDS[c], "spec": spec(f"{NOMBRES[c]} ({c}) – plazas libres: mediana y percentiles 10 y 90", axis("Hora", "Plazas libres"), rng(S, 0, 842), ser)}})
    H = SHEET_IDS["Huecos por minuto"]; azul = rgb(0.12156863, 0.30588236, 0.47058824); nar = rgb(0.9254902, 0.4862745, 0.1882353)
    lab = {"type": "CUSTOM", "placement": "BELOW", "textFormat": {"fontFamily": "Roboto"}, "customLabelData": rng(H, 0, 27)}
    rq.append({"updateChartSpec": {"chartId": 1869620801, "spec": spec("Días con alguna plaza libre en cada minuto (9:00–9:25)", axis("Minuto", "% de días", True), rng(H, 0, 27),
        [{"series": rng(H, 1, 27), "targetAxis": "LEFT_AXIS", "color": azul, "pointStyle": {"size": 5}, "dataLabel": lab},
         {"series": rng(H, 2, 27), "targetAxis": "LEFT_AXIS", "color": nar, "pointStyle": {"size": 5}, "dataLabel": lab}])}})
    Fr = SHEET_IDS["Franjas Pamplona"]
    rq.append({"updateChartSpec": {"chartId": 1094092465, "spec": spec("Días con alguna plaza libre en cada franja de 5 min (8:00–10:00), Pamplona", axis("Franja de 5 minutos", "% de días", True), rng(Fr, 0, 25),
        [{"series": rng(Fr, 1, 25), "targetAxis": "LEFT_AXIS", "color": nar, "pointStyle": {"size": 5}},
         {"series": rng(Fr, 2, 25), "targetAxis": "LEFT_AXIS", "color": rgb(0.2, 0.6, 0.29803923), "pointStyle": {"size": 5}}])}})
    M = minutos_cima_id
    rq.append({"updateChartSpec": {"chartId": 333164317, "spec": spec("Días con alguna plaza libre en cada minuto (8:00–9:59), Cima", axis("Minuto", "% de días", True), rng(M, 0, 121),
        [{"series": rng(M, 1, 121), "targetAxis": "LEFT_AXIS", "color": rgb(0.6, 0.2, 0.6), "pointStyle": {"size": 4}}])}})
    return rq

if __name__ == "__main__":
    cmd = sys.argv[1]
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if cmd == "build": build(sys.argv[2], repo)
    elif cmd == "requests":
        temp = json.loads(sys.argv[3]); real = dict(SHEET_IDS); real.update(json.loads(sys.argv[4]) if len(sys.argv) > 4 else {})
        print(json.dumps(requests(sys.argv[2], temp, real), ensure_ascii=False, separators=(",", ":")))
    elif cmd == "charts": print(json.dumps(charts(int(sys.argv[2])), ensure_ascii=False, separators=(",", ":")))
