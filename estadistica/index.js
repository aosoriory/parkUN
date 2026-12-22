// Cloudflare Worker "park-estadistica": cada minuto (entre las 7:00 y las 21:00, hora de Madrid)
// lee la página de aparcamientos de la UNAV y guarda en D1 las plazas libres de cada parking (tabla lecturas).
// Franja rápida (8:00–9:59): además, dentro de cada minuto lee la página cada 2 s y anota solo los CAMBIOS,
// con el segundo exacto (tabla cambios), para ver cuándo entran y salen coches.
// Necesita: un enlace (binding) a la base D1 "parkun-estadistica" con el nombre DB, y un Cron Trigger "* * * * *".
const TARGET = "https://www.unav.edu/web/gestion-de-espacios/aparcamientos";
const DESDE_MIN = 7 * 60;      // 7:00 (antes 6:00; cambiado el 24 nov 2026)
const HASTA_MIN = 21 * 60;     // 21:00 (incluida)
// Antes 8:45–9:30 (pensada para Ismael y Arquitectura); desde el 19 nov 2026, 8:00–9:59 para incluir Cima (P08).
// Se anotan los cambios de todos los parkings, así que Ismael y Arquitectura también quedan cubiertos de 8 a 10.
const RAPIDA_DESDE = 8 * 60;        // 8:00
const RAPIDA_HASTA = 9 * 60 + 59;   // 9:59 (incluida)
const PASO_MS = 2000;               // una lectura cada 2 s
const LECTURAS_POR_MINUTO = 28;     // 28 × 2 s = 56 s; el límite gratuito es de 50 peticiones por ejecución
const SIN_ELECTRICAS = ["P06", "P07", "P13"];
// En la franja rápida no se anotan estos parkings (24 nov 2026: Amigos ya no interesa para los huecos).
// Sus lecturas normales de cada minuto (tabla lecturas) se siguen guardando.
const SIN_RAPIDA = ["P05"];
// Sábados, domingos y festivos no se lee nada (orden de Al, 16 nov 2026).
// Festivos de Pamplona (calendario de la Comunidad Foral + locales), según pamplona.es:
// 2026: https://www.pamplona.es/en/node/21697 · 2027: https://www.pamplona.es/en/node/15434
// (2027: falta el festivo local de Pamplona, pendiente de publicar en el BON; añadirlo cuando salga).
const FESTIVOS = new Set([
  "2026-11-30", "2026-12-03", "2026-12-08", "2026-12-25",
  "2027-01-01", "2027-01-06", "2027-03-19", "2027-03-25", "2027-03-26", "2027-03-29",
  "2027-05-01", "2027-10-12", "2027-11-01", "2027-12-03", "2027-12-06", "2027-12-08", "2027-12-25",
]);

function madrid(ts) {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-CA", {
    timeZone: "Europe/Madrid", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23", weekday: "short",
  }).formatToParts(new Date(ts)).map(x => [x.type, x.value]));
  return { fecha: `${p.year}-${p.month}-${p.day}`, hora: `${p.hour}:${p.minute}`, horaSeg: `${p.hour}:${p.minute}:${p.second}`, min: Number(p.hour) * 60 + Number(p.minute), finde: p.weekday === "Sat" || p.weekday === "Sun" };
}

function texto(html) {
  return html.replace(/<[^>]*>/g, " ").replace(/&nbsp;/g, " ").replace(/&amp;/g, "&").replace(/\s+/g, " ").trim();
}
function codigo(t) {
  const m = t.match(/P(\d{2})/);
  if (m) return "P" + m[1];
  const l = t.toLowerCase();
  if (l.includes("madrid")) return "P10";
  if (l.includes("ibaeta")) return "P11";
  if (l.includes("miram")) return "P12";
  if (l.includes("igara")) return "P13";
  return null;
}
function ultimoNumero(t) {
  const n = t.match(/\d+/g);
  return n && n.length ? parseInt(n[n.length - 1], 10) : null;
}
// Misma lógica que la app: la primera lista válida son las plazas generales y la segunda, las eléctricas.
function interpretar(html) {
  const listas = [...html.matchAll(/<ul[^>]*>([\s\S]*?)<\/ul>/gi)]
    .map(m => m[1])
    .filter(u => { const t = texto(u); return t.includes("P01") || t.includes("COMEDORES"); });
  const gen = {}, ele = {};
  const lis = u => [...u.matchAll(/<li[^>]*>([\s\S]*?)<\/li>/gi)].map(m => texto(m[1]));
  if (listas[0]) for (const t of lis(listas[0])) { const c = codigo(t); if (c) gen[c] = ultimoNumero(t); }
  if (listas[1]) for (const t of lis(listas[1])) {
    const c = codigo(t);
    if (c && !SIN_ELECTRICAS.includes(c)) { const n = ultimoNumero(t); if (n !== null) ele[c] = n; }
  }
  return { gen, ele };
}

async function registrar(env, ts) {
  const { fecha, hora } = madrid(ts);
  let resultado = "";
  try {
    let html = "", err = "";
    for (let i = 0; i < 2 && !html; i++) {
      try {
        const r = await fetch(TARGET, { headers: { "User-Agent": "Mozilla/5.0", "Accept-Language": "es-ES,es;q=0.9" }, signal: AbortSignal.timeout(8000) });
        if (!r.ok) { err = "HTTP " + r.status; continue; }
        const t = await r.text();
        if (t.length < 500) { err = "respuesta demasiado corta"; continue; }
        html = t;
      } catch (e) { err = String((e && e.message) || e); }
    }
    if (!html) throw new Error(err || "sin respuesta");
    const { gen, ele } = interpretar(html);
    const codes = [...new Set([...Object.keys(gen), ...Object.keys(ele)])].sort();
    if (!codes.length) throw new Error("no se reconoció ningún aparcamiento");
    resultado = codes.length + " parkings guardados: " + codes.join(",");
    await env.DB.batch(codes.map(c =>
      env.DB.prepare("INSERT INTO lecturas (ts, fecha, hora, code, libres, electricas) VALUES (?,?,?,?,?,?)")
        .bind(Math.floor(ts / 1000), fecha, hora, c, gen[c] ?? null, ele[c] ?? null)));
  } catch (e) {
    await env.DB.prepare("INSERT INTO errores (ts, fecha, hora, mensaje) VALUES (?,?,?,?)")
      .bind(Math.floor(ts / 1000), fecha, hora, String((e && e.message) || e)).run();
    resultado = "ERROR: " + String((e && e.message) || e);
  }
  return resultado;
}

// Trozo de la página con las dos listas de parkings (lo único que interesa comparar).
function bloque(html) {
  const i = html.indexOf("P01");
  if (i < 0) return null;
  const a = html.lastIndexOf("<ul", i);
  const b1 = html.indexOf("</ul>", i);
  if (a < 0 || b1 < 0) return null;
  const b2 = html.indexOf("</ul>", b1 + 5);
  return html.slice(a, (b2 < 0 ? b1 : b2) + 5);
}

async function leer() {
  const r = await fetch(TARGET, { headers: { "User-Agent": "Mozilla/5.0", "Accept-Language": "es-ES,es;q=0.9" }, signal: AbortSignal.timeout(4000) });
  if (!r.ok) throw new Error("HTTP " + r.status);
  return r.text();
}

const dormir = ms => new Promise(r => setTimeout(r, ms));

// Dentro de un minuto: lee cada 2 s, guarda TODAS las lecturas del minuto en una fila (tabla minutos) y,
// aparte, solo los cambios con su segundo exacto (tabla cambios). Pocas sentencias por ejecución (límite de D1).
async function rapida(env, t0) {
  let previo = {};
  try {
    const f = await env.DB.prepare("SELECT v, ts_ms FROM estado2 WHERE k='todos'").first();
    if (f && t0 - f.ts_ms < 10 * 60 * 1000) previo = JSON.parse(f.v);
  } catch (e) { /* sin estado previo: la primera lectura será el punto de partida */ }
  const ahora = { ...previo };
  const cambios = [];
  const muestras = [];
  let ultimo = null, ultimoObj = null, fallos = 0, ultimoError = "";
  for (let i = 0; i < LECTURAS_POR_MINUTO; i++) {
    const espera = t0 + i * PASO_MS - Date.now();
    if (espera > 0) await dormir(espera);
    const t = Date.now();
    try {
      const html = await leer();
      const ms = Date.now() - t;
      const b = bloque(html);
      if (!b) throw new Error("página sin lista de parkings");
      if (b === ultimo) { muestras.push([t - t0, ms, "="]); continue; }   // igual que la anterior: no se analiza (ahorra CPU)
      ultimo = b;
      const { gen, ele } = interpretar(b);
      const obj = {};
      const { fecha, horaSeg } = madrid(t);
      for (const c of new Set([...Object.keys(gen), ...Object.keys(ele)])) {
        if (SIN_RAPIDA.includes(c)) continue;
        const l = gen[c] ?? null, e = ele[c] ?? null, p = ahora[c];
        obj[c] = [l, e];
        if (!p || p[0] !== l || p[1] !== e) {
          cambios.push([t, fecha, horaSeg, c, l, e, p ? p[0] : null]);
          ahora[c] = [l, e];
        }
      }
      ultimoObj = obj;
      muestras.push([t - t0, ms, obj]);
    } catch (e) { fallos++; ultimoError = String((e && e.message) || e); muestras.push([t - t0, Date.now() - t, "ERR: " + ultimoError]); }
  }
  const m = madrid(t0);
  const sentencias = [
    env.DB.prepare("INSERT INTO minutos (ts_ms, fecha, hora, lecturas, fallos, muestras) VALUES (?,?,?,?,?,?)")
      .bind(t0, m.fecha, m.hora, muestras.length, fallos, JSON.stringify(muestras)),
    env.DB.prepare("INSERT OR REPLACE INTO estado2 (k, v, ts_ms) VALUES ('todos', ?, ?)").bind(JSON.stringify(ahora), Date.now()),
  ];
  for (let i = 0; i < cambios.length; i += 14) {   // máx. 100 parámetros por sentencia
    const trozo = cambios.slice(i, i + 14);
    sentencias.push(env.DB.prepare(
      "INSERT INTO cambios (ts_ms, fecha, hora, code, libres, electricas, libres_antes) VALUES " + trozo.map(() => "(?,?,?,?,?,?,?)").join(",")
    ).bind(...trozo.flat()));
  }
  if (fallos >= LECTURAS_POR_MINUTO / 2) {
    sentencias.push(env.DB.prepare("INSERT INTO errores (ts, fecha, hora, mensaje) VALUES (?,?,?,?)")
      .bind(Math.floor(t0 / 1000), m.fecha, m.hora, "franja rápida: " + fallos + " lecturas fallidas (" + ultimoError + ")"));
  }
  await env.DB.batch(sentencias);
}

export default {
  async scheduled(event, env, ctx) {
    const ts = event.scheduledTime || Date.now();
    const { min, fecha, finde } = madrid(ts);
    if (min < DESDE_MIN || min > HASTA_MIN) return;   // fuera de horario: no hace nada
    if (finde || FESTIVOS.has(fecha)) return;         // sábado, domingo o festivo: no hace nada
    ctx.waitUntil(registrar(env, ts));
    if (min >= RAPIDA_DESDE && min <= RAPIDA_HASTA) ctx.waitUntil(rapida(env, Date.now()));
  },
  // Uso de la app Ubi (29 nov 2026):
  //  POST /uso  {id, instalada, ciudad}  → cada móvil anota, una vez al día, si la abre instalada o en el navegador.
  //             id es un número al azar guardado en el móvil; no hay ningún dato personal.
  //  GET  /uso  con la cabecera X-Clave igual al secreto CLAVE_USO → recuentos para la pantalla privada de Al.
  async fetch(req, env) {
    const url = new URL(req.url);
    const origen = req.headers.get("Origin") || "";
    const permitido = /^https:\/\/(ubi-un|parkun)[a-z0-9-]*\.vercel\.app$/.test(origen) || /^http:\/\/localhost(:\d+)?$/.test(origen);
    const cors = { "Access-Control-Allow-Origin": permitido ? origen : "https://ubi-un.vercel.app", "Access-Control-Allow-Headers": "Content-Type, X-Clave", "Access-Control-Allow-Methods": "GET, POST, OPTIONS", "Vary": "Origin" };
    const json = (o, s = 200) => new Response(JSON.stringify(o), { status: s, headers: { ...cors, "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" } });
    if (url.pathname !== "/uso") return new Response("park-estadistica: solo guarda datos; no hay nada que ver aquí.", { status: 404 });
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    if (req.method === "POST") {
      let b = {}; try { b = await req.json(); } catch (_) {}
      const id = String(b.id || "");
      if (!/^[a-z0-9]{8,40}$/.test(id)) return json({ ok: false }, 400);
      const ciudad = ["pamplona", "madrid", "sansebastian"].includes(b.ciudad) ? b.ciudad : null;
      const { fecha } = madrid(Date.now());
      await env.DB.prepare("INSERT INTO uso (id, fecha, instalada, ciudad) VALUES (?1, ?2, ?3, ?4) ON CONFLICT(id, fecha) DO UPDATE SET instalada = MAX(instalada, excluded.instalada), ciudad = COALESCE(excluded.ciudad, ciudad)")
        .bind(id, fecha, b.instalada ? 1 : 0, ciudad).run();
      return json({ ok: true });
    }
    if (req.method === "GET") {
      if (!env.CLAVE_USO || req.headers.get("X-Clave") !== env.CLAVE_USO) return json({ ok: false, error: "clave" }, 401);
      const hoy = madrid(Date.now()).fecha;
      const menos = n => madrid(Date.now() - n * 86400000).fecha;
      const q = async (desde) => (await env.DB.prepare(
        "SELECT COUNT(DISTINCT id) AS total, COUNT(DISTINCT CASE WHEN instalada = 1 THEN id END) AS instalada FROM uso WHERE fecha >= ?1").bind(desde).first());
      const dias = (await env.DB.prepare(
        "SELECT fecha, COUNT(DISTINCT id) AS total, COUNT(DISTINCT CASE WHEN instalada = 1 THEN id END) AS instalada FROM uso WHERE fecha >= ?1 GROUP BY fecha ORDER BY fecha").bind(menos(29)).all()).results;
      const ciudades = (await env.DB.prepare(
        "SELECT COALESCE(ciudad, '?') AS ciudad, COUNT(DISTINCT id) AS total FROM uso WHERE fecha >= ?1 GROUP BY ciudad ORDER BY total DESC").bind(menos(29)).all()).results;
      const siempre = await env.DB.prepare("SELECT COUNT(DISTINCT id) AS total, COUNT(DISTINCT CASE WHEN instalada = 1 THEN id END) AS instalada, MIN(fecha) AS desde FROM uso").first();
      // Personas distintas por semana (de lunes a domingo), últimas 12 semanas
      const semanas = (await env.DB.prepare(
        "SELECT date(fecha, '-' || ((CAST(strftime('%w', fecha) AS INT) + 6) % 7) || ' days') AS lunes, COUNT(DISTINCT id) AS total FROM uso WHERE fecha >= ?1 GROUP BY lunes ORDER BY lunes").bind(menos(83)).all()).results;
      return json({ ok: true, hoy, dia: await q(hoy), semana: await q(menos(6)), mes: await q(menos(29)), siempre, dias, ciudades, semanas });
    }
    return json({ ok: false }, 405);
  },
};
