// Leads Assistant - the UI layer. It displays what the backend sends; it remembers nothing itself.
(() => {
  const $ = (id) => document.getElementById(id);
  const state = { user: null, conversations: [], current: null, streaming: false };

  const TOOL_LABELS = { query_leads: "בדיקת לידים", add_lead: "הוספת ליד" };
  // The same limit as the server (app/limits.py): checked here too, so a long message is never sent.
  const MAX_CHARS = 1000;
  const COUNTER_FROM = 800;
  const TOO_LONG = (n) => `ההודעה ארוכה מדי: ${n.toLocaleString("he-IL")} תווים, והמגבלה היא ${MAX_CHARS.toLocaleString("he-IL")}. אפשר לקצר ולשלוח שוב.`;
  const HINTS = ["כמה לידים פעילים יש?", "מה אחוז הסגירה?", "מי בשלב הצעת מחיר בהמתנה?"];
  // Dates, phone numbers, e-mails and amounts keep their own left-to-right order inside Hebrew text.
  // The tools speak YYYY-MM-DD; people read DD/MM/YYYY.
  const ISO_DATE = /\b(\d{4})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b/g;
  // How close to the bottom still counts as "reading the newest text", in pixels.
  const FOLLOW_SLACK = 48;
  const LTR_RUN = /(\d{2}\/\d{2}\/\d{4}|\+?\d[\d\-\s]{5,}\d|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|\$\d[\d,.]*)/;

  // ---------- helpers ----------
  function errorText(detail, status) {
    if (typeof detail === "string" && detail) return detail;
    if (status === 422 || Array.isArray(detail)) return "הפרטים שנשלחו לא תקינים.";
    return "משהו השתבש. אפשר לנסות שוב.";
  }
  async function api(path, options = {}) {
    const res = await fetch(path, { headers: { "Content-Type": "application/json" }, credentials: "same-origin", ...options });
    if (res.status === 401 && path !== "/api/login") { showLogin(); throw new Error("צריך להיכנס שוב."); }
    if (!res.ok) {
      let detail = null;
      try { detail = (await res.json()).detail; } catch (_) {}
      throw new Error(errorText(detail, res.status));
    }
    return res.status === 204 ? null : res.json();
  }
  function escapeHtml(s) { const d = document.createElement("div"); d.textContent = s; return d.innerHTML; }

  // Markdown from the model becomes HTML only through DOMPurify. Raw HTML inside the reply
  // (for example a lead named "<img onerror=...>") is escaped first, so it shows as text.
  let markdown = null;
  function setupMarkdown() {
    if (markdown || !window.marked || !window.DOMPurify) return markdown;
    const renderer = new marked.Renderer();
    renderer.html = (html) => escapeHtml(typeof html === "string" ? html : (html && html.text) || "");
    markdown = (md) => DOMPurify.sanitize(marked.parse(md, { breaks: true, gfm: true, renderer }), { USE_PROFILES: { html: true } });
    return markdown;
  }
  function isolateLtr(root) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) if (LTR_RUN.test(walker.currentNode.nodeValue) && !walker.currentNode.parentNode.closest("bdi")) nodes.push(walker.currentNode);
    for (const node of nodes) {
      const frag = document.createDocumentFragment();
      node.nodeValue.split(LTR_RUN).forEach((part, i) => {
        if (!part) return;
        if (i % 2) { const b = document.createElement("bdi"); b.dir = "ltr"; b.textContent = part; frag.appendChild(b); }
        else frag.appendChild(document.createTextNode(part));
      });
      node.parentNode.replaceChild(frag, node);
    }
  }
  function displayDates(text) { return text.replace(ISO_DATE, "$3/$2/$1"); }
  function renderInto(el, md) {
    md = displayDates(md);
    const toHtml = setupMarkdown();
    if (toHtml) el.innerHTML = toHtml(md);
    else { el.textContent = md; el.style.whiteSpace = "pre-wrap"; } // no sanitizer: plain text only
    isolateLtr(el);
  }
  function setStatus(text) { $("status").textContent = text || ""; }
  function scrollDown() { const m = $("messages"); m.scrollTop = m.scrollHeight; }
  function nearBottom() { const m = $("messages"); return m.scrollHeight - m.scrollTop - m.clientHeight <= FOLLOW_SLACK; }
  // Run a change to the conversation, then keep the newest text in view, unless the
  // reader had scrolled up on purpose before the change: then leave them where they are.
  function follow(change) { const pinned = nearBottom(); change(); if (pinned) scrollDown(); }
  function timeOf(when) { return when.toLocaleTimeString("he-IL", { hour: "2-digit", minute: "2-digit" }); }

  // ---------- auth ----------
  function showLogin() { $("login").classList.remove("hidden"); $("app").classList.add("hidden"); $("login-name").focus(); }
  function showApp() { $("login").classList.add("hidden"); $("app").classList.remove("hidden"); $("who").textContent = state.user ? state.user.name : ""; }

  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("login-error").textContent = "";
    try {
      state.user = await api("/api/login", { method: "POST", body: JSON.stringify({ name: $("login-name").value.trim(), password: $("login-password").value }) });
      $("login-password").value = "";
      showApp();
      await loadConversations();
    } catch (err) { $("login-error").textContent = err.message; }
  });
  $("logout").addEventListener("click", async () => { await api("/api/logout", { method: "POST" }).catch(() => {}); state.user = null; state.current = null; showLogin(); });

  // ---------- conversations ----------
  async function loadConversations() {
    state.conversations = await api("/api/conversations");
    renderConversations();
    if (state.current) await openConversation(state.current); else renderEmpty();
  }
  function renderConversations() {
    const nav = $("conversations"); nav.innerHTML = "";
    for (const c of state.conversations) {
      const b = document.createElement("button");
      b.type = "button"; b.dir = "rtl"; b.textContent = c.title; b.title = c.title;
      if (c.id === state.current) { b.classList.add("active"); b.setAttribute("aria-current", "true"); }
      b.addEventListener("click", () => openConversation(c.id));
      nav.appendChild(b);
    }
  }
  async function openConversation(id) {
    state.current = id;
    const conv = state.conversations.find((c) => c.id === id);
    $("conv-title").textContent = conv ? conv.title : "שיחה";
    renderConversations();
    const messages = await api(`/api/conversations/${id}/messages`);
    $("messages").innerHTML = "";
    for (const m of messages) addBubble(m.role, m.content, { time: m.created_at });
    if (!messages.length) renderEmpty();
    scrollDown();
  }
  function renderEmpty() {
    const box = $("messages"); box.innerHTML = "";
    const div = document.createElement("div"); div.className = "empty";
    const p = document.createElement("p"); p.textContent = "אפשר לשאול על הלידים, או להוסיף ליד חדש."; div.appendChild(p);
    for (const hint of HINTS) {
      const b = document.createElement("button"); b.type = "button"; b.className = "hint"; b.textContent = hint;
      b.addEventListener("click", () => { $("input").value = hint; $("input").focus(); });
      div.appendChild(b);
    }
    box.appendChild(div);
  }
  $("new-chat").addEventListener("click", () => { state.current = null; $("conv-title").textContent = "שיחה חדשה"; renderConversations(); renderEmpty(); $("input").focus(); });

  // ---------- messages ----------
  function addBubble(role, text, { time = null } = {}) {
    const div = document.createElement("div");
    div.className = `msg ${role}`; div.dir = "rtl";
    const head = document.createElement("div"); head.className = "msg-head";
    const author = document.createElement("span"); author.className = "author";
    author.textContent = role === "user" ? (state.user ? state.user.name : "אני") : "עוזר הלידים";
    const stamp = document.createElement("span"); stamp.className = "time";
    stamp.textContent = timeOf(time ? new Date(time + (time.endsWith("Z") ? "" : "Z")) : new Date());
    head.append(author, stamp);
    const body = document.createElement("div"); body.className = "body";
    if (role === "user") { body.textContent = text; body.style.whiteSpace = "pre-wrap"; isolateLtr(body); }
    else renderInto(body, text);
    const msgBody = document.createElement("div"); msgBody.className = "msg-body";
    msgBody.append(head, body);
    div.appendChild(msgBody);
    $("messages").appendChild(div);
    scrollDown();
    return div;
  }
  function toolChip(meta, ev) {
    const label = TOOL_LABELS[ev.name] || "כלי";
    const failed = ev.status === "done" && (ev.summary || "").startsWith("error");
    let chip = meta.querySelector(`.chip.tool[data-name="${ev.name}"].start`);
    if (!chip) { chip = document.createElement("span"); chip.dataset.name = ev.name; meta.appendChild(chip); }
    chip.className = `chip tool ${ev.status}${failed ? " failed" : ""}`;
    chip.textContent = ev.status === "start" ? `${label} · מתבצע` : failed ? `${label} · לא הצליח` : `${label} · הושלם`;
  }
  function usageChip(meta, ev) {
    const u = ev.usage || {};
    const c = document.createElement("span"); c.className = "chip";
    c.textContent = `טוקנים: ${(u.input_tokens || 0).toLocaleString("he-IL")} קלט, ${(u.output_tokens || 0).toLocaleString("he-IL")} פלט · עלות $${(ev.cost_usd || 0).toFixed(4)}`;
    isolateLtr(c);
    meta.appendChild(c);
  }

  // ---------- send + stream ----------
  $("input").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("composer").requestSubmit(); } });
  function updateCounter() {
    const n = $("input").value.length;
    $("counter").textContent = n >= COUNTER_FROM ? `${n.toLocaleString("he-IL")} / ${MAX_CHARS.toLocaleString("he-IL")}` : "";
    $("counter").classList.toggle("over", n > MAX_CHARS);
    if (n <= MAX_CHARS && $("status").textContent.startsWith("ההודעה ארוכה")) setStatus("");
  }
  $("input").addEventListener("input", () => { const t = $("input"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 160) + "px"; updateCounter(); });

  $("composer").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (state.streaming) return;
    const text = $("input").value.trim();
    if (!text) return;
    if (text.length > MAX_CHARS) { setStatus(TOO_LONG(text.length)); return; }
    $("input").value = ""; $("input").style.height = "auto"; updateCounter();
    if ($("messages").querySelector(".empty")) $("messages").innerHTML = "";
    addBubble("user", text);

    const bot = addBubble("assistant", "");
    const body = bot.querySelector(".body"); body.classList.add("cursor");
    const meta = document.createElement("div"); meta.className = "meta"; bot.querySelector(".msg-body").appendChild(meta);
    state.streaming = true; $("send").disabled = true; setStatus("מכינים תשובה…");
    let full = "";
    // A failed turn saves no partial reply, so the screen does not keep one either: the error replaces it.
    const showError = (message) => { full = `**שגיאה:** ${message}`; renderInto(body, full); bot.classList.add("failed"); };
    try {
      const res = await fetch("/api/chat", {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ conversation_id: state.current, message: text }),
      });
      if (res.status === 401) { showLogin(); throw new Error("צריך להיכנס שוב."); }
      if (!res.ok) { let d = null; try { d = (await res.json()).detail; } catch (_) {} throw new Error(errorText(d, res.status)); }
      const reader = res.body.getReader(); const decoder = new TextDecoder(); let buffer = "";
      while (true) {
        const { value, done } = await reader.read(); if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buffer.indexOf("\n\n")) >= 0) {
          const raw = buffer.slice(0, idx); buffer = buffer.slice(idx + 2);
          const line = raw.split("\n").find((l) => l.startsWith("data: ")); if (!line) continue;
          const ev = JSON.parse(line.slice(6));
          if (ev.type === "meta") { state.current = ev.conversation_id; if (ev.title) $("conv-title").textContent = ev.title; }
          else if (ev.type === "text") { full += ev.text; follow(() => renderInto(body, full)); }
          else if (ev.type === "tool") { follow(() => toolChip(meta, ev)); setStatus(`${TOOL_LABELS[ev.name] || "כלי"}…`); }
          else if (ev.type === "done") follow(() => usageChip(meta, ev));
          else if (ev.type === "error") follow(() => showError(ev.message));
        }
      }
    } catch (err) {
      follow(() => showError(err instanceof TypeError ? "אין חיבור לשרת. אפשר לנסות שוב." : err.message));
    } finally {
      follow(() => body.classList.remove("cursor")); state.streaming = false; $("send").disabled = false; setStatus("");
      await loadConversationsQuiet();
    }
  });
  async function loadConversationsQuiet() { try { state.conversations = await api("/api/conversations"); renderConversations(); } catch (_) {} }

  // ---------- boot ----------
  (async () => {
    try { state.user = await api("/api/me"); showApp(); await loadConversations(); }
    catch (_) { showLogin(); }
  })();
})();
