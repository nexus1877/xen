(function () {
  "use strict";

  var STORE = "xen.chat.v2";
  var log = document.getElementById("log");
  var empty = document.getElementById("empty");
  var form = document.getElementById("composer");
  var input = document.getElementById("input");
  var sendBtn = document.getElementById("send");
  var stopBtn = document.getElementById("stop");
  var clearBtn = document.getElementById("clearBtn");
  var kbToggle = document.getElementById("kbToggle");
  var hint = document.getElementById("hint");
  var modelLine = document.getElementById("modelLine");
  var emptyLine = document.getElementById("emptyLine");
  var chips = document.getElementById("chips");

  var state = { messages: [], kb: true, busy: false, controller: null, model: null, modelError: null };

  try {
    var saved = JSON.parse(localStorage.getItem(STORE) || "{}");
    if (Array.isArray(saved.messages)) state.messages = saved.messages;
    if (typeof saved.kb === "boolean") state.kb = saved.kb;
  } catch (e) {}

  function persist() {
    try {
      localStorage.setItem(STORE, JSON.stringify({ messages: state.messages.slice(-60), kb: state.kb }));
    } catch (e) {}
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function scroll() {
    log.scrollTop = log.scrollHeight;
  }

  function bubble(role, text) {
    var wrap = el("div", "msg " + role);
    var body = el("div", "body", text);
    body.setAttribute("dir", "auto");
    wrap.appendChild(body);
    return wrap;
  }

  function showEmpty(show) {
    empty.style.display = show ? "" : "none";
  }

  function renderAll() {
    Array.prototype.slice.call(log.querySelectorAll(".msg")).forEach(function (n) { n.remove(); });
    state.messages.forEach(function (m) {
      var node = bubble(m.role, m.text);
      if (m.meta) node.appendChild(el("div", "meta", m.meta));
      if (m.sources && m.sources.length) node.appendChild(sourcesBlock(m.sources));
      log.appendChild(node);
    });
    showEmpty(state.messages.length === 0);
    scroll();
  }

  function sourcesBlock(hits) {
    var box = el("details", "sources");
    box.appendChild(el("summary", "", "knowledge base · " + hits.length + " passage" + (hits.length === 1 ? "" : "s")));
    hits.forEach(function (hit) {
      var card = el("div", "hit");
      var link = el("a", "", hit.title || hit.url || "source");
      if (hit.url) {
        link.href = hit.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
      }
      card.appendChild(link);
      card.appendChild(el("p", "", hit.content || ""));
      box.appendChild(card);
    });
    return box;
  }

  function setBusy(on) {
    state.busy = on;
    sendBtn.disabled = on;
    sendBtn.hidden = on;
    stopBtn.hidden = !on;
    hint.textContent = on ? "generating on one CPU core…" : "Enter to send";
  }

  function autoGrow() {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 140) + "px";
  }

  async function health() {
    try {
      var res = await fetch("/api/health", { cache: "no-store" });
      var data = await res.json();
      state.model = data.model;
      state.modelError = data.model_error;
      if (data.model) {
        var m = data.model;
        modelLine.textContent = m.params.toLocaleString() + " params · ctx " + m.context + " · step " + m.step;
        emptyLine.textContent = "A " + m.params.toLocaleString() + " parameter checkpoint running on this server. It is small on purpose: expect short, rough answers.";
      } else {
        modelLine.textContent = "model not loaded";
        showEmpty(false);
        var banner = el("div", "msg bot broken");
        var body = el("div", "body error", "The checkpoint failed to load, so chat is off.\n\n" + (data.model_error || "unknown error"));
        banner.appendChild(body);
        log.appendChild(banner);
        input.disabled = true;
        input.placeholder = "chat is off: the model did not load";
        sendBtn.disabled = true;
      }
      if (!data.kb_configured) kbToggle.classList.remove("on");
    } catch (e) {
      modelLine.textContent = "server unreachable";
      emptyLine.textContent = "Could not reach the server. Free Render instances sleep, so the first request can take about a minute.";
    }
  }

  function sseEvents(buffer, onEvent) {
    var parts = buffer.split("\n\n");
    var rest = parts.pop();
    parts.forEach(function (chunk) {
      var name = "message";
      var data = "";
      chunk.split("\n").forEach(function (line) {
        if (line.indexOf("event:") === 0) name = line.slice(6).trim();
        else if (line.indexOf("data:") === 0) data += line.slice(5).trim();
      });
      if (!data) return;
      try { onEvent(name, JSON.parse(data)); } catch (e) {}
    });
    return rest;
  }

  async function ask(text) {
    if (!text || state.busy) return;
    showEmpty(false);

    var userMsg = { role: "user", text: text };
    state.messages.push(userMsg);
    log.appendChild(bubble("user", text));
    scroll();

    var holder = el("div", "msg bot");
    var body = el("div", "body");
    body.setAttribute("dir", "auto");
    var typing = el("span", "typing");
    typing.innerHTML = "<i></i><i></i><i></i>";
    body.appendChild(typing);
    holder.appendChild(body);
    log.appendChild(holder);
    scroll();

    var history = state.messages.slice(0, -1).map(function (m) { return { role: m.role, text: m.text }; });
    state.controller = new AbortController();
    setBusy(true);

    var out = "";
    var started = Date.now();
    var stats = null;
    var failed = null;

    try {
      var res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text, history: history }),
        signal: state.controller.signal
      });
      if (!res.ok || !res.body) {
        var detail = "";
        try { detail = (await res.json()).error || ""; } catch (e) {}
        throw new Error(detail || ("server answered " + res.status));
      }
      var reader = res.body.getReader();
      var decoder = new TextDecoder();
      var buffer = "";
      while (true) {
        var chunk = await reader.read();
        if (chunk.done) break;
        buffer += decoder.decode(chunk.value, { stream: true });
        buffer = sseEvents(buffer, function (name, data) {
          if (name === "token") {
            if (typing.parentNode) typing.remove();
            out += data.t;
            body.textContent = out;
            scroll();
          } else if (name === "error") {
            failed = data.message;
          } else if (name === "done") {
            stats = data;
          }
        });
      }
    } catch (e) {
      if (e.name === "AbortError") {
        failed = null;
      } else {
        failed = e.message || String(e);
      }
    }

    if (typing.parentNode) typing.remove();
    var finalText = (stats && stats.text) || out;
    if (failed) {
      finalText = out ? out : "Error: " + failed;
      body.classList.add("error");
    }
    if (!finalText) finalText = "(no output)";
    body.textContent = finalText;
    var seconds = ((Date.now() - started) / 1000).toFixed(1);
    var metaText = (stats ? stats.tokens + " tokens · " : "") + seconds + "s";
    var meta = el("div", "meta", metaText);
    holder.appendChild(meta);

    var msg = { role: "assistant", text: finalText, meta: metaText };
    state.messages.push(msg);
    persist();

    if (state.kb && !failed && finalText.length > 3) {
      var hits = await lookup(text);
      if (hits.length) {
        msg.sources = hits;
        holder.appendChild(sourcesBlock(hits));
        persist();
        scroll();
      }
    }

    setBusy(false);
    state.controller = null;
    input.focus();
  }

  async function lookup(query) {
    try {
      var res = await fetch("/api/kb", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ q: query, limit: 3 })
      });
      var data = await res.json();
      if (!data.ok) {
        if (data.error && data.error.indexOf("not connected") >= 0) kbToggle.classList.remove("on");
        return [];
      }
      return (data.results || []).filter(function (r) { return r.content; });
    } catch (e) {
      return [];
    }
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var text = input.value.trim();
    if (!text) return;
    input.value = "";
    autoGrow();
    ask(text);
  });

  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      form.dispatchEvent(new Event("submit", { cancelable: true }));
    }
  });

  input.addEventListener("input", autoGrow);

  stopBtn.addEventListener("click", function () {
    if (state.controller) state.controller.abort();
  });

  clearBtn.addEventListener("click", function () {
    if (!state.messages.length) return;
    if (!confirm("Clear this conversation? It lives only in this browser.")) return;
    state.messages = [];
    persist();
    renderAll();
    input.focus();
  });

  kbToggle.addEventListener("click", function () {
    state.kb = !state.kb;
    kbToggle.classList.toggle("on", state.kb);
    kbToggle.setAttribute("aria-pressed", String(state.kb));
    persist();
  });

  chips.addEventListener("click", function (e) {
    var chip = e.target.closest(".chip");
    if (!chip) return;
    ask(chip.dataset.say || chip.textContent);
  });

  renderAll();
  health();
  input.focus();
})();
