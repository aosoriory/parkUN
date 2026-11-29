// Pasarela al contador de uso (Worker park-estadistica de Cloudflare).
// La app y uso.html llaman aquí (mismo dominio) en vez de ir directos a workers.dev, porque en España
// los operadores bloquean direcciones de Cloudflare durante los partidos de LaLiga y la petición se quedaba colgada.
// Los servidores de Vercel no sufren ese bloqueo.
const WORKER = "https://park-estadistica.aosoriory.workers.dev/uso";

module.exports = async function handler(req, res) {
  if (req.method !== "GET" && req.method !== "POST") { res.status(405).json({ ok: false }); return; }
  const headers = { "Content-Type": "application/json" };
  const clave = req.headers["x-clave"];
  if (clave) headers["X-Clave"] = clave;
  let body;
  if (req.method === "POST") body = typeof req.body === "string" ? req.body : JSON.stringify(req.body || {});
  try {
    const r = await fetch(WORKER, { method: req.method, headers, body, signal: AbortSignal.timeout(10000) });
    const txt = await r.text();
    res.setHeader("Cache-Control", "no-store");
    res.setHeader("Content-Type", "application/json; charset=utf-8");
    res.status(r.status).send(txt);
  } catch (e) {
    res.status(502).json({ ok: false, error: "contador: " + String(e && e.message || e) });
  }
}

