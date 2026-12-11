/* Pipistrelle : interface (reprise de la maquette), branchée sur l'API.
   Toute valeur venant de la base ou d'un site passe par E() avant d'entrer dans le HTML. */
"use strict";
(() => {
const $ = id => document.getElementById(id);
const E = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const U = u => /^https?:\/\//i.test(String(u || "")) ? String(u) : "#";        // liens : http(s) seulement
const SYM = {EUR: "€", GBP: "£", USD: "$", CHF: "CHF"};
let PAYS = {FR: "France", UK: "Royaume-Uni", DE: "Allemagne", IT: "Italie", NL: "Pays-Bas", CN: "Chine", AT: "Autriche", BE: "Belgique", ES: "Espagne"};
const RT = {direct: "Direct", proxy: "Proxy", vpn: "VPN", flare: "FlareSolverr"};
/* icône de l'accès dans la colonne Contrôle du stock : flamme (FlareSolverr), bouclier (VPN), relais (proxy) */
const ico = d => `<svg class="ia" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const ICO_ACCES = {
  flare: ico('<path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/>'),
  vpn: ico('<path d="M12 22s8-3.5 8-10V5l-8-3-8 3v7c0 6.5 8 10 8 10z"/>'),
  proxy: ico('<path d="M16 3h5v5"/><path d="M4 20 21 3"/><path d="M21 16v5h-5"/><path d="M15 15l6 6"/><path d="M4 4l5 5"/>'),
};
const money = (v, c) => v == null ? "—" : Number(v).toFixed(2).replace(".", ",") + " " + (SYM[c] || E(c || ""));   // devise échappée : elle vient d'un import ou d'un revendeur
let NOW = Date.now();
const ago = t => { if (!t) return "jamais"; const m = Math.round((NOW - t) / 60e3); return m < 2 ? "à l'instant" : m < 60 ? `il y a ${m} min` : m < 1440 ? `il y a ${Math.round(m / 60)} h` : `il y a ${Math.round(m / 1440)} j`; };
const agoS = s => ago(s ? s * 1000 : 0);
const store = {get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : v; } catch (e) { return d; } },
               set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* stockage indisponible */ } }};
const plural = (n, s, p) => `${n} ${n > 1 ? (p || s + "s") : s}`;

/* ------------------------------------------------------------------ messages, API */
let toastT = 0;
function toast(msg, ko) {
  let t = document.querySelector(".toast");
  if (!t) { t = document.createElement("div"); t.className = "toast"; t.setAttribute("role", "status"); document.body.appendChild(t); }
  t.textContent = msg; t.classList.toggle("ko", !!ko); t.hidden = false;
  clearTimeout(toastT); toastT = setTimeout(() => { t.hidden = true; }, ko ? 6000 : 2600);
}
let CSRF = "", SESSION = {connecte: false, compte: true};
async function api(path, opt = {}) {
  const method = opt.method || "GET", o = {method, headers: {}, credentials: "same-origin"};
  if (method !== "GET") o.headers["X-CSRF-Token"] = CSRF;
  if (opt.body !== undefined) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(opt.body); }
  const r = await fetch(path, o);
  const ct = r.headers.get("content-type") || "";
  const d = ct.includes("json") ? await r.json() : await r.text();
  if (r.status === 401 && path.startsWith("/api/admin")) { SESSION.connecte = false; route(); }
  if (!r.ok) throw new Error((d && d.erreur) || `Erreur ${r.status}`);
  return d;
}
const patch = (path, body) => api(path, {method: "PATCH", body});
const post = (path, body) => api(path, {method: "POST", body: body || {}});
async function session() { const s = await api("/api/session"); CSRF = s.csrf; SESSION = s; $("vers").textContent = `Pipistrelle ${s.version}`; return s; }
const wait = ms => new Promise(r => setTimeout(r, ms));
async function charge(btn, fn, texte) {     // indicateur de chargement sur le bouton pendant l'action
  if (!btn || btn.classList.contains("charge")) return;
  const avant = btn.textContent;
  btn.classList.add("charge"); btn.disabled = true; if (texte) btn.textContent = texte;
  try { return await fn(); }
  finally { if (btn.isConnected) { btn.classList.remove("charge"); btn.disabled = false; btn.textContent = avant; } }
}
/* tri des colonnes (clic sur l'en-tête : croissant, décroissant, ordre d'origine) et filtre texte */
const TRI = {}, RENDU = {}, GARDE = {};     // GARDE[id] : filtre en plus du texte (ligne principale → visible ?)
const nombre = v => { const m = String(v).trim().match(/^-?\d[\d\s\u202f.,]*(?=\s*(?:€|£|\$|CHF|ms|%|\(|\/|$))/); if (!m) return null; const t = m[0].replace(/[\s\u202f]/g, ""); const n = parseFloat(/,\d{1,2}$/.test(t) ? t.replace(/\./g, "").replace(",", ".") : t.replace(/,/g, "")); return isNaN(n) ? null : n; };
const cleTri = (tr, i) => { const c = tr.cells[i]; return !c ? "" : c.dataset.tri !== undefined ? c.dataset.tri : c.textContent.trim(); };
const groupes = tb => { const g = []; for (const tr of [...tb.rows]) { if (g.length && tr.classList.contains("dt")) g[g.length - 1].push(tr); else g.push([tr]); } return g; };
function appliquer(id) {
  const t = $(id); if (!t || !t.tBodies[0]) return;
  const s = TRI[id], tb = t.tBodies[0];
  [...t.tHead.rows[0].cells].forEach((th, i) => { const on = s && s.col === i; th.classList.toggle("asc", !!on && s.dir > 0); th.classList.toggle("desc", !!on && s.dir < 0); if (th.classList.contains("tri")) th.setAttribute("aria-sort", on ? (s.dir > 0 ? "ascending" : "descending") : "none"); });
  if (s) {
    const gs = groupes(tb).filter(g => g[0].cells.length > 1);
    gs.sort((a, b) => { const x = cleTri(a[0], s.col), y = cleTri(b[0], s.col), nx = nombre(x), ny = nombre(y);
      return (nx !== null && ny !== null ? nx - ny : String(x).localeCompare(String(y), "fr", {numeric: true, sensitivity: "base"})) * s.dir; });
    gs.forEach(g => g.forEach(tr => tb.appendChild(tr)));
  }
  const f = document.querySelector(`[data-filtre="${id}"]`), q = f ? f.value.trim().toLowerCase() : "";
  const garde = GARDE[id]; let vus = 0;
  groupes(tb).forEach(g => { const txt = g.map(tr => tr.textContent + " " + [...tr.querySelectorAll("input:not([type=checkbox]),select")].map(i => i.value).join(" ")).join(" ").toLowerCase();
    const cache = (!!q && !txt.includes(q)) || (!!garde && !garde(g[0])); g.forEach(tr => { tr.hidden = cache; }); if (!cache) vus++; });
  const vide = document.querySelector(`[data-vide="${id}"]`); if (vide) vide.hidden = vus > 0 || !tb.querySelector("tr[data-row]");
}
function triable(id, rendu) {
  const t = $(id); RENDU[id] = rendu;
  try { TRI[id] = JSON.parse(store.get("pipistrelle-tri-" + id, "null")); } catch (e) { TRI[id] = null; }
  [...t.tHead.rows[0].cells].forEach(th => { if (!th.classList.contains("nt") && th.textContent.trim()) { th.classList.add("tri"); th.tabIndex = 0; th.title = "Trier"; } });
  const clic = th => { const i = th.cellIndex, s = TRI[id]; TRI[id] = !s || s.col !== i ? {col: i, dir: 1} : s.dir > 0 ? {col: i, dir: -1} : null; store.set("pipistrelle-tri-" + id, JSON.stringify(TRI[id])); rendu(); };
  t.tHead.addEventListener("click", e => { const th = e.target.closest("th.tri"); if (th) clic(th); });
  t.tHead.addEventListener("keydown", e => { const th = e.target.closest("th.tri"); if (th && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); clic(th); } });
}
document.addEventListener("input", e => { const id = e.target.dataset && e.target.dataset.filtre; if (id) appliquer(id); });
async function suivreTache(id, max = 600) {
  for (let i = 0; i < max; i++) { const t = await api("/api/admin/taches/" + encodeURIComponent(id)); if (t.statut !== "en_cours") return t; await wait(1500); }
  return {statut: "erreur", resultat: "Délai dépassé"};
}

/* ------------------------------------------------------------------ thème */
const isDark = () => { const t = document.documentElement.dataset.theme; return t ? t === "dark" : matchMedia("(prefers-color-scheme: dark)").matches; };
const theme = v => { const t = {clair: "light", sombre: "dark"}[v]; if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme; };

const drapeau = c => { c = String(c || "").toUpperCase(); if (c === "UK") c = "GB"; return /^[A-Z]{2}$/.test(c) ? String.fromCodePoint(...[...c].map(x => 0x1F1E6 + x.charCodeAt(0) - 65)) : ""; };
const pleine = on => { document.documentElement.classList.toggle("pleine", on); store.set("pipistrelle-pleine", on ? "1" : "0"); };
/* ------------------------------------------------------------------ état du scanner (barre du haut) */
/* barre du haut : trois pastilles (scanner, sortie avec IP et drapeau, prochain passage avec un anneau) */
let ETAT = null;
const duree = s => s < 60 ? `${Math.max(0, Math.round(s))} s` : s < 3600 ? `${Math.round(s / 60)} min` : s < 86400 ? `${Math.floor(s / 3600)} h ${String(Math.floor(s % 3600 / 60)).padStart(2, "0")}` : `${Math.floor(s / 86400)} j ${Math.floor(s % 86400 / 3600)} h`;
const INTERVALLES = [2, 5, 10, 15, 30, 60, 120, 360, 1440, 2880];      // minutes : jusqu'à 1 h, 2 h, 6 h, 24 h, 48 h
const minutes = n => n < 60 ? `${n} min` : n % 60 ? `${Math.floor(n / 60)} h ${String(n % 60).padStart(2, "0")}` : `${n / 60} h`;
function pastilles() {
  const e = ETAT; if (!e) return;
  const scan = $("p-scan"), ip = e.sortie_ip, vpn = e.sortie === "VPN";
  scan.classList.toggle("off", !e.scanner);
  $("stt").textContent = e.scanner ? "Scanner actif" : "Scanner en pause";
  scan.title = (e.scanner ? `Scanner actif : ${e.revendeurs || 0} revendeurs suivis` : "Scanner en pause : aucun revendeur n'est lu")
    + (e.dernier ? ` · dernier passage ${agoS(e.dernier)}` : "");
  const so = $("p-sortie"), vko = vpn && e.vpn_actif === false; so.hidden = false;
  so.classList.toggle("dir", !vpn); so.classList.toggle("vpn", vpn && e.vpn_actif === true); so.classList.toggle("vpnko", vko);
  $("p-sortie-t").innerHTML = `${vpn ? "VPN" : "Directe"} ${ip ? `${drapeau(ip.pays)} <span class="adr">${E(ip.ip)}</span>` : vpn && e.vpn_pays ? E(e.vpn_pays) : ""}`;
  so.title = ip ? `IP de sortie du scanner (${ip.via === "vpn" ? "par le VPN" : "directe"}) : ${ip.ip}${ip.pays ? " (" + ip.pays + ")" : ""}`
      + (ip.vpn && ip.via !== "vpn" ? ` · VPN : ${ip.vpn.ip}${ip.vpn.pays ? " (" + ip.vpn.pays + ")" : ""}` : "")
    : vpn ? "Tout le scanner sort par le VPN" : "Le scanner sort en direct (sans VPN)";
  if (vko) so.title = "VPN injoignable au dernier relevé de l'IP de sortie (toutes les 30 min)" + (ip ? " · " + so.title : "");
  prochain();
}
function prochain() {
  const e = ETAT, p = $("p-proch"); if (!e) return;
  if (!e.scanner || !e.prochain) { p.hidden = true; return; }
  p.hidden = false;
  const reste = e.prochain - (e.maintenant + (Date.now() - e.recu) / 1000), iv = Math.max(60, e.intervalle || 300);
  $("p-anneau").style.setProperty("--p", reste <= 0 ? 1 : Math.min(1, Math.max(0, 1 - reste / iv)).toFixed(3));
  $("p-proch-t").textContent = reste <= 0 ? "en cours" : duree(reste);
  p.title = reste <= 0 ? "Passage en cours" : `Prochain passage dans ${duree(reste)}`;
}
setInterval(prochain, 1000);
async function etat() {
  try {
    const e = await api("/api/etat");
    ETAT = {...e, recu: Date.now()};
    const ip = e.sortie_ip;
    SORTIE = ip || null;
    if (RS && !$("s-reseau").hidden) ipboxR();
    pastilles();
    pleine(!!e.pleine_largeur);
  } catch (x) { $("stt").textContent = /protégée/.test(x.message) ? "Vue protégée" : "État indisponible"; $("p-sortie").hidden = $("p-proch").hidden = true; }
}

/* ================================================================== VUE PUBLIQUE */
let D = null, sel = "", FS = store.get("pipistrelle-famille", "all");
const vu = new Set(); let premier = true, AC = null;
const FB = k => ((D && D.familles) || FAMS || []).find(f => f.cle === k);
let FAMS = null;                                                     // familles et modèles (assistant, flux)
const MODS = () => ((D && D.familles) || FAMS || []).flatMap(f => f.modeles.map(m => ({...m, famille: f.cle, fam_on: f.active})));
const ML = k => (MODS().find(m => m.code === k) || {nom: k}).nom;
const vb = p => (D.revendeurs.find(v => v.id === p.revendeur) || {nom: p.revendeur_nom, pays: p.pays, acces: p.acces});
const DISP = () => D ? D.devise.devise : "EUR";
const conv = p => p.prix_converti == null || p.prix_converti <= 0 ? Infinity : p.prix_converti;   // 0 € : prix non lu
const shown = p => p.prix_converti != null
  ? money(p.prix_converti, DISP()) + (D.devise.prix_origine && p.devise && p.devise !== DISP() ? ` <small class="mu" style="font-weight:500">(${money(p.prix, p.devise)})</small>` : "")
  : (p.prix != null ? money(p.prix, p.devise) : "—");
const dot = k => { const f = FB((MODS().find(m => m.code === k) || {}).famille); return `<i class="fd" style="background:${E((f || {}).couleur || "#888")}"></i>`; };

function bip() {
  try {
    AC = AC || new (window.AudioContext || window.webkitAudioContext)();
    const o = AC.createOscillator(), g = AC.createGain(), t = AC.currentTime;
    o.type = "sine"; o.frequency.setValueAtTime(880, t); o.frequency.setValueAtTime(1175, t + .18);
    g.gain.setValueAtTime(.001, t); g.gain.exponentialRampToValueAtTime(.25, t + .02); g.gain.exponentialRampToValueAtTime(.001, t + .5);
    o.connect(g).connect(AC.destination); o.start(t); o.stop(t + .55);
  } catch (e) { /* son indisponible */ }
}

async function charger() {
  try { D = await api("/api/fiches"); }
  catch (e) {
    if (/protégée/.test(e.message)) {
      $("pub").hidden = true; $("pub-login").hidden = false;
      $("pub-login").innerHTML = '<div class="login"><h2>Vue protégée</h2><p class="mu">Le stock n\'est visible qu\'après connexion.</p><a class="btn p" href="#admin" style="display:inline-flex;align-items:center;text-decoration:none">Se connecter</a></div>';
    } else toast("Stock indisponible : " + e.message, 1);
    return;
  }
  $("pub").hidden = false; $("pub-login").hidden = true;
  NOW = D.maintenant * 1000; PAYS = {...PAYS, ...D.pays};
  const ins = new Set(D.fiches.filter(p => p.stock).map(p => p.id));
  if (!premier && $("snd").checked && [...ins].some(i => !vu.has(i))) bip();
  vu.clear(); ins.forEach(i => vu.add(i)); premier = false;
  fills(); stock();
}
function fills() {
  const a = D.revendeurs, c0 = $("fc").value, v0 = $("fv").value;
  $("fc").innerHTML = '<option value="">Tous les pays</option>' + [...new Set(a.map(v => v.pays))].sort().map(c => `<option value="${E(c)}">${E(PAYS[c] || c)}</option>`).join("");
  $("fv").innerHTML = '<option value="">Tous les revendeurs</option>' + a.map(v => `<option value="${E(v.id)}">${E(v.nom)} (${E(v.pays)})</option>`).join("");
  $("fc").value = c0; $("fv").value = v0;
}
function card(k, l, L, couleur) {
  const a = L.filter(p => p.modele === k), i = a.filter(p => p.stock).sort((x, y) => conv(x) - conv(y));
  if (!a.length) return "";
  const b = i[0], vus = a.map(p => p.vu_en_stock || 0);
  return `<button class="mc ${b ? "in" : ""} ${sel === k ? "sel" : ""}" data-m="${E(k)}"${couleur ? ` style="--fc:${E(couleur)}"` : ""}><h3>${E(l)}<span class="c">${b ? i.length + " en stock" : "rupture"}</span></h3><div class="pr">${b ? (conv(b) !== Infinity ? money(b.prix_converti, DISP()) + " <small>dès</small>" : b.prix > 0 ? money(b.prix, b.devise) + " <small>dès</small>" : "<small>prix non lu</small>") : "—"}</div><div class="v">${b ? (drapeau(vb(b).pays) || "(" + E(vb(b).pays) + ")") + " " + E(vb(b).nom) : "Vu en stock " + agoS(Math.max(...vus))}</div></button>`;
}
/* blocs mis en avant : réglages de l'administrateur (Réglages → Affichage) */
const TRIS = {
  prix: (x, y) => conv1(x) - conv1(y) || x.ordre - y.ordre,
  prix_desc: (x, y) => (!!y.st.length - !!x.st.length) || conv1(y) - conv1(x) || x.ordre - y.ordre,
  stock: (x, y) => y.st.length - x.st.length || conv1(x) - conv1(y) || x.ordre - y.ordre,
  pays: (x, y) => { const px = pays1(x), py = pays1(y); return (px !== "FR") - (py !== "FR") || (PAYS[px] || px).localeCompare(PAYS[py] || py, "fr") || conv1(x) - conv1(y) || x.ordre - y.ordre; },
  nom: (x, y) => x.m.nom.localeCompare(y.m.nom, "fr", {numeric: true}) || x.ordre - y.ordre,
  catalogue: (x, y) => x.ordre - y.ordre,
};
const conv1 = b => b.st.length ? conv(b.st[0]) : Infinity;            // meilleur prix en stock (rupture : à la fin)
const pays1 = b => (b.st[0] || b.a[0]).pays;                          // pays de la meilleure offre
function mur(fams, L) {
  const A = D.affichage || {}, w = $("wall");
  w.hidden = A.mur === false;
  if (w.hidden) { w.innerHTML = ""; return; }
  if (!D.fiches.length) { w.innerHTML = '<p class="mu" style="grid-column:1/-1">Aucune fiche suivie pour l\'instant : ajoute un revendeur dans l\'administration.</p>'; return; }
  const Lw = A.mur_pays ? L.filter(p => p.pays === A.mur_pays) : L;
  let blocs = [];
  fams.forEach(f => f.modeles.filter(m => m.actif).forEach(m => {
    const a = Lw.filter(p => p.modele === m.code); if (!a.length) return;
    const st = a.filter(p => p.stock).sort((x, y) => conv(x) - conv(y));
    if ((A.mur_stock === "stock" && !st.length) || (A.mur_stock === "rupture" && st.length)) return;
    blocs.push({m, f, a, st, ordre: blocs.length});
  }));
  blocs.sort(TRIS[A.mur_tri] || TRIS.catalogue);
  if (A.mur_max > 0) blocs = blocs.slice(0, A.mur_max);
  const bloc = b => card(b.m.code, b.m.nom, Lw, b.f.couleur);
  if (FS === "all" && A.mur_familles !== false) {
    w.innerHTML = fams.map(f => {
      const c = blocs.filter(b => b.f === f); if (!c.length) return "";
      return `<div class="fh"><i class="fd" style="background:${E(f.couleur)}"></i>${E(f.nom)} <span>${Lw.filter(p => p.stock && p.famille === f.cle).length} en stock</span></div>` + c.map(bloc).join("");
    }).join("");
  } else w.innerHTML = blocs.map(bloc).join("");
  if (!blocs.length) w.innerHTML = `<p class="mu" style="grid-column:1/-1">Aucune carte ${A.mur_stock === "stock" ? "en stock" : A.mur_stock === "rupture" ? "en rupture" : ""}${A.mur_pays ? " chez un revendeur " + E(PAYS[A.mur_pays] || A.mur_pays) : ""} pour l'instant.</p>`;
  const groupes = FS === "all" && A.mur_familles !== false;
  MUR_N = groupes ? Math.max(0, ...fams.map(f => blocs.filter(b => b.f === f).length)) : blocs.length;
  colonnesMur();
}
/* blocs : autant de colonnes que la largeur le permet (180 px au moins chacun), lignes équilibrées, sans place vide */
let MUR_N = 0;
function colonnesMur() {
  const w = $("wall"); if (!w || w.hidden || !MUR_N) return;
  const large = w.clientWidth, gap = 10, min = large < 520 ? 150 : 180;
  const max = Math.max(1, Math.floor((large + gap) / (min + gap)));
  const lignes = Math.ceil(MUR_N / max), cols = Math.min(max, Math.ceil(MUR_N / lignes));
  w.style.gridTemplateColumns = `repeat(${cols}, minmax(0, 1fr))`;
}
if (window.ResizeObserver) new ResizeObserver(() => colonnesMur()).observe($("wall"));
else window.addEventListener("resize", colonnesMur);
function stock() {
  if (!D) return;
  const ALL = D.fiches;
  if (FS !== "all" && !(FB(FS) || {}).active) FS = "all";
  const L = ALL.filter(p => FS === "all" || p.famille === FS), ins = L.filter(p => p.stock);
  $("nv").textContent = D.revendeurs.length;
  $("ttl").textContent = FS === "all" ? "Cartes en stock" : `Cartes ${FB(FS).nom} en stock`;
  $("fams").innerHTML = [{cle: "all", nom: "Toutes", couleur: ""}, ...D.familles.filter(f => f.active && (FS === f.cle || ALL.some(p => p.famille === f.cle)))].map(f => {
    const n = ALL.filter(p => p.stock && (f.cle === "all" || p.famille === f.cle)).length;
    return `<button role="tab" aria-selected="${FS === f.cle}" class="${FS === f.cle ? "on" : ""}" data-f="${E(f.cle)}"${f.couleur ? ` style="--fc:${E(f.couleur)}"` : ""}>${f.couleur ? `<i class="fd" style="background:${E(f.couleur)}"></i>` : ""}${E(f.nom)} <span>${n}</span></button>`;
  }).join("");
  $("kpis").innerHTML = `<div class="kpi"><b class="g">${ins.length}</b><span>fiches en stock</span></div><div class="kpi"><b>${ins.filter(p => p.pays === "FR").length}</b><span>en France</span></div><div class="kpi"><b>${L.length}</b><span>fiches suivies</span></div>`;
  const fams = D.familles.filter(f => f.active && (FS === "all" || f.cle === FS));
  mur(fams, L);
  if (sel && !L.some(p => p.modele === sel)) sel = "";
  const q = $("q").value.toLowerCase(), c = $("fc").value, fv = $("fv").value, os = $("fs").checked;
  const order = MODS().map(m => m.code);
  const R = L.filter(p => (!sel || p.modele === sel) && (!c || p.pays === c) && (!fv || p.revendeur === fv) && (!os || p.stock)
      && (!q || (p.ref + " " + p.description + " " + vb(p).nom + " " + ((FB(p.famille) || {}).nom || "")).toLowerCase().includes(q)))
    .sort((a, b) => b.stock - a.stock || order.indexOf(a.modele) - order.indexOf(b.modele) || conv(a) - conv(b));
  $("tbl").tBodies[0].innerHTML = R.map(p => {
    const v = vb(p);
    const quand = p.controle ? agoS(p.controle) : "pas encore lu", via = p.acces && p.acces !== "direct" ? RT[p.acces] || p.acces : "";
    const ctl = via ? `<span class="tag t-fx" title="Lu via ${E(via)}">${quand}${ICO_ACCES[p.acces] || ""}<span class="vh"> via ${E(via)}</span></span>` : `<span class="tag t-mu">${quand}</span>`;
    return `<tr class="cl ${p.stock ? "in" : ""}" tabindex="0" title="Ouvrir la fiche chez ${E(v.nom)}"><td data-l="Référence" class="ref" title="${E(p.ref || "")}">${E(p.ref || "—")}</td><td data-l="Carte"><span>${dot(p.modele)} <a href="${E(U(p.url))}" target="_blank" rel="noopener noreferrer">${E(p.description)}</a><span class="go" aria-hidden="true">↗</span></span></td><td data-l="Revendeur" class="rv" title="${E(PAYS[v.pays] || v.pays)}">${drapeau(v.pays) || `(${E(v.pays)})`} ${E(v.nom)}</td><td data-l="Stock">${p.stock ? '<span class="tag t-ok">En stock</span>' : '<span class="tag t-ko">Rupture</span>'}</td><td data-l="Vu en stock" data-tri="${p.stock ? 9e12 : (p.vu_en_stock || 0)}">${p.stock ? "maintenant" : agoS(p.vu_en_stock)}</td><td data-l="Prix TTC" class="num price" data-tri="${p.prix_converti ?? ""}"><span>${shown(p)}</span></td><td data-l="Contrôle" data-tri="${p.controle || 0}">${ctl}</td></tr>`;
  }).join("") || `<tr><td colspan="7" class="empty">Aucune fiche pour ces filtres.</td></tr>`;
  const dv = D.devise, taux = dv.source === "bce" && dv.date ? `au taux BCE du ${dv.date.split("-").reverse().join("/")}` : "au taux saisi à la main";
  $("cnt").textContent = `${R.length} fiche${R.length > 1 ? "s" : ""} affichée${R.length > 1 ? "s" : ""} sur ${L.length}. Prix TTC convertis en ${DISP()} ${taux}${dv.prix_origine ? ", prix d'origine entre parenthèses" : ""}.`;
  appliquer("tbl");
  const last = Math.max(0, ...ALL.map(p => p.controle || 0));
  $("maj").textContent = last ? `Mise à jour ${agoS(last)}` : "";
}
$("fams").addEventListener("click", e => { const b = e.target.closest("[data-f]"); if (!b) return; FS = b.dataset.f; sel = ""; store.set("pipistrelle-famille", FS); stock(); });
$("wall").addEventListener("click", e => { const b = e.target.closest(".mc"); if (b) { sel = sel === b.dataset.m ? "" : b.dataset.m; stock(); } });
["q", "fc", "fv", "fs"].forEach(i => $(i).addEventListener("input", stock));
$("snd").checked = store.get("pipistrelle-son", "0") === "1";
$("ar").checked = store.get("pipistrelle-auto", "1") === "1";
$("snd").addEventListener("change", e => { store.set("pipistrelle-son", e.target.checked ? "1" : "0"); if (e.target.checked) { try { AC = AC || new (window.AudioContext || window.webkitAudioContext)(); AC.resume(); } catch (x) { /* rien */ } bip(); } });
$("ar").addEventListener("change", e => store.set("pipistrelle-auto", e.target.checked ? "1" : "0"));

/* ================================================================== ADMINISTRATION */
const ST = {ok: ["t-ok", "Opérationnel"], wa: ["t-wa", "À surveiller"], ko: ["t-ko", "En échec"], off: ["t-mu", "Désactivé"]};
const hist = h => h ? `<div class="hist">${[...h].map((x, i) => `<i class="${{k: "k", w: "w", f: "f"}[x] || ""}" style="height:${x === "k" ? 100 : 40 + ((i * 37) % 60)}%"></i>`).join("")}</div>` : '<span class="mini">aucun passage</span>';
const sc = s => `style="color:var(${s == null ? "--mu" : s >= 80 ? "--ok" : s >= 50 ? "--wa" : "--ko"})"`;
let V = [], ADM = null, open = "", TEST = null;
const RES = {direct: ["t-ok", "✓ lu en direct"], repare: ["t-fx", "✓ lu après réparation"], partiel: ["t-wa", "! lecture partielle"], echec: ["t-ko", "✗ échec"]};
const etatTest = v => {
  if (!TEST) return "";
  if (TEST.en_cours === v.id) return '<span class="tag t-mu etat-test"><i class="spin"></i>Test en cours…</span>';
  const r = TEST.faits[v.id];
  if (!r) return v.actif ? '<span class="tag t-mu etat-test">en attente</span>' : "";
  const [c, l] = RES[r.resultat] || RES.echec;
  return `<span class="tag ${c} etat-test" title="${E(r.erreur || "")}">${l} · ${r.fiches} fiche${r.fiches > 1 ? "s" : ""}</span>`;
};
async function admin() { ADM = await api("/api/admin/revendeurs"); V = ADM.revendeurs; NOW = ADM.maintenant * 1000; PAYS = {...PAYS, ...ADM.pays}; adminR(); }
function detail(v) {
  const p = v.passages, ivs = [...new Set([...INTERVALLES, v.intervalle])].sort((a, b) => a - b);
  const devs = [...new Set(["EUR", "GBP", "USD", "CHF", v.devise])];
  const fams = ADM.familles.map(f => `<label><input type="checkbox" data-fam="${E(f.cle)}" ${!v.familles.length || v.familles.includes(f.cle) ? "checked" : ""}> <i class="fd" style="background:${E(f.couleur)}"></i>${E(f.nom)}</label>`).join("");
  const ev = (v.journal || []).map(j => `<li><span class="mu">${agoS(j.ts)}</span> · ${E(j.detail)}</li>`).join("") || '<li class="mu">Aucun évènement récent</li>';
  return `<tr class="dt" data-dt="${E(v.id)}"><td colspan="9" class="full"><div class="dgrid">
   <div class="dbox"><h4>Lecture</h4><div class="form"><label>Adresse lue<input data-v="url" value="${E(v.url)}"></label><label>Méthode<select data-v="adapter">${Object.entries(ADM.methodes).map(([k, l]) => `<option value="${E(k)}" ${k === v.adapter ? "selected" : ""}>${E(l)}</option>`).join("")}</select></label><label title="Pas plus souvent que : le réglage général s'applique s'il est plus long">Intervalle propre<select data-v="intervalle">${ivs.map(n => `<option value="${n}" ${n === v.intervalle ? "selected" : ""}>${minutes(n)}</option>`).join("")}</select>${v.intervalle_applique > v.intervalle ? `<span class="mini">appliqué : ${minutes(v.intervalle_applique)} (réglage général, plus long)</span>` : ""}</label></div><p class="mu" style="font-size:13px;margin:10px 0 6px">Familles suivies chez ce revendeur</p><div class="chips">${fams}</div></div>
   <div class="dbox"><h4>Accès réseau</h4><div class="form"><label>Accès utilisé<select data-v="acces">${Object.entries(RT).map(([k, l]) => `<option value="${k}" ${k === v.acces ? "selected" : ""}>${l}</option>`).join("")}<option value="auto">Automatique (échelle)</option></select></label><label>Pays · devise<span style="display:flex;gap:6px"><select data-v="pays" style="flex:1">${Object.keys(PAYS).map(c => `<option value="${E(c)}" ${c === v.pays ? "selected" : ""}>${E(PAYS[c])}</option>`).join("")}</select><select data-v="devise">${devs.map(c => `<option ${c === v.devise ? "selected" : ""}>${E(c)}</option>`).join("")}</select></span></label><label>Alertes<select data-v="alertes"><option value="regles" ${v.alertes !== "jamais" ? "selected" : ""}>Selon les règles générales</option><option value="jamais" ${v.alertes === "jamais" ? "selected" : ""}>Jamais pour ce revendeur</option></select></label></div>
     <div style="display:flex;flex-direction:column;gap:8px;margin-top:10px"><label class="sw"><input type="checkbox" data-v="reparer" ${v.reparer ? "checked" : ""}> Réparer automatiquement si refus</label><label class="sw"><input type="checkbox" data-v="retour_direct" ${v.retour_direct ? "checked" : ""}> Revenir en direct dès que possible</label></div></div>
   <div class="dbox"><h4>Santé</h4><dl class="kv"><dt>Score</dt><dd class="score" ${sc(v.score)}>${v.score == null ? "—" : v.score + " / 100"}</dd><dt>Fiches</dt><dd>${v.fiches} (${v.en_stock} en stock)</dd><dt>${v.historique.length} passages</dt><dd>${p.direct} directs, ${p.repare} réparés, ${p.partiel} partiels, ${p.echec} échecs</dd><dt>Dernière lecture</dt><dd>${agoS(v.dernier)}</dd></dl>
     ${v.erreur ? `<p style="margin:10px 0 0;font-size:13.5px;color:var(${v.etat === "ko" ? "--ko" : "--wa"})">${E(v.erreur)}</p>` : ""}
     <ul class="errs" style="margin-top:8px">${ev}</ul></div>
   </div><div class="dact"><button class="btn" data-t="${E(v.id)}">Repasser dans l'assistant</button><button class="btn" data-r="${E(v.id)}">Lire maintenant</button><button class="btn" style="color:var(--ko)" data-del="${E(v.id)}">Supprimer</button><button class="btn p" data-x="${E(v.id)}">Enregistrer</button></div></td></tr>`;
}
function adminR() {
  $("sn").textContent = V.length;
  $("passage").textContent = ADM.dernier ? `Dernier passage ${agoS(ADM.dernier)}` : "Aucun passage pour l'instant";
  const on = V.filter(v => v.actif);
  $("sum").innerHTML = `<div><b>${on.filter(v => v.etat === "ok").length}</b><span>opérationnels</span></div><div><b>${on.filter(v => v.acces !== "direct" || ADM.vpn_tout).length}</b><span>via proxy, VPN ou FlareSolverr</span></div><div><b>${on.filter(v => v.etat === "wa" || v.etat === "ko").length}</b><span>à surveiller ou en échec</span></div><div><b>${on.reduce((a, v) => a + v.fiches, 0)}</b><span>fiches suivies</span></div>`;
  $("vt").tBodies[0].innerHTML = V.map(v => {
    const [t, l] = ST[v.actif ? v.etat : "off"];
    return `<tr class="cl ${v.actif ? "" : "off"} ${open === v.id ? "open" : ""} ${TEST && TEST.en_cours === v.id ? "teste" : ""}" data-row="${E(v.id)}" tabindex="0" aria-expanded="${open === v.id}">
    <td data-l="Revendeur" class="vn" data-tri="${E(v.nom)}">${E(v.nom)}<span class="go" aria-hidden="true">${open === v.id ? "▴" : "▾"}</span><small>${E(v.methode)}</small></td><td data-l="Pays" class="pays" data-tri="${E(PAYS[v.pays] || v.pays)}" title="${E(v.pays)}"><span class="drap" aria-hidden="true">${drapeau(v.pays)}</span> ${E(PAYS[v.pays] || v.pays)}</td><td data-l="État" data-tri="${{ok: 0, wa: 1, ko: 2, off: 3}[v.actif ? v.etat : "off"]}"><span class="tag ${t}">${l}</span>${etatTest(v)}</td>
    <td data-l="Accès">${v.acces === "direct" && ADM.vpn_tout ? '<span class="tag t-fx" title="Réglage « Tout le scanner passe par le VPN » : ton IP n\'est pas vue par ce revendeur">VPN</span>' : `<span class="tag ${v.acces === "direct" ? "t-mu" : "t-fx"}">${E(RT[v.acces] || v.acces)}</span>`}</td><td data-l="Fiches" class="num">${v.fiches}</td><td data-l="24 derniers passages" data-tri="${(v.historique.match(/o/g) || []).length}">${hist(v.historique)}</td>
    <td data-l="Score" class="num score" data-tri="${v.score ?? -1}" ${sc(v.score)}>${v.score == null ? "—" : v.score}</td><td data-l="Actif" data-tri="${v.actif ? 1 : 0}"><label class="sw"><input type="checkbox" data-on="${E(v.id)}" ${v.actif ? "checked" : ""} aria-label="Activer ${E(v.nom)}"></label></td>
    <td class="act"><div class="acts"><button class="btn s" data-d="${E(v.id)}" aria-expanded="${open === v.id}">${open === v.id ? "Fermer ▴" : "Détails ▾"}</button></div></td></tr>${open === v.id ? detail(v) : ""}`;
  }).join("") || `<tr><td colspan="9" class="empty">Aucun revendeur : ajoute le premier avec l'assistant.</td></tr>`;
  const n = {tous: V.length, actifs: on.length, off: V.length - on.length};
  for (const k in n) $("vtn-" + k).textContent = n[k];
  appliquer("vt");
}
/* liste des revendeurs : tous, seulement les activés ou seulement les désactivés (choix gardé dans ce navigateur) */
let VUE_VT = store.get("pipistrelle-vue-vt", "tous");
if (!["tous", "actifs", "off"].includes(VUE_VT)) VUE_VT = "tous";
$("vtvue").querySelector(`[value="${VUE_VT}"]`).checked = true;
GARDE.vt = tr => VUE_VT === "tous" || !tr.dataset.row || tr.classList.contains("off") === (VUE_VT === "off");
$("vtvue").addEventListener("change", e => { VUE_VT = e.target.value; store.set("pipistrelle-vue-vt", VUE_VT); appliquer("vt"); });
async function lire(id, btn) {
  await charge(btn, async () => {
    try {
      const t = await suivreTache((await post(`/api/admin/revendeurs/${encodeURIComponent(id)}/lire`)).tache);
      toast(t.statut === "fini" ? `Lecture terminée : ${t.resultat.fiches} fiches (${{direct: "direct", repare: "réparé", partiel: "partiel", echec: "échec"}[t.resultat.resultat] || ""})` : "Lecture en échec : " + t.resultat, t.statut !== "fini");
    } catch (e) { toast(e.message, 1); }
  }, "Lecture…");
  await admin();
}
$("v-admin").addEventListener("click", async e => {
  const t = e.target.closest("[data-d],[data-t],[data-x],[data-r],[data-del],[data-go],#testall"); if (!t || !$("s-admin").contains(t) && !t.dataset.go) return;
  if (t.dataset.go) location.hash = t.dataset.go;
  if (t.dataset.d) { open = open === t.dataset.d ? "" : t.dataset.d; adminR(); }
  if (t.dataset.x) {
    const row = document.querySelector(`[data-dt="${CSS.escape(t.dataset.x)}"]`), g = k => row.querySelector(`[data-v="${k}"]`);
    const fams = [...row.querySelectorAll("[data-fam]")], on = fams.filter(f => f.checked).map(f => f.dataset.fam);
    const body = {url: g("url").value.trim(), adapter: g("adapter").value, intervalle: +g("intervalle").value, acces: g("acces").value, pays: g("pays").value, devise: g("devise").value, alertes: g("alertes").value, reparer: g("reparer").checked, retour_direct: g("retour_direct").checked, familles: on.length === fams.length ? [] : on};
    try { await patch("/api/admin/revendeurs/" + encodeURIComponent(t.dataset.x), body); toast("Revendeur enregistré"); open = ""; await admin(); } catch (x) { toast(x.message, 1); }
  }
  if (t.dataset.r) lire(t.dataset.r, t);
  if (t.dataset.del) {
    if (!t.dataset.ok) { t.dataset.ok = 1; t.textContent = "Confirmer la suppression"; return; }
    try { await api("/api/admin/revendeurs/" + encodeURIComponent(t.dataset.del), {method: "DELETE"}); toast("Revendeur supprimé"); open = ""; await admin(); } catch (x) { toast(x.message, 1); }
  }
  if (t.dataset.t) { const v = V.find(x => x.id === t.dataset.t); W.source = v.id; $("u").value = v.url; location.hash = "ajout"; start(); }
  if (t.id === "testall") {
    await charge(t, async () => {
      try {
        const id = (await post("/api/admin/revendeurs/tester")).tache;
        TEST = {en_cours: null, faits: {}, total: V.filter(v => v.actif).length}; adminR();
        let r = null;
        for (let i = 0; i < 3600; i++) {
          r = await api("/api/admin/taches/" + encodeURIComponent(id));
          if (r.progression) {
            const avant = Object.keys(TEST.faits).length;
            TEST = r.progression;
            const n = Object.keys(TEST.faits).length;
            t.textContent = `Test ${Math.min(n + (TEST.en_cours ? 1 : 0), TEST.total)} / ${TEST.total}…`;
            if (n !== avant) await admin();          // état, score et passages du revendeur qui vient d'être testé
            else if (TEST.en_cours) adminR();
          }
          if (r.statut !== "en_cours") break;
          await wait(1000);
        }
        toast(r.statut === "fini" ? `Test complet : ${r.resultat.direct} directs, ${r.resultat.repare} réparés, ${r.resultat.partiel} partiels, ${r.resultat.echec} échecs` : r.resultat, r.statut !== "fini");
      } catch (x) { toast(x.message, 1); }
    }, "Test en cours…");
    await admin();
  }
});
$("vt").addEventListener("change", async e => {
  const i = e.target.dataset.on; if (!i) return;
  try { await patch("/api/admin/revendeurs/" + encodeURIComponent(i), {actif: e.target.checked}); await admin(); } catch (x) { toast(x.message, 1); e.target.checked = !e.target.checked; }
});

/* ------------------------------------------------------------------ assistant d'ajout */
const RUNG = [["direct", "Direct", "ton IP"], ["proxy", "Proxy", "rotation des proxys"], ["vpn", "VPN", "Gluetun"], ["flare", "FlareSolverr", "navigateur sans écran"]];
const allow = new Set(RUNG.map(r => r[0]));
$("rungsel").innerHTML = RUNG.map(([k, l, d]) => `<label><input type="checkbox" checked data-rg="${k}"> ${l} <span class="mu">· ${d}</span></label>`).join("");
$("rungsel").addEventListener("change", e => { const k = e.target.dataset.rg; if (k) e.target.checked ? allow.add(k) : allow.delete(k); });
let W = {step: 1, max: 1, id: null, st: null, smp: 0, choix: {}, source: null}, tm = 0;
const html_mode = () => W.st && ["html", "selecteurs"].includes((W.st.verdict || {}).adapter);
const lectureOK = () => W.st && W.st.lecture && W.st.lecture.complet;
function steps() {
  const L = ["Adresse", "Diagnostic", "Lecture", "Fiches", "Enregistrer"];
  $("steps").innerHTML = L.map((l, i) => `<button type="button" data-st="${i + 1}" class="${W.step === i + 1 ? "on" : ""} ${i + 1 < W.max ? "done" : ""}" ${i + 1 > W.max ? "disabled" : ""}><b>Étape ${i + 1}</b>${l}</button>`).join("");
  for (let i = 1; i <= 5; i++) $("w" + i).hidden = W.step !== i;
  $("wnav").hidden = W.step === 1;
  $("prev").disabled = W.step <= 1;
  const blk = W.step === 2 && W.max < 3 || W.step === 3 && !lectureOK();
  $("next").disabled = blk;
  $("next").textContent = W.step === 5 ? (W.st && W.st.source ? "Mettre à jour le revendeur" : "Ajouter le revendeur") : W.step === 3 && !lectureOK() ? "Corriger les champs en rouge" : "Continuer";
  if (W.step === 2 && W.st) diagR();
  if (W.step === 3) mapR(); if (W.step === 4) prodR(); if (W.step === 5) finR();
}
$("steps").addEventListener("click", e => { const b = e.target.closest("[data-st]"); if (b && !b.disabled) { W.step = +b.dataset.st; steps(); } });
$("prev").onclick = () => { W.step--; steps(); };
$("next").onclick = () => { if (W.step === 5) return save(); W.step++; W.max = Math.max(W.max, W.step); steps(); };
async function start() {
  const u = $("u").value.trim(); if (!u) { $("u").focus(); return; }
  clearTimeout(tm);
  if (!allow.size) { toast("Autorise au moins un accès", 1); return; }
  try {
    const r = await charge(document.querySelector("#uf button"), () => post("/api/admin/assistant", {url: u, echelons: [...allow], source_id: W.source || null}), "Lancement…");
    W = {step: 2, max: 2, id: r.id, st: null, smp: 0, choix: {}, source: W.source};
    $("final").innerHTML = "";
    $("verdict").innerHTML = `<div class="gauge">${gauge(0)}<div><h3>Diagnostic en cours</h3><p style="margin:4px 0 0" class="mu">${E(u)}</p></div></div>`;
    $("checks").innerHTML = ""; ladder({});
    steps(); poll();
  } catch (e) { toast(e.message, 1); }
}
let pollRates = 0;
async function poll() {
  try { W.st = await api("/api/admin/assistant/" + encodeURIComponent(W.id)); pollRates = 0; }
  catch (e) {     // une requête ratée (réseau, redémarrage) n'arrête plus le suivi : cinq essais avant de renoncer
    if (++pollRates < 5) { tm = setTimeout(poll, 1500); return; }
    pollRates = 0; toast(e.message + " : diagnostic non suivi, recharge la page", 1); return;
  }
  diagR();
  if (W.st.statut === "en_cours") { tm = setTimeout(poll, 700); return; }
  if (W.st.statut === "fini" && !W.st.verdict.echec) W.max = Math.max(W.max, 3);
  steps();
}
function ladder(state) {
  $("ladder").innerHTML = RUNG.map(([k, l]) => { const s = state[k] || ""; return `<div class="rung ${s}"><b>${l}</b><span>${!allow.has(k) ? "non autorisé" : s === "ok" ? "retenu" : s === "ko" ? "refusé" : s === "go" ? "essai…" : "pas nécessaire"}</span></div>`; }).join("");
}
function diagR() {
  const st = W.st; if (!st) return;
  ladder(st.ladder || {});
  $("checks").innerHTML = st.checks.map(c => {
    const done = ["ok", "wa", "ko", "fx"].includes(c.etat), cur = c.etat === "go";
    return `<div class="ck ${done ? c.etat : cur ? "go" : ""}"><span class="ic">${done ? {ok: "✓", wa: "!", ko: "×", fx: "✓"}[c.etat] : ""}</span><div><b>${E(c.titre)}</b> ${c.etat === "fx" ? '<span class="tag t-fx">réparé</span>' : ""}<p>${done ? E(c.detail) : cur ? "Vérification…" : "En attente"}</p>
    ${c.rep && c.rep.length && (done || cur) ? `<ul class="rep">${c.rep.map(([x, r]) => `<li><span class="tag ${r === "ok" ? "t-ok" : "t-ko"}">${r === "ok" ? "OK" : "refus"}</span>${E(x)}</li>`).join("")}</ul>` : ""}</div><span class="ms">${done && c.ms ? c.ms + " ms" : ""}</span></div>`;
  }).join("");
  if (st.statut === "en_cours") return;
  const v = st.verdict || {};
  if (st.statut === "erreur" || v.echec) {
    $("verdict").innerHTML = `<div class="gauge">${gauge(v.score || 1)}<div><h3>${E(v.titre || "Illisible")}</h3><p style="margin:4px 0 0" class="mu">${E(v.echec || st.erreur || "")}</p></div></div><ul><li>Requêtes envoyées : <b>${st.requetes}</b></li><li>Autorise d'autres accès (proxy, VPN, FlareSolverr) ou essaie une autre page du site.</li></ul>`;
    return;
  }
  const c = v.controles;
  $("verdict").innerHTML = `<div class="gauge">${gauge(v.score)}<div><h3>${E(v.titre)}</h3><p style="margin:4px 0 0" class="mu">${c.directs} contrôles directs, ${c.repares} réparé${c.repares > 1 ? "s" : ""}, ${c.reserves} réserve${c.reserves > 1 ? "s" : ""}, ${c.echecs} échec</p></div></div>
   <ul><li>Accès retenu : <b>${E(RT[v.acces] || v.acces)}</b></li><li>Méthode : <b>${E(v.methode)}</b></li><li>Plateforme : <b>${E(v.plateforme)}</b></li><li>Pays et devise : <b>${E(PAYS[v.pays] || v.pays)}, ${E(v.devise)}</b></li><li>Requêtes envoyées : <b>${st.requetes}</b></li>${v.champs_a_valider ? `<li>${plural(v.champs_a_valider, "champ")} à valider à l'étape Lecture</li>` : ""}</ul>`;
}
function gauge(s) {
  const c = s >= 80 ? "var(--ok)" : s >= 50 ? "var(--wa)" : s ? "var(--ko)" : "var(--ln)", L = 2 * Math.PI * 38;
  return `<svg viewBox="0 0 92 92" role="img" aria-label="Score ${s}"><circle cx="46" cy="46" r="38" fill="none" stroke="var(--ln)" stroke-width="9"/><circle cx="46" cy="46" r="38" fill="none" stroke="${c}" stroke-width="9" stroke-linecap="round" stroke-dasharray="${L * s / 100} ${L}" transform="rotate(-90 46 46)"/><text x="46" y="53" text-anchor="middle" font-family="Inter Tight,sans-serif" font-weight="700" font-size="22" fill="currentColor">${s || "…"}</text></svg>`;
}
function mapR() {
  const lec = W.st && W.st.lecture; if (!lec) { $("map").tBodies[0].innerHTML = ""; return; }
  if (W.smp >= lec.echantillons.length) W.smp = 0;
  $("samples").innerHTML = lec.echantillons.map((s, i) => `<button type="button" class="${W.smp === i ? "on" : ""}" data-sm="${i}" title="${E(s.url)}">${E(s.titre)}</button>`).join("");
  const edit = html_mode();
  $("map").tBodies[0].innerHTML = lec.champs.map(c => {
    const v = c.valeurs[W.smp], editable = edit && ["nom", "prix", "stock", "reference"].includes(c.champ);
    const tag = c.ok ? `<span class="tag t-ok">${c.lus} / ${c.sur}</span>` : `<span class="tag ${c.requis ? "t-ko" : "t-wa"}">${c.lus} / ${c.sur}${c.requis ? "" : " · facultatif"}</span>`;
    return `<tr><td data-l="Champ"><b>${E(c.libelle)}</b></td><td data-l="Source"><input class="in-f" data-mi="${E(c.champ)}" value="${E(c.selecteur || c.source)}" placeholder="sélecteur CSS, ex. .prix .ttc" ${editable ? "" : "readonly"}></td>
    <td data-l="Valeur lue" class="val">${v ? E(v) : '<span style="color:var(--ko)">rien de lu</span>'}</td><td data-l="État">${tag}</td></tr>
    ${!c.ok && c.proposition ? `<tr><td colspan="4" class="full"><div class="sug">Proposition : <code>${E(c.proposition.selecteur)}</code> donne « ${E(c.proposition.valeurs[0])} » sur les ${c.proposition.valeurs.length} pages.<button type="button" class="btn s" data-ap="${E(c.champ)}">Appliquer</button></div></td></tr>` : ""}`;
  }).join("");
  $("pages").innerHTML = (W.st.pages || []).map(p => `<div style="display:flex;gap:8px;align-items:center;padding:6px 0;border-bottom:1px solid var(--ln)"><code style="flex:1">${E(p.url)}</code><span class="tag t-ok">${E(p.detail)}</span></div>`).join("");
}
async function lecture(sels) {
  try { W.st = await post(`/api/admin/assistant/${encodeURIComponent(W.id)}/lecture`, {selecteurs: sels}); steps(); }
  catch (e) { toast(e.message, 1); }
}
$("w3").addEventListener("click", e => {
  const s = e.target.closest("[data-sm]"), a = e.target.closest("[data-ap]");
  if (s) { W.smp = +s.dataset.sm; mapR(); }
  if (a) { const c = W.st.lecture.champs.find(x => x.champ === a.dataset.ap); lecture({[c.champ]: c.proposition.selecteur}); }
});
$("w3").addEventListener("change", e => { const k = e.target.dataset.mi; if (k && !e.target.readOnly) lecture({[k]: e.target.value.trim()}); });
$("addp").onclick = async () => {
  const v = $("pu").value.trim(); if (!v || !W.id) return;
  $("addp").disabled = true;
  try { W.st = await post(`/api/admin/assistant/${encodeURIComponent(W.id)}/page`, {url: v}); $("pu").value = ""; toast("Page ajoutée"); mapR(); }
  catch (x) { toast(x.message, 1); }
  $("addp").disabled = false;
};
async function familles() { if (!FAMS) { try { FAMS = await api("/api/admin/cartes").then(d => d.familles); } catch (e) { FAMS = []; } } return FAMS; }
const modOpts = selk => (FAMS || []).map(f => `<optgroup label="${E(f.nom)}">${f.modeles.map(m => `<option value="${E(m.code)}" ${m.code === selk ? "selected" : ""}>${E(m.nom)}</option>`).join("")}</optgroup>`).join("");
const prodState = p => ({...p, ...(W.choix[p.i] || {})});
async function prodR() {
  await familles();
  const sx = $("showx").checked, all = (W.st.produits || []).map(prodState), L = all.filter(p => sx || p.modele !== "x");
  $("fcount").textContent = all.filter(p => p.suivre).length + " fiches suivies";
  $("xcount").textContent = all.filter(p => p.modele === "x").length + " kits et accessoires écartés";
  $("prods").tBodies[0].innerHTML = L.map(p => `<tr class="cl ${p.suivre ? "in" : ""}" data-prow="${p.i}" tabindex="0" style="${p.modele === "x" ? "opacity:.55" : ""}"><td data-l="Suivre" data-tri="${p.suivre ? 0 : 1}"><label class="sw"><input type="checkbox" data-pi="${p.i}" ${p.suivre ? "checked" : ""} ${["x", "?"].includes(p.modele) ? "disabled" : ""} aria-label="Suivre"></label></td><td data-l="Produit lu">${E(p.titre)}</td>
   <td data-l="Modèle" data-tri="${E(ML(p.modele))}"><select class="in-f" data-pm="${p.i}" style="min-height:34px;font-size:14px;width:auto">${p.modele === "x" ? '<option value="x" selected>Kit / accessoire</option>' : ""}${p.modele === "?" ? '<option value="?" selected>À classer</option>' : ""}${modOpts(p.modele)}${p.modele !== "x" ? '<option value="x">Kit / accessoire</option>' : ""}</select></td>
   <td data-l="Stock">${p.stock ? '<span class="tag t-ok">En stock</span>' : p.stock === false ? '<span class="tag t-mu">Rupture</span>' : '<span class="tag t-mu">?</span>'}</td><td data-l="Prix" class="num">${E(p.prix || "—")}</td></tr>`).join("") || '<tr><td colspan="5" class="empty">Aucun produit lu.</td></tr>';
  appliquer("prods");
}
$("w4").addEventListener("change", e => {
  const t = e.target; if (t.id === "showx") return prodR();
  if (t.dataset.pi) { const i = +t.dataset.pi; W.choix[i] = {...(W.choix[i] || {}), suivre: t.checked}; }
  if (t.dataset.pm) { const i = +t.dataset.pm, m = t.value; W.choix[i] = {modele: m, suivre: !["x", "?"].includes(m)}; }
  prodR();
});
function finR() {
  const v = W.st.verdict, src = W.st.source, iv = v.intervalle || 10, host = (() => { try { return new URL(W.st.url).hostname.replace(/^www\./, ""); } catch (e) { return ""; } })();
  if (!$("cn")) {
    $("final").innerHTML = `<label>Nom affiché<input id="cn" value="${E(src ? src.nom : host)}"></label><label>Pays<select id="cc">${Object.keys(PAYS).map(c => `<option value="${E(c)}" ${c === v.pays ? "selected" : ""}>${E(PAYS[c])}</option>`).join("")}</select></label><label>Devise<select id="cu">${[...new Set(["EUR", "GBP", "USD", "CHF", v.devise])].map(c => `<option ${c === v.devise ? "selected" : ""}>${E(c)}</option>`).join("")}</select></label>
     <label>Intervalle<select id="ci">${[...new Set([...INTERVALLES.filter(n => n >= 5), iv])].sort((a, b) => a - b).map(n => `<option value="${n}" ${n === iv ? "selected" : ""}>${minutes(n)}</option>`).join("")}</select></label><label>Accès<select id="cr">${RUNG.map(([k, l]) => `<option value="${k}" ${k === v.acces ? "selected" : ""}>${l}</option>`).join("")}<option value="auto">Automatique (échelle)</option></select></label><label>Alertes<select id="ca"><option value="regles">Selon les règles générales</option><option value="jamais">Jamais pour ce revendeur</option></select></label>`;
  }
  const n = (W.st.produits || []).map(prodState).filter(x => x.suivre);
  $("recap").innerHTML = `<dt>Adresse</dt><dd><code>${E(W.st.url)}</code></dd><dt>Méthode</dt><dd>${E(v.methode)}</dd><dt>Accès</dt><dd>${E(RT[v.acces] || v.acces)}, réparation automatique activée</dd><dt>Champs</dt><dd>${W.st.lecture.champs.filter(c => c.ok).map(c => E(c.libelle)).join(", ")} lus sur ${W.st.lecture.echantillons.length} / ${W.st.lecture.echantillons.length} pages</dd><dt>Fiches</dt><dd>${n.length} suivies sur ${new Set(n.map(x => x.modele)).size} modèles</dd><dt>Score</dt><dd class="score" ${sc(v.score)}>${v.score} / 100</dd>`;
}
async function save() {
  const produits = (W.st.produits || []).map(prodState).map(p => ({i: p.i, suivre: !!p.suivre, modele: p.modele}));
  try {
    const r = await charge($("next"), () => post(`/api/admin/assistant/${encodeURIComponent(W.id)}/enregistrer`, {nom: $("cn").value.trim(), pays: $("cc").value, devise: $("cu").value, intervalle: +$("ci").value, acces: $("cr").value, alertes: $("ca").value, produits}), "Enregistrement…");
    toast(W.st.source ? "Revendeur mis à jour" : "Revendeur ajouté");
    open = r.source_id; W = {step: 1, max: 1, id: null, st: null, smp: 0, choix: {}, source: null}; $("u").value = ""; $("final").innerHTML = "";
    location.hash = "admin";
  } catch (e) { toast(e.message, 1); }
}
$("uf").addEventListener("submit", e => { e.preventDefault(); W.source = null; start(); });
document.querySelector(".presets").addEventListener("click", e => { const b = e.target.closest("button"); if (b) { $("u").value = b.dataset.u; $("u").focus(); } });

/* ------------------------------------------------------------------ réseau */
let RS = null, IPS = null, SORTIE = null;
const ORD = {direct: "Ton IP, aucun intermédiaire", proxy: "Rotation entre les proxys joignables", vpn: "Tunnel Gluetun, changement de serveur après 3 refus", flare: "Navigateur sans écran"};
async function net() { RS = await api("/api/admin/reseau"); netR(); services(); }
function ipboxR() {   // tuiles du haut : sortie actuelle (avec son IP et son drapeau), IP du VPN, proxys
  const s = RS.reglages, px = RS.proxys;
  const tout = !!s["vpn.tout"], lu = e => IPS && IPS.find(r => r.echelon === e && r.ok);
  const ipVpn = lu("vpn") || (SORTIE && (SORTIE.via === "vpn" ? SORTIE : SORTIE.vpn)) || null;
  const ipDirect = tout ? null : (lu("direct") || (SORTIE && SORTIE.via !== "vpn" ? SORTIE : null));
  const ipAff = r => r ? `${drapeau(r.pays)} ${E(r.ip)}` : "—";
  $("ipbox").innerHTML = `<div><b>${tout ? "VPN" : "Directe"}${tout && RS.vpn_pays ? " · " + E(RS.vpn_pays) : ""}${tout && ipVpn ? " · " + ipAff(ipVpn) : !tout && ipDirect ? " · " + ipAff(ipDirect) : ""}</b><span>Sortie actuelle du scanner</span></div>`
    + (tout ? `<div><b>Jamais vue</b><span>Ton IP : aucune requête vers un revendeur ne part en direct</span></div>`
      : `<div><b>${ipVpn ? ipAff(ipVpn) : "—"}</b><span>IP du VPN (échelon VPN)</span></div>`)
    + `<div><b>${px.filter(p => p.etat === "ok").length} / ${px.length}</b><span>proxys joignables</span></div><div><b>${RS.hors_direct}</b><span>revendeurs hors accès direct</span></div>`;
}
function netR() {
  const s = RS.reglages, px = RS.proxys;
  ipboxR();
  const ech = s["reseau.echelle"];
  $("order").innerHTML = ech.map((k, i) => `<li data-k="${k}"><span><b>${RT[k]}</b> <small>· ${E(k === "flare" ? ORD.flare + ", sortie " + ({directe: "directe", vpn: "par le VPN", proxy: "par un proxy"}[s["flare.sortie"]]) : ORD[k])}</small></span><button type="button" class="btn s" data-up="${i}" ${i ? "" : "disabled"} aria-label="Monter">▲</button><button type="button" class="btn s" data-dn="${i}" ${i === ech.length - 1 ? "disabled" : ""} aria-label="Descendre">▼</button></li>`).join("");
  $("pxt").tBodies[0].innerHTML = px.map(p => `<tr><td data-l="Nom"><b>${E(p.nom)}</b></td><td data-l="Type">${E(p.type)}</td><td data-l="Adresse"><code>${E(p.adresse)}</code>${p.utilisateur ? ` <span class="mini">${E(p.utilisateur)}${p.mot_de_passe ? ":••••" : ""}</span>` : ""}</td><td data-l="Pays">${E(p.pays || "—")}</td><td data-l="Latence" class="num">${p.latence_ms ? p.latence_ms + " ms" : "—"}</td><td data-l="État">${p.etat === "ok" ? '<span class="tag t-ok">Joignable</span>' : p.etat === "ko" ? `<span class="tag t-ko" title="${E(p.erreur || "")}">Injoignable</span>` : '<span class="tag t-mu">Non testé</span>'}</td><td class="act"><div class="acts"><button type="button" class="btn s" data-pt="${p.id}">Tester</button><button type="button" class="btn s" data-px="${p.id}">Retirer</button></div></td></tr>`).join("") || '<tr><td colspan="7" class="empty">Aucun proxy : l\'échelon Proxy est sauté.</td></tr>';
  appliquer("pxt");
  document.querySelectorAll("#s-reseau [data-k]").forEach(el => { const v = s[el.dataset.k]; if (el.type === "checkbox") el.checked = !!v; else el.value = v ?? ""; });
  const pz = `${s["reseau.pause_min"]}-${s["reseau.pause_max"]}`, sp = $("pause");
  if (![...sp.options].some(o => o.value === pz)) sp.insertAdjacentHTML("beforeend", `<option value="${E(pz)}">${s["reseau.pause_min"]} à ${s["reseau.pause_max"]} s</option>`);
  sp.value = pz;
  $("uaperso-l").hidden = s["reseau.ua"] !== "perso";
}
async function services(frais) {
  try {
    const sv = await api("/api/admin/reseau/services" + (frais ? "?frais=1" : "")), v = sv.vpn, f = sv.flare;
    $("vpnst").className = "tag " + (v.joignable && !v.message ? "t-ok" : v.joignable ? "t-wa" : "t-ko");
    $("vpnst").textContent = v.joignable ? (v.ip ? `Connecté · ${v.ip}${v.pays_sortie ? " · " + v.pays_sortie : ""}` : v.message || "Proxy joignable") : v.message;
    $("flst").className = "tag " + (f.joignable ? "t-ok" : "t-ko");
    $("flst").textContent = f.joignable ? `Joignable${f.version ? " · v" + f.version : ""}${f.ms != null ? " · " + f.ms + " ms" : ""}` : f.message;
  } catch (e) { $("vpnst").textContent = $("flst").textContent = "État indisponible"; }
}
async function reglerReseau(k, v) { try { await patch("/api/admin/reseau", {[k]: v}); RS.reglages[k] = v; netR(); toast("Enregistré"); } catch (e) { toast(e.message, 1); netR(); } }
$("order").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  const ech = [...RS.reglages["reseau.echelle"]], i = +(b.dataset.up ?? b.dataset.dn), j = b.dataset.up !== undefined ? i - 1 : i + 1;
  [ech[i], ech[j]] = [ech[j], ech[i]]; reglerReseau("reseau.echelle", ech);
});
$("s-reseau").addEventListener("change", e => {
  const el = e.target;
  if (el.id === "pause") { const [a, b] = el.value.split("-").map(Number); patch("/api/admin/reseau", {"reseau.pause_min": a, "reseau.pause_max": b}).then(() => { RS.reglages["reseau.pause_min"] = a; RS.reglages["reseau.pause_max"] = b; toast("Enregistré"); }).catch(x => toast(x.message, 1)); return; }
  const k = el.dataset.k; if (!k) return;
  reglerReseau(k, el.type === "checkbox" ? el.checked : el.dataset.num ? Number(el.value) : el.value.trim());
});
$("pxt").addEventListener("click", async e => {
  const t = e.target.closest("[data-pt],[data-px]"); if (!t) return;
  try {
    if (t.dataset.px) { await api("/api/admin/proxys/" + t.dataset.px, {method: "DELETE"}); }
    else { const r = await charge(t, () => post(`/api/admin/proxys/${t.dataset.pt}/tester`), "Test…"); toast(r.ok ? `Proxy joignable : ${r.ms} ms, sortie ${r.pays || "?"}` : r.erreur, !r.ok); }
  } catch (x) { toast(x.message, 1); }
  net();
});
$("pxf").addEventListener("submit", async e => {
  e.preventDefault();
  const [u, ...p] = $("pa").value.split(":"), b = e.submitter || $("pxf").querySelector("button");
  try {
    const r = await charge(b, () => post("/api/admin/proxys", {nom: $("pn").value.trim(), type: $("pt").value, adresse: $("ph").value.trim(), utilisateur: u || "", mot_de_passe: p.join(":"), pays: $("pc").value}), "Test…");
    toast(r.test.ok ? `Proxy ajouté et joignable (${r.test.ms} ms)` : `Proxy ajouté mais injoignable : ${r.test.erreur}`, !r.test.ok);
    ["pn", "ph", "pa"].forEach(i => $(i).value = "");
  } catch (x) { toast(x.message, 1); }
  net();
});
$("exit").onclick = e => charge(e.currentTarget, async () => {
  try { IPS = await post("/api/admin/reseau/ip"); toast(IPS.map(r => `${RT[r.echelon]} : ${r.ok ? drapeau(r.pays) + " " + r.ip + (r.pays ? " (" + r.pays + ")" : "") : r.erreur}`).join(" · ")); netR(); etat(); }
  catch (x) { toast(x.message, 1); }
}, "Vérification…");
$("vpnsw").onclick = e => charge(e.currentTarget, async () => {
  $("vpnst").textContent = "Connexion…"; $("vpnst").className = "tag t-mu";
  try { await post("/api/admin/vpn/changer"); toast("Changement de serveur demandé"); await wait(4000); } catch (x) { toast(x.message, 1); }
  await services(true);
}, "Changement…");
$("fltest").onclick = e => charge(e.currentTarget, () => { $("flst").textContent = "Test…"; return services(true); }, "Test…");
$("copnav").onclick = e => charge(e.currentTarget, async () => {
  try { const r = await post("/api/admin/reseau/navigateur"); toast(`Identité copiée : ${r.famille}, ${r.plateforme}`); await net(); }
  catch (x) { toast(x.message, 1); }
}, "Copie…");

/* ------------------------------------------------------------------ alertes */
let AL = null;
const PRIO = [["min", "Minimale"], ["low", "Basse"], ["default", "Normale"], ["high", "Haute"], ["max", "Urgente"]];
async function alertesR() { AL = await api("/api/admin/alertes"); NOW = AL.maintenant * 1000; await familles(); ["bots", "push", "other"].forEach(chR); feedsR(); ruleR(); }
function champ(c, d) {
  const v = c.champs[d.cle];
  if (d.secret) return `<label class="fl">${E(d.libelle)}<input type="password" autocomplete="off" data-cf="${c.id}:${E(d.cle)}" placeholder="${v && v.defini ? "•••••• (enregistré)" : E(d.exemple)}"></label>`;
  if (c.type === "ntfy" && d.cle === "priorite") { const cur = ({haute: "high", basse: "low", normale: "default", urgente: "max", minimale: "min"})[String(v || "haute").toLowerCase()] || v || "high"; return `<label class="fl">${E(d.libelle)}<select data-cf="${c.id}:priorite">${PRIO.map(([k, l]) => `<option value="${k}" ${k === cur ? "selected" : ""}>${l}</option>`).join("")}</select></label>`; }
  if (c.type === "webhook" && d.cle === "format") return `<label class="fl">${E(d.libelle)}<select data-cf="${c.id}:format">${["JSON", "Formulaire", "XML"].map(f => `<option ${String(v || "JSON").toLowerCase() === f.toLowerCase() ? "selected" : ""}>${f}</option>`).join("")}</select></label>`;
  return `<label class="fl">${E(d.libelle)}<input data-cf="${c.id}:${E(d.cle)}" value="${E(v || "")}" placeholder="${E(d.exemple)}"></label>`;
}
function chR(g) {
  $(g).innerHTML = AL.canaux.filter(c => c.groupe === g).map(c => {
    const st = c.erreur ? `<span class="err" title="${E(c.erreur)}">Erreur : ${E(c.erreur.slice(0, 80))}</span>` : c.dernier_test && NOW - c.dernier_test * 1000 < 120e3 ? "Test envoyé " + agoS(c.dernier_test) : c.actif ? (c.dernier_envoi ? "Dernier envoi " + agoS(c.dernier_envoi) : "Actif, rien envoyé encore") : "Inactif";
    return `<div class="ch"><header><span class="lg" style="background:${E(c.couleur)}">${E(c.sigle)}</span><b>${E(c.nom)}</b><label class="sw"><input type="checkbox" ${c.actif ? "checked" : ""} data-ct="${c.id}" aria-label="Activer ${E(c.nom)}"></label></header>${c.champs_def.map(d => champ(c, d)).join("")}<footer><button type="button" class="btn s" data-cs="${c.id}">Envoyer un test</button><span class="r">${st}</span></footer></div>`;
  }).join("");
}
async function sauverChamp(el) {
  const [id, k] = el.dataset.cf.split(":");
  try { await patch("/api/admin/canaux/" + id, {champs: {[k]: el.value}}); if (el.type === "password" && el.value) { el.value = ""; el.placeholder = "•••••• (enregistré)"; } toast("Enregistré"); } catch (e) { toast(e.message, 1); }
}
function feedsR() {
  $("feeds").innerHTML = AL.flux.map(f => {
    const quoi = (f.modeles.length ? f.modeles.map(ML).join(", ") : "tous modèles") + " · " + (f.pays.length ? f.pays.map(c => PAYS[c] || c).join(", ") : "tous pays");
    return `<div class="feed"><div><b>${E(f.nom)}</b> <span class="mu" style="font-size:13px">· ${E(quoi)} · ${f.en_stock} entrées en stock</span><br><a href="${E(U(f.url))}" target="_blank" rel="noopener"><code>${E(f.url)}</code></a></div><div class="fa"><button type="button" class="btn s" data-cp="${E(f.url)}">Copier</button>${f.cle !== "tout" ? `<button type="button" class="btn s" data-fd="${f.id}">Supprimer</button>` : ""}</div></div>`;
  }).join("");
  $("fm").innerHTML = '<option value="">Tous</option>' + modOpts("");
  $("fp").innerHTML = '<option value="">Tous</option>' + AL.pays.map(c => `<option value="${E(c)}">${E(PAYS[c] || c)}</option>`).join("");
}
const PAYS_EU = ["FR", "BE", "DE", "NL", "IT", "ES", "AT", "PT", "UK", "CH"];
function pick(id, items, chosen, empty) {
  const box = $(id), names = items.filter(([k]) => chosen.includes(k)).map(([, l]) => l);
  box.querySelector("summary").textContent = names.length ? names.slice(0, 3).join(", ") + (names.length > 3 ? ` et ${names.length - 3} autre(s)` : "") : empty;
  box.querySelector("div").innerHTML = items.map(([k, l, grp]) => (grp ? `<div class="grpn">${E(grp)}</div>` : "") + `<label class="sw" style="display:flex;margin:4px 0"><input type="checkbox" value="${E(k)}" ${chosen.includes(k) ? "checked" : ""}> ${E(l)}</label>`).join("");
}
function ruleR() {
  const r = AL.regles[0]; if (!r) return;
  const mods = []; (FAMS || []).forEach(f => f.modeles.forEach((m, i) => mods.push([m.code, m.nom, i ? "" : f.nom])));
  pick("rm", mods, r.modeles, "Tous");
  pick("rp", [...new Set([...PAYS_EU, ...AL.pays])].map(c => [c, PAYS[c] || c]), r.pays, "Tous");
  pick("rse", mods, r.silence_sauf, "Sans exception");
  $("rx").value = r.prix_max == null ? "" : String(r.prix_max).replace(".", ",");
  $("rx").placeholder = "aucun (" + (SYM[AL.devise] || AL.devise) + ")";
  $("rev").innerHTML = Object.entries(AL.evenements).map(([k, l]) => `<label><input type="checkbox" data-ev="${k}" ${r.evenements.includes(k) ? "checked" : ""}> ${E(l)}</label>`).join("");
  const hrs = '<option value="">Aucun</option>' + Array.from({length: 24}, (_, h) => `<option value="${h}">${h} h</option>`).join("");
  $("rsd").innerHTML = hrs.replace("Aucun", "Silence : aucun"); $("rsf").innerHTML = hrs.replace("Aucun", "jusqu'à…");
  $("rsd").value = r.silence_debut ?? ""; $("rsf").value = r.silence_fin ?? "";
  $("rse").hidden = r.silence_debut == null;
  $("rg").value = String(r.regroupement);
  const a = AL.apercu;
  $("apercu").innerHTML = `<b>Aperçu du message</b>${E(a.titre)}<br>${E(a.corps)}<br><span class="mu">${E(a.lien)}</span>`;
}
async function regle(body) { try { await patch("/api/admin/regles/" + AL.regles[0].id, body); Object.assign(AL.regles[0], body); ruleR(); toast("Règle enregistrée"); } catch (e) { toast(e.message, 1); ruleR(); } }
$("s-alertes").addEventListener("change", async e => {
  const t = e.target;
  if (t.dataset.cf) return sauverChamp(t);
  if (t.dataset.ct) {
    try { await patch("/api/admin/canaux/" + t.dataset.ct, {actif: t.checked}); toast(t.checked ? "Canal activé" : "Canal désactivé"); } catch (x) { toast(x.message, 1); }
    return alertesR();
  }
  const box = t.closest("details.pick");
  if (box) { const vals = [...box.querySelectorAll("input:checked")].map(i => i.value); return regle({[{rm: "modeles", rp: "pays", rse: "silence_sauf"}[box.id]]: vals}); }
  if (t.dataset.ev) return regle({evenements: [...$("rev").querySelectorAll("input:checked")].map(i => i.dataset.ev)});
  if (t.id === "rx") return regle({prix_max: t.value.trim() === "" ? null : t.value.trim()});
  if (t.id === "rsd" || t.id === "rsf") {
    const d = $("rsd").value, f = $("rsf").value;
    if (d === "" || f === "") { if (d === "" ) return regle({silence_debut: null, silence_fin: null}); return; }
    return regle({silence_debut: +d, silence_fin: +f});
  }
  if (t.id === "rg") return regle({regroupement: +t.value});
});
$("s-alertes").addEventListener("click", async e => {
  const t = e.target.closest("[data-cs],[data-cp],[data-fd],#testallc"); if (!t) return;
  if (t.dataset.cs) {
    await charge(t, async () => {
      try { const r = await post(`/api/admin/canaux/${t.dataset.cs}/test`); toast(r.ok ? "Message de test envoyé" : "Échec : " + r.erreur, !r.ok); } catch (x) { toast(x.message, 1); }
    }, "Envoi…");
    return alertesR();
  }
  if (t.id === "testallc") {
    await charge(t, async () => {
      try { const r = await post("/api/admin/canaux/test"), n = Object.keys(r).length, ko = Object.values(r).filter(x => !x.ok).length; toast(n ? `Test envoyé sur ${n} canal(aux)${ko ? `, ${ko} en échec` : ""}` : "Aucun canal actif", !!ko || !n); } catch (x) { toast(x.message, 1); }
    }, "Envoi…");
    return alertesR();
  }
  if (t.dataset.fd) { try { await api("/api/admin/flux/" + t.dataset.fd, {method: "DELETE"}); await alertesR(); } catch (x) { toast(x.message, 1); } }
  if (t.dataset.cp) { try { await navigator.clipboard.writeText(t.dataset.cp); t.textContent = "Copié"; } catch (x) { t.textContent = "Sélectionne l'adresse"; } setTimeout(() => t.textContent = "Copier", 1400); }
});
$("ff").addEventListener("submit", async e => {
  e.preventDefault();
  try { await post("/api/admin/flux", {nom: $("fn").value.trim(), modeles: $("fm").value ? [$("fm").value] : [], pays: $("fp").value ? [$("fp").value] : []}); $("fn").value = ""; toast("Flux créé"); await alertesR(); }
  catch (x) { toast(x.message, 1); }
});

/* ------------------------------------------------------------------ journal */
const JT = {stock: ["t-ok", "Stock"], acces: ["t-fx", "Accès"], erreur: ["t-ko", "Erreur"], alerte: ["t-wa", "Alerte"]};
async function journal() {
  const d = await api("/api/admin/journal" + ($("jf").value ? "?type=" + encodeURIComponent($("jf").value) : "")); NOW = d.maintenant * 1000;
  $("jt").innerHTML = d.journal.map(j => {
    const [cls, lab] = JT[j.type] || ["t-mu", j.type], cl = j.revendeur_id ? "cl" : "";
    return `<tr class="${cl}" ${j.revendeur_id ? `data-jv="${E(j.revendeur_id)}" tabindex="0"` : ""}><td data-l="Heure" data-tri="${j.ts}" style="white-space:nowrap" title="${E(new Date(j.ts * 1000).toLocaleString("fr-FR"))}">${agoS(j.ts)}</td><td data-l="Revendeur"><b>${E(j.revendeur || "—")}</b>${j.revendeur_id ? '<span class="go" aria-hidden="true">→</span>' : ""}</td><td data-l="Type"><span class="tag ${cls}">${E(lab)}</span></td><td data-l="Détail">${E(j.detail)}</td></tr>`;
  }).join("") || '<tr><td colspan="4" class="empty">Rien dans le journal pour l\'instant.</td></tr>';
  appliquer("jtab");
  $("jc").value = String(d.conservation || 0); $("jc").title = `${d.total} lignes au journal · les plus anciennes que la durée choisie sont supprimées (journal et passages)`;
}
$("jf").onchange = () => journal().catch(e => toast(e.message, 1));
$("jc").onchange = async () => {
  const n = +$("jc").value;
  try {
    const r = await patch("/api/admin/reglages", {"journal.conservation": n});
    toast(n ? `Journal gardé ${n} jours · ${r.purge.journal} ligne${r.purge.journal > 1 ? "s" : ""} supprimée${r.purge.journal > 1 ? "s" : ""}` : "Journal gardé sans limite");
  } catch (x) { toast(x.message, 1); }
  journal().catch(e => toast(e.message, 1));
};

/* ------------------------------------------------------------------ réglages */
let RG = null;
async function reglages() {
  RG = await api("/api/admin/reglages");
  const s = RG.reglages;
  $("murpays").innerHTML = '<option value="">Tous les pays</option>' + (RG.pays_revendeurs || []).map(p => `<option value="${E(p.code)}">${drapeau(p.code)} ${E(p.nom)}</option>`).join("");
  document.querySelectorAll("#s-reglages [data-g]").forEach(el => { const v = s[el.dataset.g]; if (el.type === "checkbox") el.checked = !!v; else { if (el.tagName === "SELECT" && ![...el.options].some(o => o.value === String(v))) el.insertAdjacentHTML("beforeend", `<option value="${E(v)}">${E(v)}</option>`); el.value = String(v); } });
  const tx = RG.taux.taux;
  $("rates").value = Object.keys(tx).filter(c => c !== "EUR" && ["GBP", "USD", "CHF"].includes(c)).map(c => `${c} ${tx[c].toFixed(3).replace(".", ",")}`).join(" · ");
  $("tauxinfo").textContent = RG.taux.source === "bce" ? (RG.taux.date ? `Taux BCE du ${RG.taux.date.split("-").reverse().join("/")}` : "BCE pas encore lue : taux manuels en secours") : "Taux manuels";
  $("manuels").innerHTML = s["taux.source"] === "manuel" ? ["GBP", "USD", "CHF"].map(c => `<label class="fl">${c} pour 1 €<input class="in-f" data-taux="${c}" inputmode="decimal" value="${E(String(s["taux.manuels"][c] ?? "").replace(".", ","))}"></label>`).join("") : "";
  $("scanenv").textContent = RG.scanner_env === "0" ? "(PIPISTRELLE_SCANNER=0 : le scanner reste en pause quoi qu'il arrive)" : "";
  $("cu1").value = RG.utilisateur || "";
  try { $("toml").textContent = await api("/api/admin/export"); } catch (e) { $("toml").textContent = e.message; }
  servicesR();
}
/* services optionnels (Réglages) : installer, démarrer, arrêter, désinstaller ; la configuration du VPN est dans Réseau */
let SV = null, ALLER = "";
const SVX = {flare: false, vpn: false};
const valEnv = v => /^[A-Za-z0-9._:\/@+,=-]+$/.test(v) ? v : `'${v}'`;
const ICO = {
  flare: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/><path d="m9 13.5 2 2 4-4"/></svg>',
  vpn: '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22s8-3.5 8-10V5l-8-3-8 3v7c0 6.5 8 10 8 10z"/><rect x="9" y="11" width="6" height="5" rx="1"/><path d="M10 11V9.5a2 2 0 0 1 4 0V11"/></svg>',
};
const SERVEUR = '<rect x="12" y="18" width="46" height="40" rx="6"/><path d="M21 30h28M21 40h28M21 50h14"/>';
const LEG = (x, t) => `<text x="${x}" y="82" text-anchor="middle" font-size="11" fill="currentColor" stroke="none" font-family="Inter,sans-serif">${t}</text>`;
const ILLU = {
  vpn: `<svg class="illu" viewBox="0 0 320 90" role="img" aria-label="Pipistrelle sort par un tunnel chiffré : les revendeurs voient l'IP du VPN, pas la tienne"><g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${SERVEUR}
    <rect x="68" y="25" width="132" height="26" rx="13" stroke="var(--ac)"/><path d="M80 38h102" stroke="var(--ac)" stroke-dasharray="5 6"/><path d="m180 33 6 5-6 5" stroke="var(--ac)"/>
    <path d="M226 20l14 5v11c0 9-6 15-14 18-8-3-14-9-14-18V25z" stroke="var(--ok)"/><path d="m220 37 4 4 8-8" stroke="var(--ok)"/>
    <path d="M244 38h28"/><circle cx="292" cy="38" r="18"/><ellipse cx="292" cy="38" rx="7" ry="18"/><path d="M274 38h36"/>
    ${LEG(35, "Pipistrelle")}${LEG(134, "tunnel chiffré")}${LEG(222, "IP du VPN")}${LEG(294, "revendeurs")}</g></svg>`,
  flare: `<svg class="illu" viewBox="0 0 320 90" role="img" aria-label="Pipistrelle confie la page à un navigateur sans écran qui passe le défi Cloudflare"><g fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${SERVEUR}
    <path d="M66 38h24"/><path d="m86 33 5 5-5 5"/>
    <rect x="98" y="14" width="108" height="50" rx="6" stroke="var(--ac)"/><path d="M98 25h108" stroke="var(--ac)"/><circle cx="106" cy="19.5" r="1.2" stroke="var(--ac)"/><circle cx="112" cy="19.5" r="1.2" stroke="var(--ac)"/>
    <path d="M160 55h-16a9 9 0 1 1 8.6-11.6h2.4a5.8 5.8 0 1 1 0 11.6z" stroke="#f38020"/><path d="m145 47 3 3 6-6" stroke="var(--ok)"/>
    <path d="M214 38h24"/><path d="m234 33 5 5-5 5"/>
    <path d="M252 30h56l-5-10h-46z"/><path d="M256 30v28h48V30"/><path d="M272 58V44h16v14"/>
    ${LEG(35, "Pipistrelle")}${LEG(152, "Chromium sans écran")}${LEG(280, "défi passé")}</g></svg>`,
};
async function servicesR(frais) {
  try { SV = await api("/api/admin/services" + (frais ? "?frais=1" : "")); } catch (e) { $("srvmode").textContent = e.message; return; }
  srvR();
}
const vpnConfigure = () => !!(SV.env.cle_wireguard || SV.env.VPN_TYPE === "openvpn");
function srvEtat(k) {   // [classe, libellé, phase] ; phase : absent, marche, arrete
  const s = SV.services[k], c = SV.conteneurs[s.service];
  if (c && c.etat === "running") return s.joignable ? ["t-ok", "En marche", "marche"] : ["t-wa", "Démarre…", "marche"];
  if (c) return ["t-mu", "Arrêté", "arrete"];
  if (s.joignable) return ["t-ok", "Joignable", "marche"];
  return ["t-mu", SV.pilotage ? "Non installé" : "Injoignable", "absent"];
}
function srvR() {
  const pil = SV.pilotage;
  $("srvmode").innerHTML = pil ? `Pilotage depuis l'interface : <b>activé</b> (dossier <code>${E(SV.projet)}</code>) : les boutons lancent Docker sur le serveur.`
    : `<div class="aide"><b>Les boutons sont grisés : le pilotage n'est pas autorisé sur ce serveur.</b><br>
      Il s'autorise une seule fois, sur le serveur, parce qu'il donne à Pipistrelle l'accès au démon Docker (l'équivalent d'un accès root à l'hôte) :
      dans le dossier de Pipistrelle, sur le serveur : <code>./scripts/pilotage.sh activer</code>.<br>
      En attendant : coche « Préparer l'installation » pour obtenir les lignes et la commande à lancer.</div>`;
  const carte = (k, couleur) => {
    const [cls, lab, phase] = srvEtat(k), s = SV.services[k];
    const b = (act, l, p) => `<button type="button" class="btn s${p ? " p" : ""}" data-sact="${act}" data-svc="${k}" ${pil ? "" : 'disabled title="Autoriser d\'abord le pilotage (voir l\'encadré ci-dessus)"'}>${l}</button>`;
    const conf = '<a class="lien" href="#reseau" data-aller="vpnpanel">Configurer ›</a>';
    let actions;
    if (k === "vpn" && phase === "absent" && !vpnConfigure() && pil) actions = '<a class="btn s p" href="#reseau" data-aller="vpnpanel">Configurer le VPN</a>';
    else if (phase === "absent") actions = b("installer", "Installer", 1);
    else if (phase === "marche") actions = b("arreter", "Arrêter") + b("desinstaller", "Désinstaller");
    else actions = b("demarrer", "Démarrer", 1) + b("desinstaller", "Désinstaller");
    if (!pil) actions += `<label class="sw"><input type="checkbox" data-sx="${k}" ${SVX[k] ? "checked" : ""}> Préparer l'installation</label>`;
    if (k === "vpn" && !actions.includes('data-aller')) actions += conf;
    const pied = k === "vpn" && pil && vpnConfigure() ? `<p class="mini" style="margin:0">${E(SV.env.VPN_SERVICE_PROVIDER || "?")} · ${E(SV.env.VPN_TYPE || "wireguard")}${SV.env.SERVER_COUNTRIES ? " · " + E(SV.env.SERVER_COUNTRIES) : ""}</p>` : "";
    return `<div class="ch"><header><span class="lg" style="background:${couleur}">${ICO[k]}</span><b>${E(s.nom)}</b><span class="tag ${cls}" style="margin-left:auto">${lab}</span></header>${ILLU[k]}${pied}${phase !== "marche" && s.message && !pil ? `<p class="mini" style="margin:0">${E(s.message)}</p>` : ""}<footer>${actions}</footer></div>`;
  };
  $("srvc").innerHTML = carte("flare", "#f38020") + carte("vpn", "#6d4aff");
  $("srvguide").hidden = pil;
  if (!pil) guideR();
}
function guideR() {
  const p = [];
  if (SVX.vpn) p.push("vpn");
  if (SVX.flare) p.push("cloudflare");
  if (!p.length) { $("srvtxt").textContent = "Coche « Préparer l'installation » sur le ou les services voulus."; return; }
  const l = ["# 1. Dans le fichier .env de Pipistrelle, mettre (ou remplacer) cette ligne :", `COMPOSE_PROFILES=${p.join(",")}`];
  if (SVX.vpn) l.push("# Le VPN a aussi besoin de ses réglages (fournisseur, clé) : Réseau et accès → VPN prépare ces lignes-là.");
  l.push("", "# 2. Puis, dans le dossier de Pipistrelle (arrêt complet, jamais un simple restart) :", "docker compose down && docker compose up -d",
    "", "# 3. Revenir ici : l'état passe à « Joignable » (FlareSolverr met une vingtaine de secondes, le VPN une trentaine).");
  $("srvtxt").textContent = l.join("\n");
}
const copier = async (b, texte) => { try { await navigator.clipboard.writeText(texte); b.textContent = "Copié"; } catch (x) { b.textContent = "Sélectionne le texte"; } setTimeout(() => { b.textContent = "Copier"; }, 1400); };
const FAITS = {installer: "installé et démarré", demarrer: "démarré", arreter: "arrêté", desinstaller: "désinstallé"};
const ENCOURS = {installer: "Installation…", demarrer: "Démarrage…", arreter: "Arrêt…", desinstaller: "Désinstallation…"};
async function actionService(b, k, act, options = {}) {
  await charge(b, async () => {
    try {
      const t = await suivreTache((await post(`/api/admin/services/${k}/${act}`, options)).tache, 400);
      toast(t.statut === "fini" ? `${SV.services[k].nom} ${FAITS[act]}` : "Échec : " + t.resultat, t.statut !== "fini");
      if (t.statut === "fini" && (act === "installer" || act === "demarrer")) await wait(k === "vpn" ? 15000 : 8000);
    } catch (x) { toast(x.message, 1); }
  }, ENCOURS[act]);
}
$("srv").addEventListener("change", e => { const k = e.target.dataset.sx; if (k) { SVX[k] = e.target.checked; guideR(); } });
$("srv").addEventListener("click", async e => {
  const b = e.target.closest("[data-sact],#srvcp"); if (!b) return;
  if (b.id === "srvcp") return copier(b, $("srvtxt").textContent);
  const k = b.dataset.svc, act = b.dataset.sact;
  if (act === "desinstaller" && !b.dataset.ok) { b.dataset.ok = 1; b.textContent = "Confirmer la désinstallation"; b.style.color = "var(--ko)"; return; }
  await actionService(b, k, act);
  servicesR(true);
});
document.addEventListener("click", e => {
  const a = e.target.closest("[data-aller]"); if (a) ALLER = a.dataset.aller;
  const d = e.target.closest("[data-descendre]"); if (d && $(d.dataset.descendre)) $(d.dataset.descendre).scrollIntoView({block: "start", behavior: "smooth"});
});

/* configuration du VPN (Réseau et accès → VPN) : appliquée par le pilotage, ou lignes du .env à copier */
async function vpnCfg() {
  try { SV = await api("/api/admin/services"); } catch (e) { $("vpncfg").innerHTML = `<p class="mini">${E(e.message)}</p>`; return; }
  vpnR();
}
function vpnR() {
  const e = SV.env || {}, pil = SV.pilotage;
  const d = {fournisseur: e.VPN_SERVICE_PROVIDER || SV.vpn_fournisseur || "protonvpn", type: e.VPN_TYPE || "wireguard", pays: e.SERVER_COUNTRIES || SV.vpn_pays || "France"};
  const custom = d.fournisseur === "custom";
  $("vpncfg").innerHTML = `<div class="form" style="grid-template-columns:1fr 1fr">
      <label>Fournisseur<select data-sv="fournisseur">${SV.fournisseurs.map(f => `<option ${f === d.fournisseur ? "selected" : ""}>${E(f)}</option>`).join("")}</select></label>
      <label>Type de tunnel<select data-sv="type">${SV.types.map(t => `<option ${t === d.type ? "selected" : ""}>${E(t)}</option>`).join("")}</select></label>
      <label>Clé privée WireGuard<input type="password" data-sv="cle_privee" autocomplete="off" placeholder="${e.cle_wireguard ? "•••••• (enregistrée)" : "PrivateKey de la configuration"}"></label>
      <label>Fichier WireGuard (.conf), facultatif<span class="btn fichier" role="button">Importer un fichier .conf<input type="file" accept=".conf,text/plain" data-svf="1"></span></label>
      <label data-pays ${custom ? "hidden" : ""}>Pays de sortie (nom anglais)<input data-sv="pays" value="${E(d.pays)}"></label>
      <label data-custom ${custom ? "" : "hidden"}>Adresse de l'interface (Address)<input data-sv="adresses" placeholder="10.2.0.2/32"></label>
      <label data-custom ${custom ? "" : "hidden"}>Clé publique du serveur (PublicKey)<input data-sv="cle_publique"></label>
      <label data-custom ${custom ? "" : "hidden"}>Clé pré-partagée (PresharedKey, facultative)<input type="password" data-sv="cle_partagee" autocomplete="off"></label>
      <label data-custom ${custom ? "" : "hidden"}>Point d'accès (Endpoint, IP:port)<input data-sv="endpoint" placeholder="203.0.113.10:51820"></label></div>
    <p class="mini" style="margin:8px 0 0">ProtonVPN et les fournisseurs connus : la clé privée suffit (le fichier sert juste à la lire). « custom » : le fichier remplit tout.${custom && e.cle_wireguard ? " Laisser vide garde la clé enregistrée ; les champs du serveur sont à redonner." : ""}</p>
    ${pil ? `<div class="dact" style="justify-content:flex-start"><button class="btn p" type="button" id="vpnok">Enregistrer et appliquer</button><span class="mini">Gluetun redémarre avec ces réglages (une trentaine de secondes).</span></div>`
      : `<p class="m" style="margin:12px 0 8px">Pilotage non autorisé : voici les lignes à mettre dans le fichier <code>.env</code> de Pipistrelle. La clé reste dans ce navigateur, elle n'est pas envoyée au serveur.</p>
      <pre id="vpntxt" class="guide"></pre><div class="dact" style="justify-content:flex-start"><button class="btn" id="vpncp" type="button">Copier</button></div>`}`;
  if (!pil) vpnGuide();
}
const vpnOpts = () => { const o = {}; document.querySelectorAll("#vpncfg [data-sv]").forEach(el => { o[el.dataset.sv] = el.value.trim(); }); return o; };
const champVpn = (k, v) => { const el = document.querySelector(`#vpncfg [data-sv="${k}"]`); if (el && v != null) el.value = v; };
function lireConf(texte) {   // fichier WireGuard : {"interface.privatekey": …, "peer.endpoint": …}
  const o = {}; let sec = "";
  for (const ligne of texte.split(/\r?\n/)) {
    const t = ligne.trim(), m = t.match(/^\[(\w+)\]$/);
    if (m) { sec = m[1].toLowerCase(); continue; }
    const kv = t.match(/^(\w+)\s*=\s*(.+)$/);
    if (kv) o[sec + "." + kv[1].toLowerCase()] = kv[2].trim();
  }
  return o;
}
function vpnGuide() {
  const o = vpnOpts(), l = ["# 1. Dans le fichier .env de Pipistrelle, mettre (ou remplacer) ces lignes :"];
  const a = new Uint8Array(18); crypto.getRandomValues(a);
  const cle = btoa(String.fromCharCode(...a)).replace(/[^A-Za-z0-9]/g, "").slice(0, 24);
  l.push(`VPN_SERVICE_PROVIDER=${valEnv(o.fournisseur)}`, `VPN_TYPE=${o.type}`, `WIREGUARD_PRIVATE_KEY=${o.cle_privee ? valEnv(o.cle_privee) : "<clé privée WireGuard>"}`);
  if (o.fournisseur === "custom") {
    const [hote, port] = (o.endpoint || ":").split(/:(?=\d+$)/);
    l.push("SERVER_COUNTRIES=", `WIREGUARD_ADDRESSES=${valEnv(o.adresses || "<Address>")}`, `WIREGUARD_PUBLIC_KEY=${valEnv(o.cle_publique || "<PublicKey>")}`,
      `WIREGUARD_PRESHARED_KEY=${o.cle_partagee ? valEnv(o.cle_partagee) : ""}`, `VPN_ENDPOINT_IP=${hote || "<IP du serveur>"}`, `VPN_ENDPOINT_PORT=${port || "<port>"}`);
  } else l.push(`SERVER_COUNTRIES=${valEnv(o.pays || "France")}`);
  l.push("# clé du serveur de contrôle de Gluetun, seulement si la ligne n'existe pas déjà :", `PIPISTRELLE_GLUETUN_API_KEY=${cle}`,
    "# et « vpn » dans COMPOSE_PROFILES (Réglages → Services optionnels), par exemple :", "COMPOSE_PROFILES=vpn",
    "", "# 2. Puis, dans le dossier de Pipistrelle (arrêt complet, jamais un simple restart) :", "docker compose down && docker compose up -d");
  $("vpntxt").textContent = l.join("\n");
}
$("vpncfg").addEventListener("change", e => {
  const t = e.target;
  if (t.dataset.sv === "fournisseur") {
    const custom = t.value === "custom";
    document.querySelectorAll("#vpncfg [data-custom]").forEach(x => { x.hidden = !custom; });
    document.querySelector("#vpncfg [data-pays]").hidden = custom;
  }
  if (t.dataset.svf && t.files && t.files[0]) {
    const f = t.files[0];
    f.text().then(txt => {
      const c = lireConf(txt);
      if (!c["interface.privatekey"]) { toast("Pas de PrivateKey dans ce fichier : est-ce bien une configuration WireGuard ?", 1); return; }
      champVpn("cle_privee", c["interface.privatekey"]);
      const custom = vpnOpts().fournisseur === "custom";
      if (custom) { champVpn("adresses", c["interface.address"]); champVpn("cle_publique", c["peer.publickey"]); champVpn("cle_partagee", c["peer.presharedkey"] || ""); champVpn("endpoint", c["peer.endpoint"]); }
      toast(custom ? `Configuration lue dans ${f.name} : clé, adresse, serveur` : `Clé privée lue dans ${f.name}`);
      if (!SV.pilotage) vpnGuide();
    }).catch(() => toast("Fichier illisible", 1));
    t.value = "";
    return;
  }
  if (!SV.pilotage) vpnGuide();
});
$("vpncfg").addEventListener("input", e => { if (e.target.dataset.sv && !SV.pilotage) vpnGuide(); });
$("vpncfg").addEventListener("click", async e => {
  const b = e.target.closest("#vpnok,#vpncp"); if (!b) return;
  if (b.id === "vpncp") return copier(b, $("vpntxt").textContent);
  await actionService(b, "vpn", "installer", vpnOpts());
  await vpnCfg(); services(true);
});
$("s-reglages").addEventListener("change", async e => {
  const el = e.target;
  if (el.dataset.taux) {
    const m = {...RG.reglages["taux.manuels"], [el.dataset.taux]: parseFloat(el.value.replace(",", "."))};
    try { await patch("/api/admin/reglages", {"taux.manuels": m}); toast("Taux enregistré"); } catch (x) { toast(x.message, 1); }
    return reglages();
  }
  const k = el.dataset.g; if (!k) return;
  const v = el.type === "checkbox" ? el.checked : el.dataset.num ? Number(el.value) : el.value;
  try {
    const r = await patch("/api/admin/reglages", {[k]: v});
    toast(k === "affichage.devise" ? `Devise d'affichage : ${v}` : k === "scan.intervalle" && r.reprogrammes != null
      ? `Intervalle : ${minutes(v / 60)} · prochain passage recalculé pour ${r.reprogrammes} revendeur${r.reprogrammes > 1 ? "s" : ""}` : "Enregistré");
    if (k === "scan.intervalle") etat().catch(() => {});          // la pastille du prochain passage suit
  } catch (x) { toast(x.message, 1); }
  if (k === "affichage.pleine_largeur") pleine(v);
  if (k === "affichage.theme") theme(v);
  reglages(); if (k.startsWith("affichage") || k === "taux.source") D = null;
});
$("tauxmaj").onclick = e => charge(e.currentTarget, async () => { try { const r = await post("/api/admin/taux/actualiser"); toast(r.ok ? "Taux de la BCE relus" : "BCE injoignable : taux précédents gardés", !r.ok); } catch (x) { toast(x.message, 1); } await reglages(); }, "Lecture…");
$("cpt").addEventListener("submit", async e => {
  e.preventDefault();
  try { const r = await post("/api/admin/compte", {utilisateur: $("cu1").value.trim(), mot_de_passe: $("cp1").value, actuel: $("cp0").value}); $("cp0").value = $("cp1").value = ""; toast(`Compte enregistré (${r.utilisateur})`); }
  catch (x) { toast(x.message, 1); }
});
$("logout").onclick = async () => { try { const r = await post("/api/deconnexion"); CSRF = r.csrf; } catch (x) { /* rien */ } SESSION.connecte = false; location.hash = "stock"; };
$("cp").onclick = async e => { try { await navigator.clipboard.writeText($("toml").textContent); e.target.textContent = "Copié"; } catch (x) { e.target.textContent = "Sélectionne le texte"; } setTimeout(() => e.target.textContent = "Copier", 1400); };
$("imp").onclick = () => { $("impz").hidden = !$("impz").hidden; if (!$("impz").hidden) $("impt").focus(); };
$("impok").onclick = e => charge(e.currentTarget, async () => {
  try { const r = await post("/api/admin/import", {texte: $("impt").value}); toast("Importé : " + Object.entries(r).filter(([, v]) => v).map(([k, v]) => `${v} ${k}`).join(", ")); $("impt").value = ""; $("impz").hidden = true; FAMS = null; await reglages(); }
  catch (x) { toast(x.message, 1); }
}, "Import…");

/* ------------------------------------------------------------------ cartes suivies */
let CA = null, FA = "";
/* blocs de familles : toutes, seulement celles qui ont un revendeur, ou seulement celles qui n'en ont pas */
let VUE_FC = store.get("pipistrelle-vue-fc", "toutes");
if (!["toutes", "avec", "sans"].includes(VUE_FC)) VUE_FC = "toutes";
$("fcvue").querySelector(`[value="${VUE_FC}"]`).checked = true;
$("fcvue").addEventListener("change", e => { VUE_FC = e.target.value; store.set("pipistrelle-vue-fc", VUE_FC); if (CA) cartesR(); });
async function cartes() { CA = await api("/api/admin/cartes"); FAMS = CA.familles; cartesR(); exclR(); }
/* coin boutique : nombre de revendeurs qui ont des fiches de la famille ; la liste avec les pays au survol */
const BOUTIQUE = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 9l1.6-5h14.8L21 9"/><path d="M4 9v11h16V9"/><path d="M9.5 20v-5.5h5V20"/><path d="M3 9c0 1.7 1.3 3 3 3s3-1.3 3-3c0 1.7 1.3 3 3 3s3-1.3 3-3c0 1.7 1.3 3 3 3s3-1.3 3-3"/></svg>';
function coinBoutique(f) {
  const b = f.boutiques || f.revendeurs.map(nom => ({nom, pays: ""})); if (!b.length) return "";
  const liste = b.map(x => x.pays ? x.nom + " (" + (PAYS[x.pays] || x.pays) + ")" : x.nom).join(", ");   // échappée à l'affichage
  return `<span class="coin-b" title="${E(liste)}">${BOUTIQUE}${b.length}<span class="vh"> revendeur${b.length > 1 ? "s" : ""} : ${E(liste)}</span></span>`;
}
function cartesR() {
  const F = CA.familles;
  $("cn2").textContent = F.filter(f => f.active).length;
  $("cstat").textContent = `${F.filter(f => f.active).length} familles affichées · ${F.filter(f => f.active).reduce((a, f) => a + f.modeles.filter(m => m.actif).length, 0)} modèles actifs`;
  if (!F.some(f => f.cle === FA)) FA = (F[0] || {}).cle || "";
  const nfc = {toutes: F.length, avec: F.filter(f => f.revendeurs.length).length};
  nfc.sans = nfc.toutes - nfc.avec;
  for (const k in nfc) $("fcn-" + k).textContent = nfc[k];
  const vues = F.filter(f => VUE_FC === "toutes" || (f.revendeurs.length > 0) === (VUE_FC === "avec"));
  $("fcvide").hidden = vues.length > 0;
  $("fgrid").innerHTML = vues.map(f => `<div class="fc ${FA === f.cle ? "on" : ""} ${f.active ? "" : "off"} ${f.revendeurs.length ? "coin" : "sans"}" data-fa="${E(f.cle)}" tabindex="0"><header><input type="color" class="sw2" value="${E(f.couleur)}" data-fcol="${E(f.cle)}" aria-label="Couleur ${E(f.nom)}"><b>${E(f.nom)}</b><label class="sw"><input type="checkbox" data-fon="${E(f.cle)}" ${f.active ? "checked" : ""} aria-label="Afficher ${E(f.nom)}"></label>${coinBoutique(f)}</header>
    <p>${f.modeles.length} modèles · ${f.fiches} fiches · ${f.en_stock} en stock</p><p class="rv">${f.revendeurs.slice(0, 4).map(E).join(", ") || "aucun revendeur pour l'instant"}</p><footer><button type="button" class="btn s" data-fv="${E(f.cle)}" title="Noms, mots-clés et modèles de cette famille">Configurer ▾</button></footer></div>`).join("");
  const f = F.find(x => x.cle === FA); if (!f) return;
  $("mtitle").innerHTML = `<i class="fd" style="background:${E(f.couleur)}"></i> Modèles ${E(f.nom)}`; $("fon").checked = !!f.active;
  $("mt").tBodies[0].innerHTML = f.modeles.map(m => `<tr><td data-l="Actif" data-tri="${m.actif ? 0 : 1}"><label class="sw"><input type="checkbox" data-mon="${E(m.code)}" ${m.actif ? "checked" : ""} aria-label="Activer ${E(m.nom)}"></label></td>
    <td data-l="Nom affiché" data-tri="${E(m.nom)}"><input class="in-f" data-mn="${E(m.code)}" value="${E(m.nom)}"></td><td data-l="Code"><code>${E(m.code)}</code></td><td data-l="Mots-clés" data-tri="${E(m.mots_cles.join(", "))}"><input class="in-f" data-mk="${E(m.code)}" value="${E(m.mots_cles.join(", "))}"></td>
    <td data-l="Fiches" class="num">${m.fiches}</td><td data-l="En stock" class="num">${m.en_stock}</td><td class="act"><div class="acts"><button type="button" class="btn s" data-md="${E(m.code)}" ${m.fiches ? 'disabled title="Des fiches utilisent ce modèle"' : ""}>Retirer</button></div></td></tr>`).join("") || `<tr><td colspan="7" class="mu" style="padding:18px;text-align:center">Aucun modèle : ajoute le premier ci-dessous.</td></tr>`;
  appliquer("mt");
  $("dsmp").innerHTML = '<span class="mu" style="background:none;padding:0">Exemples :</span>' + ["Raspberry Pi 500+", "Orange Pi 5 Plus 16 Go", "Kit Arduino Uno R4 Starter", "Seeed XIAO ESP32-C6", "Radxa ROCK 5B+"].map(t => `<button type="button" class="btn s" data-ds="${E(t)}">${E(t)}</button>`).join("");
  detect();
}
let dtT = 0;
function detect() {
  clearTimeout(dtT);
  dtT = setTimeout(async () => {
    const t = $("dt").value.trim();
    if (!t) { $("dres").innerHTML = '<span class="mu">Saisis un titre.</span>'; return; }
    try {
      const r = await post("/api/admin/detection", {titre: t});
      $("dres").innerHTML = r.accueil ? `<span class="tag t-mu">Écarté</span> accessoire : le nom de la carte ne vient qu'après « ${E(r.exclu)} »`
        : r.exclu ? `<span class="tag t-mu">Écarté</span> contient le mot d'exclusion « ${E(r.exclu)} »` : r.code ? `<span class="tag t-ok">Reconnu</span> <i class="fd" style="background:${E(r.couleur)}"></i><b>${E(r.famille)} · ${E(r.nom)}</b> <span class="mu">par le mot-clé « ${E(r.mot)} »</span>` : `<span class="tag t-wa">Non reconnu</span> le produit sera proposé « à classer » dans l'assistant. <button type="button" class="btn s" data-mk2="1">Créer un modèle avec ce titre</button>`;
    } catch (x) { $("dres").textContent = x.message; }
  }, 200);
}
function basculerFamille(cle) {
  const f = (CA.familles || []).find(x => x.cle === cle); if (!f) return;
  return catalogue(() => patch("/api/admin/familles/" + encodeURIComponent(cle), {active: !f.active}), f.nom + (f.active ? " masquée" : " affichée"));
}
$("fgrid").addEventListener("keydown", e => {
  const fc = e.target.closest && e.target.closest(".fc");
  if (fc && e.target === fc && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); basculerFamille(fc.dataset.fa); }
});
async function catalogue(fn, msg) { try { await fn(); if (msg) toast(msg); } catch (x) { toast(x.message, 1); } FAMS = null; await cartes(); }
$("s-cartes").addEventListener("click", e => {
  const t = e.target, fc = t.closest("[data-fa]");
  if (t.closest("[data-fv]")) { FA = t.closest("[data-fv]").dataset.fv; cartesR(); $("mtitle").scrollIntoView({block: "start", behavior: "smooth"}); return; }
  if (fc && !t.closest("input,label,button")) return basculerFamille(fc.dataset.fa);   // clic sur le bloc : interrupteur
  if (t.dataset.md) catalogue(() => api("/api/admin/modeles/" + encodeURIComponent(t.dataset.md), {method: "DELETE"}), "Modèle retiré");
  if (t.dataset.ds) { $("dt").value = t.dataset.ds; detect(); }
  if (t.dataset.mk2) { const v = $("dt").value.trim(); $("man").value = v; $("mak").value = v.toLowerCase(); $("mac").value = v.toUpperCase().replace(/[^A-Z0-9]+/g, "").slice(0, 10); $("man").focus(); }
});
$("s-cartes").addEventListener("change", e => {
  const t = e.target;
  if (t.dataset.fon) return catalogue(() => patch("/api/admin/familles/" + encodeURIComponent(t.dataset.fon), {active: t.checked}));
  if (t.id === "fon") return catalogue(() => patch("/api/admin/familles/" + encodeURIComponent(FA), {active: t.checked}));
  if (t.dataset.fcol) return catalogue(() => patch("/api/admin/familles/" + encodeURIComponent(t.dataset.fcol), {couleur: t.value}));
  if (t.dataset.mon) return catalogue(() => patch("/api/admin/modeles/" + encodeURIComponent(t.dataset.mon), {actif: t.checked}));
  if (t.dataset.mn) return catalogue(() => patch("/api/admin/modeles/" + encodeURIComponent(t.dataset.mn), {nom: t.value}), "Nom enregistré");
  if (t.dataset.mk) return catalogue(() => patch("/api/admin/modeles/" + encodeURIComponent(t.dataset.mk), {mots_cles: t.value}), "Mots-clés enregistrés");
});
$("dt").addEventListener("input", detect);
$("faf").addEventListener("submit", e => { e.preventDefault(); const n = $("fan").value.trim(); if (!n) return $("fan").focus(); catalogue(async () => { const r = await post("/api/admin/familles", {nom: n, couleur: $("fac").value}); FA = r.cle; $("fan").value = ""; }, "Famille ajoutée"); });
$("maf").addEventListener("submit", e => { e.preventDefault(); const n = $("man").value.trim(); if (!n) return $("man").focus(); catalogue(async () => { await post("/api/admin/modeles", {nom: n, code: $("mac").value.trim(), famille: FA, mots_cles: $("mak").value}); ["man", "mac", "mak"].forEach(i => $(i).value = ""); }, "Modèle ajouté"); });

/* ------------------------------------------------------------------ mots d'exclusion (Cartes suivies) */
let EX = null, exT = 0;
const fiches = n => `${n} fiche${n > 1 ? "s" : ""}`;
const exemples = a => a.exemples.map(([d, v]) => `<li>${E(d)}${v ? ` <span class="mu">· ${E(v)}</span>` : ""}</li>`).join("") + (a.n > a.exemples.length ? `<li class="mu">et ${a.n - a.exemples.length} autre(s)</li>` : "");
async function exclR() {
  try { EX = await api("/api/admin/exclusions"); } catch (x) { $("exl").textContent = x.message; return; }
  $("exn").textContent = EX.mots.length;
  $("exl").innerHTML = EX.mots.map(w => `<span>${E(w)}<button type="button" data-xd="${E(w)}" aria-label="Retirer ${E(w)}">×</button></span>`).join("") || '<span class="mu" style="background:none;padding:0">Aucun mot pour l\'instant.</span>';
  const b = $("exc"); delete b.dataset.ok; b.style.color = "";
  b.textContent = EX.conseilles.length ? `Ajouter les mots conseillés (${EX.conseilles.length})` : "Mots conseillés : tous ajoutés";
  b.disabled = !EX.conseilles.length;
  $("exci").innerHTML = EX.conseilles.length ? `SD, outils, add-ons, boîtiers, alimentations, câbles, et les mêmes en italien, allemand, néerlandais, tchèque, polonais, espagnol, suédois, japonais` : "";
}
$("exi").addEventListener("input", () => {
  clearTimeout(exT);
  const w = $("exi").value.trim();
  if (!w) { $("exa").innerHTML = ""; return; }
  exT = setTimeout(async () => {
    try {
      const a = await post("/api/admin/exclusions/apercu", {mot: w});
      if ($("exi").value.trim() !== w) return;
      $("exa").innerHTML = a.n ? `<span class="tag t-wa">Masquerait ${fiches(a.n)}</span><ul class="exap">${exemples(a)}</ul>` : '<span class="tag t-mu">Aucune fiche suivie ne contient ce mot</span>';
    } catch (x) { $("exa").textContent = x.message; }
  }, 300);
});
$("exf").addEventListener("submit", async e => {
  e.preventDefault();
  const w = $("exi").value.trim(); if (!w) return $("exi").focus();
  try { const r = await post("/api/admin/exclusions", {mot: w}); toast(`Ajouté : ${r.mots.join(", ")} · ${fiches(r.masquees)} masquée${r.masquees > 1 ? "s" : ""}`); $("exi").value = ""; $("exa").innerHTML = ""; }
  catch (x) { toast(x.message, 1); }
  exclR();
});
$("exr").addEventListener("click", async e => {
  const t = e.target.closest("[data-xd],#exc"); if (!t) return;
  if (t.dataset.xd) {
    try { const r = await api("/api/admin/exclusions/" + encodeURIComponent(t.dataset.xd), {method: "DELETE"}); toast(`Retiré : ${t.dataset.xd} · ${fiches(r.rendues)} revenue${r.rendues > 1 ? "s" : ""}`); }
    catch (x) { toast(x.message, 1); }
    return exclR();
  }
  if (!t.dataset.ok) {   // premier clic : aperçu, puis confirmation
    let a = null;
    try { a = await charge(t, () => post("/api/admin/exclusions/apercu", {conseilles: true}), "Aperçu…"); } catch (x) { toast(x.message, 1); return; }
    t.dataset.ok = 1; t.style.color = "var(--ko)";      // après « charge », qui remet le libellé d'origine
    t.textContent = a.n ? `Confirmer : ${a.mots.length} mots, ${fiches(a.n)} masquée${a.n > 1 ? "s" : ""}` : `Confirmer : ${a.mots.length} mots, aucune fiche masquée`;
    $("exci").innerHTML = a.n ? `Fiches masquées tout de suite (elles reviennent si tu retires le mot) :<ul class="exap">${exemples(a)}</ul>` : "Aucune fiche suivie n'est touchée pour l'instant.";
    return;
  }
  await charge(t, async () => {
    try { const r = await post("/api/admin/exclusions", {conseilles: true}); toast(`${r.mots.length} mots ajoutés · ${fiches(r.masquees)} masquée${r.masquees > 1 ? "s" : ""}`); }
    catch (x) { toast(x.message, 1); }
  }, "Ajout…");
  exclR();
});

/* ------------------------------------------------------------------ lignes cliquables */
const skip = e => e.target.closest("a,button,input,select,label,textarea");
function rowAct(e) {
  const tr = e.target.closest("tr.cl"); if (!tr || skip(e)) return;
  if (tr.closest("#tbl")) { const a = tr.querySelector("a"); if (a && a.getAttribute("href") !== "#") window.open(a.href, "_blank", "noopener"); }
  else if (tr.dataset.row) { open = open === tr.dataset.row ? "" : tr.dataset.row; adminR(); const r = document.querySelector(`[data-row="${CSS.escape(open || tr.dataset.row)}"]`); if (r) r.focus({preventScroll: true}); }
  else if (tr.dataset.prow) { const i = +tr.dataset.prow, p = prodState(W.st.produits[i]); if (["x", "?"].includes(p.modele)) { tr.querySelector("select").focus(); return; } W.choix[i] = {...(W.choix[i] || {}), suivre: !p.suivre}; prodR(); }
  else if (tr.dataset.jv) { open = tr.dataset.jv; location.hash === "#admin" ? admin() : location.hash = "admin"; }
}
document.addEventListener("click", rowAct);
document.addEventListener("keydown", e => { if ((e.key === "Enter" || e.key === " ") && e.target.matches("tr.cl")) { e.preventDefault(); rowAct({target: e.target}); } });

/* ------------------------------------------------------------------ connexion et routage */
$("lf").addEventListener("submit", async e => {
  e.preventDefault(); $("le").textContent = "";
  try { const r = await post("/api/connexion", {utilisateur: $("lu").value.trim(), mot_de_passe: $("lp").value}); CSRF = r.csrf; SESSION.connecte = true; $("lp").value = ""; route(); etat(); }
  catch (x) { $("le").textContent = x.message; }
});
const SUBS = ["admin", "ajout", "cartes", "reseau", "alertes", "journal", "reglages"];
async function route() {
  const h = (location.hash || "#stock").slice(1), adm = SUBS.includes(h);
  $("v-stock").style.display = adm ? "none" : "block"; $("v-admin").style.display = adm ? "block" : "none";
  document.querySelectorAll("#nav a").forEach(a => a.classList.toggle("on", a.dataset.v === (adm ? "admin" : "stock")));
  if (!adm) { await charger(); scrollTo(0, 0); return; }
  if (!SESSION.connecte) {
    $("side").hidden = true; SUBS.forEach(k => $("s-" + k).hidden = true); $("s-login").hidden = false; $("adm").style.gridTemplateColumns = "1fr";
    const ok = SESSION.compte !== false;
    $("login-m").textContent = ok ? "Connecte-toi pour gérer les revendeurs, le réseau et les alertes." : "Aucun compte d'administration : définis PIPISTRELLE_ADMIN_USER et PIPISTRELLE_ADMIN_PASSWORD (fichier .env), puis redémarre Pipistrelle.";
    $("lf").hidden = !ok; if (ok) setTimeout(() => $("lu").focus(), 0);
    return;
  }
  $("side").hidden = false; $("s-login").hidden = true; $("adm").style.gridTemplateColumns = "";
  SUBS.forEach(k => $("s-" + k).hidden = k !== h);
  document.querySelectorAll("#side a").forEach(a => a.classList.toggle("on", a.dataset.s === h));
  try {
    if (h === "admin") await admin();
    else if (h === "ajout") { if (!W.id) { W.step = 1; W.max = 1; } steps(); }
    else if (h === "reseau") { await net(); await vpnCfg(); }
    else if (h === "alertes") await alertesR();
    else if (h === "journal") await journal();
    else if (h === "reglages") await reglages();
    else if (h === "cartes") await cartes();
  } catch (e) { toast(e.message, 1); }
  if (ALLER && $(ALLER)) { $(ALLER).scrollIntoView({block: "start"}); ALLER = ""; }
  else if (!(h === "admin" && open)) scrollTo(0, 0);
  else { const r = document.querySelector(`[data-row="${CSS.escape(open)}"]`); if (r) r.scrollIntoView({block: "center"}); }
}
window.addEventListener("hashchange", () => { if (location.hash !== "#admin") TEST = null; route(); });
triable("tbl", () => stock()); triable("vt", () => adminR()); triable("jtab", () => journal().catch(e => toast(e.message, 1)));
triable("pxt", () => netR()); triable("mt", () => cartesR()); triable("prods", () => prodR());
setInterval(() => { etat(); if ($("ar").checked && $("v-stock").style.display !== "none") charger(); }, 60e3);
(async () => {
  try { await session(); } catch (e) { toast("Serveur injoignable : " + e.message, 1); }
  etat();
  route();
  if (SESSION.connecte) api("/api/admin/cartes").then(d => { FAMS = d.familles; $("cn2").textContent = d.familles.filter(f => f.active).length; }).catch(() => {});
})();
})();
