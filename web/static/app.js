"use strict";

const T = {
  nl: {
    title: "Huurrecht-assistent", tagline: "Informatie uit de Nederlandse huurwet, met bron",
    tenant: "Huurder", landlord: "Verhuurder", either: "Beide", newChat: "Nieuw gesprek",
    welcomeTitle: "Stel een vraag over huren of verhuren",
    welcomeText: "De assistent zoekt in de officiële wetteksten en laat bij elke uitspraak zien uit welk artikel en lid die komt. Klik op een bronnummer om de letterlijke wettekst te lezen.",
    fact1: "Antwoorden komen alleen uit de geladen wetten, niet uit rechtspraak of beleid.",
    fact2: "Dit is informatie, geen juridisch advies.",
    fact3: "Je kunt in het Nederlands of Engels vragen; de wettekst blijft Nederlands.",
    officialText: "Officiële tekst, letterlijk", openOfficial: "Bekijk op wetten.overheid.nl ↗",
    placeholder: "Stel je vraag, bijv. ‘Hoe lang is de opzegtermijn van mijn verhuurder?’",
    privacy: d => `Deel geen namen, adressen of andere persoonsgegevens. Vragen worden zonder persoonsgegevens maximaal ${d} dagen bewaard om de kwaliteit te verbeteren.`,
    privacyOff: "Vragen worden niet opgeslagen.",
    lawsLoaded: "Wetteksten", checked: "gecontroleerd", from: "geldend vanaf",
    demo: "Demomodus: er wordt geen AI gebruikt. Je ziet alleen welke wetsbepalingen bij je vraag passen.",
    searching: "Wetteksten doorzoeken…", sources: "Bronnen",
    needFacts: "Om precies te kunnen antwoorden is nodig:",
    copy: "Kopieer antwoord", copied: "Gekopieerd",
    law: "Wet", version: "Versie", validFrom: "Geldend vanaf", check: "Controle",
    verbatim: "letterlijk gelijk aan officiële tekst", mismatch: "komt NIET overeen, niet gebruiken",
    paragraph: "lid", error: "Er ging iets mis. Probeer het opnieuw.",
    examples: {
      tenant: ["Hoe lang is de opzegtermijn als mijn verhuurder de huur opzegt?",
               "Mijn verhuurder repareert de lekkage niet. Wat zegt de wet?",
               "Ik ben het niet eens met de huurverhoging. Wat kan ik doen?",
               "Mag ik een kamer onderverhuren?"],
      landlord: ["Hoe ver van tevoren moet ik een huurverhoging voorstellen?",
                 "Op welke gronden kan ik de huur van een woning opzeggen?",
                 "Moet ik jaarlijks een overzicht van de servicekosten geven?",
                 "Eindigt de huur als ik de woning verkoop?"],
    },
  },
  en: {
    title: "Rental law assistant", tagline: "Information from Dutch tenancy law, with sources",
    tenant: "Tenant", landlord: "Landlord", either: "Both", newChat: "New chat",
    welcomeTitle: "Ask a question about renting or letting",
    welcomeText: "The assistant searches the official Dutch law texts and shows, for every statement, which article and paragraph it comes from. Click a source number to read the exact text of the law.",
    fact1: "Answers come only from the loaded laws, not from case law or policy.",
    fact2: "This is information, not legal advice.",
    fact3: "You can ask in English or Dutch; the law itself is quoted in Dutch.",
    officialText: "Official text, verbatim (Dutch)", openOfficial: "View on wetten.overheid.nl ↗",
    placeholder: "Ask your question, e.g. ‘How much notice must my landlord give?’",
    privacy: d => `Please don't share names, addresses or other personal data. Questions are stored with personal data removed for at most ${d} days to improve quality.`,
    privacyOff: "Questions are not stored.",
    lawsLoaded: "Law texts", checked: "checked", from: "in force from",
    demo: "Demo mode: no AI is used. You only see which provisions of the law match your question.",
    searching: "Searching the law…", sources: "Sources",
    needFacts: "To answer precisely, this is needed:",
    copy: "Copy answer", copied: "Copied",
    law: "Law", version: "Version", validFrom: "In force from", check: "Check",
    verbatim: "identical to the official text", mismatch: "does NOT match, do not rely on it",
    paragraph: "para.", error: "Something went wrong. Please try again.",
    examples: {
      tenant: ["How much notice must my landlord give to end my lease?",
               "My landlord won't fix a leak. What does the law say?",
               "I disagree with my rent increase. What can I do?",
               "Can I sublet a room in my apartment?"],
      landlord: ["How far in advance must I propose a rent increase?",
                 "On what grounds can I terminate a residential lease?",
                 "Do I have to give tenants a yearly service charge statement?",
                 "Does the lease end if I sell the property?"],
    },
  },
};

const state = {
  lang: localStorage.getItem("lang") || ((navigator.language || "nl").slice(0, 2) === "en" ? "en" : "nl"),
  role: localStorage.getItem("role") ?? "",
  history: [],
  status: null,
  busy: false,
  activeCite: null,
};
if (!["nl", "en"].includes(state.lang)) state.lang = "nl";

const $ = s => document.querySelector(s);
const t = k => T[state.lang][k];

function esc(s) {
  return s.replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/* minimal markdown: **bold**, paragraphs, line breaks; everything escaped first */
function inlineMd(s) {
  return esc(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
}

/* ---------- static text, role, language ---------- */
function applyLang() {
  document.documentElement.lang = state.lang;
  document.querySelectorAll("[data-i18n]").forEach(el => { el.textContent = t(el.dataset.i18n); });
  $("#input").placeholder = t("placeholder");
  document.querySelectorAll("#langSeg button").forEach(b => b.setAttribute("aria-checked", b.dataset.lang === state.lang));
  renderExamples();
  renderStatus();
  renderPrivacy();
}

function applyRole() {
  document.querySelectorAll("#roleSeg button").forEach(b => b.setAttribute("aria-checked", b.dataset.role === state.role));
  renderExamples();
}

function renderExamples() {
  const list = state.role === "landlord" ? t("examples").landlord
    : state.role === "tenant" ? t("examples").tenant
    : [...t("examples").tenant.slice(0, 2), ...t("examples").landlord.slice(0, 2)];
  const box = $("#examples");
  box.innerHTML = "";
  list.forEach(q => {
    const b = document.createElement("button");
    b.className = "example"; b.textContent = q;
    b.onclick = () => send(q);
    box.appendChild(b);
  });
}

function renderStatus() {
  const s = state.status, bar = $("#statusbar");
  if (!s) return;
  const laws = s.laws.map(l => `${esc(l.title)} <span class="ver">(${t("from")} ${esc(l.valid_from)})</span>`).join(" · ");
  let html = laws ? `${t("lawsLoaded")}: ${laws} · ${t("checked")} ${esc(s.last_checked)}` : "";
  s.warnings.forEach(w => { html += `<span class="warn">⚠ ${esc(w)}</span>`; });
  if (s.demo) html += `<span class="demo">${t("demo")}</span>`;
  bar.innerHTML = html;
}

function renderPrivacy() {
  const s = state.status;
  if (!s) return;
  $("#privacy").textContent = s.log_mode === "off" ? t("privacyOff") : t("privacy")(s.log_retention_days);
}

/* ---------- messages ---------- */
function addUser(text) {
  const el = document.createElement("div");
  el.className = "msg user";
  el.innerHTML = `<div class="bubble">${esc(text)}</div>`;
  $("#messages").appendChild(el);
}

function addThinking() {
  const el = document.createElement("div");
  el.className = "msg bot";
  el.innerHTML = `<div class="thinking"><span class="dots"><span></span><span></span><span></span></span>${t("searching")}</div>`;
  $("#messages").appendChild(el);
  return el;
}

function renderAnswer(el, a) {
  const msgId = "m" + Math.random().toString(36).slice(2, 8);
  /* answer text: join segments, put citation buttons after each cited segment, then split into paragraphs */
  let html = "";
  a.segments.forEach(seg => {
    html += inlineMd(seg.text);
    seg.refs.forEach(n => {
      html += `<button class="cite" data-msg="${msgId}" data-n="${n}" aria-label="${t("sources")} ${n}">${n}</button>`;
    });
  });
  const paras = html.split(/\n{2,}/).map(p => `<p>${p.replace(/\n/g, "<br>")}</p>`).join("");

  let missing = "";
  if (a.missing_facts.length) {
    missing = `<div class="missing"><strong>${t("needFacts")}</strong><ul>` +
      a.missing_facts.map(m => `<li>${esc(m.fact)} <span class="why">· ${esc(m.why_it_matters)}</span></li>`).join("") +
      `</ul></div>`;
  }
  const warnings = a.warnings.length
    ? `<div class="warnings">${a.warnings.map(w => `<div>⚠ ${esc(w)}</div>`).join("")}</div>` : "";
  const srcs = a.sources.length
    ? `<div class="srclist"><h4>${t("sources")}</h4><div class="srcchips">` +
      a.sources.map(s => `<button class="srcchip" data-msg="${msgId}" data-n="${s.n}"><b>${s.n}</b>${esc(s.label)}</button>`).join("") +
      `</div></div>` : "";

  el.innerHTML = `<div class="card">
      <div class="answer">${paras}</div>${missing}${warnings}${srcs}
      <div class="fine"><p>${esc(a.sources_note)}</p><p>${esc(a.disclaimer)}</p></div>
      <div class="actions"><button class="copy">${t("copy")}</button></div>
    </div>`;
  el.dataset.msg = msgId;
  el._sources = Object.fromEntries(a.sources.map(s => [s.n, s]));
  el.querySelectorAll(".cite, .srcchip").forEach(b => b.onclick = () => openSource(el, +b.dataset.n, b));
  el.querySelector(".copy").onclick = e => {
    const lines = a.sources.map(s => `[${s.n}] ${s.label}: ${s.url}`).join("\n");
    navigator.clipboard.writeText(`${a.plain_text}\n\n${lines}\n\n${a.disclaimer}`);
    e.target.textContent = t("copied");
    setTimeout(() => (e.target.textContent = t("copy")), 1500);
  };
}

function openSource(msgEl, n, btn) {
  const s = msgEl._sources[n];
  if (!s) return;
  document.querySelectorAll(".cite.active, .srcchip.active").forEach(b => b.classList.remove("active"));
  msgEl.querySelectorAll(`[data-n="${n}"]`).forEach(b => b.classList.add("active"));
  $("#srcTitle").textContent = s.label;
  $("#srcCrumb").textContent = [s.law_title, s.structure].filter(Boolean).join(" › ");
  $("#srcText").textContent = s.text;
  $("#srcMeta").innerHTML =
    `<dt>${t("law")}</dt><dd>${esc(s.law_title)}</dd>` +
    `<dt>${t("validFrom")}</dt><dd>${esc(s.valid_from)}</dd>` +
    `<dt>${t("version")}</dt><dd>${esc(s.version)}</dd>` +
    `<dt>${t("check")}</dt><dd class="${s.verbatim_ok ? "ok" : ""}">${s.verbatim_ok ? "✓ " + t("verbatim") : "✗ " + t("mismatch")}</dd>`;
  $("#srcLink").href = s.url;
  const panel = $("#sourcePanel");
  panel.classList.add("open");
  panel.setAttribute("aria-hidden", "false");
  $("#closePanel").focus({ preventScroll: true });
  state.activeCite = btn;
}

function closeSource() {
  const panel = $("#sourcePanel");
  panel.classList.remove("open");
  panel.setAttribute("aria-hidden", "true");
  document.querySelectorAll(".cite.active, .srcchip.active").forEach(b => b.classList.remove("active"));
  if (state.activeCite) state.activeCite.focus({ preventScroll: true });
}

/* ---------- send ---------- */
async function send(text) {
  text = (text || "").trim();
  if (!text || state.busy) return;
  state.busy = true;
  $("#send").disabled = true;
  $("#welcome").hidden = true;
  $("#input").value = ""; autosize();
  addUser(text);
  const el = addThinking();
  scrollDown();
  try {
    const r = await fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question: text, history: state.history.slice(-12),
        role: state.role || null, session_id: state.status?.session_id,
      }),
    });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
    const a = await r.json();
    renderAnswer(el, a);
    state.history.push({ role: "user", content: text }, { role: "assistant", content: a.plain_text });
  } catch (e) {
    el.innerHTML = `<div class="error">${t("error")}<br><small>${esc(String(e.message || e))}</small></div>`;
  } finally {
    state.busy = false;
    $("#send").disabled = false;
    $("#input").focus();
    scrollDown();
  }
}

function scrollDown() { const c = $("#chat"); c.scrollTop = c.scrollHeight; }

function autosize() {
  const ta = $("#input");
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight, 180) + "px";
}

/* ---------- wiring ---------- */
document.querySelectorAll("#langSeg button").forEach(b => b.onclick = () => {
  state.lang = b.dataset.lang; localStorage.setItem("lang", state.lang); applyLang();
});
document.querySelectorAll("#roleSeg button").forEach(b => b.onclick = () => {
  state.role = b.dataset.role; localStorage.setItem("role", state.role); applyRole();
});
$("#newChat").onclick = () => {
  state.history = []; $("#messages").innerHTML = ""; $("#welcome").hidden = false; closeSource();
  loadStatus();
};
$("#closePanel").onclick = closeSource;
document.addEventListener("keydown", e => { if (e.key === "Escape") closeSource(); });
$("#form").onsubmit = e => { e.preventDefault(); send($("#input").value); };
$("#input").addEventListener("input", autosize);
$("#input").addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send($("#input").value); }
});

async function loadStatus() {
  try {
    state.status = await (await fetch("/api/status")).json();
  } catch { state.status = null; }
  renderStatus(); renderPrivacy();
}

applyLang();
applyRole();
loadStatus();
