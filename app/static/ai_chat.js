/* Asisten Bot AI Web — Custom Router, SSE Streaming, Reasoning, Safe Markdown, & ProposalCard. */

(function () {
  "use strict";

  var CFG_KEY = "catat_ai_config";
  var SHOW_FAB_KEY = "catat_show_ai_fab";
  var TITLES_KEY = "catat_chat_titles";
  var META_KEY = "catat_chat_meta";

  var DEFAULT_CFG = {
    enabled: true,
    name: "Custom Router",
    baseUrl: "",
    apiKey: "",
    model: "",
    models: [],
    useProxy: true,
    stream: true,
    showReasoning: true,
    historyLimit: 12,
    extraPrompt: "",
  };

  function loadJson(key, fallback) {
    try {
      var raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (_) {
      return fallback;
    }
  }

  function saveJson(key, obj) {
    try {
      localStorage.setItem(key, JSON.stringify(obj));
    } catch (_) {}
  }

  function getConfig() {
    var stored = loadJson(CFG_KEY, {});
    return Object.assign({}, DEFAULT_CFG, stored || {});
  }

  function saveConfig(cfg) {
    saveJson(CFG_KEY, cfg);
    syncFabStatus();
  }

  function normalizeBaseUrl(raw) {
    var cleaned = String(raw || "").trim().replace(/\/+$/, "");
    if (!cleaned) return "";
    if (!/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(cleaned)) {
      if (/^(localhost|127\.0\.0\.1|\d{1,3}(?:\.\d{1,3}){3})(:\d+)?(\/|$)/i.test(cleaned)) {
        cleaned = "http://" + cleaned;
      } else {
        cleaned = "https://" + cleaned;
      }
    }
    return cleaned;
  }

  function isConfigReady(cfg) {
    var url = normalizeBaseUrl(cfg.baseUrl);
    var model = (cfg.model || "").trim();
    var key = (cfg.apiKey || "").trim();
    var isLocal = /^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?(\/|$)/i.test(url);
    return Boolean(cfg.enabled && url && model && (key || isLocal));
  }

  function uuid4() {
    if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID();
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, function (c) {
      var r = (Math.random() * 16) | 0;
      var v = c === "x" ? r : (r & 0x3) | 0x8;
      return v.toString(16);
    });
  }

  function formatIdr(n) {
    if (window.catatFormatCurrency) return window.catatFormatCurrency(n);
    return "Rp " + Math.abs(Math.round(Number(n) || 0)).toLocaleString("id-ID");
  }

  /* --------------------------------------------- Impor JSON Provider */
  function balanceJsonDelimiters(text) {
    var stack = [];
    var inStr = false;
    var escape = false;
    for (var i = 0; i < text.length; i++) {
      var ch = text[i];
      if (inStr) {
        if (escape) escape = false;
        else if (ch === "\\") escape = true;
        else if (ch === '"') inStr = false;
        continue;
      }
      if (ch === '"') {
        inStr = true;
      } else if (ch === "{") {
        stack.push("}");
      } else if (ch === "[") {
        stack.push("]");
      } else if (ch === "}" || ch === "]") {
        if (stack.length && stack[stack.length - 1] === ch) stack.pop();
      }
    }
    var suffix = "";
    while (stack.length) suffix += stack.pop();
    return text + suffix;
  }

  function parseProviderJson(rawText) {
    var cleaned = (rawText || "").trim();
    if (!cleaned) throw new Error("JSON kosong");
    // Bersihkan trailing comma sebelum } atau ]
    cleaned = cleaned.replace(/,\s*([}\]])/g, "$1");
    if (/^"provider"\s*:/.test(cleaned) || /^"[a-zA-Z0-9_.-]+"\s*:/.test(cleaned)) {
      cleaned = "{" + cleaned;
    }
    cleaned = balanceJsonDelimiters(cleaned);
    cleaned = cleaned.replace(/,\s*([}\]])/g, "$1");

    var obj = JSON.parse(cleaned);
    var p = obj.provider || obj;
    if (!obj.provider && !p.options && !p.baseURL && !p.baseUrl && typeof obj === "object") {
      var keys = Object.keys(obj);
      if (keys.length === 1 && typeof obj[keys[0]] === "object") p = obj[keys[0]];
    }
    var opts = p.options || {};
    var baseUrl =
      opts.baseURL ||
      opts.baseUrl ||
      opts.base_url ||
      opts.url ||
      p.baseURL ||
      p.baseUrl ||
      p.base_url ||
      p.url ||
      "";
    var apiKey =
      opts.apiKey ||
      opts.api_key ||
      opts.key ||
      p.apiKey ||
      p.api_key ||
      p.key ||
      "";
    var models = [];
    var reasoningFlag = typeof p.reasoning === "boolean" ? p.reasoning : null;

    if (Array.isArray(p.models)) {
      p.models.forEach(function (m) {
        if (typeof m === "string") models.push(m);
        else if (m && typeof m === "object") {
          var id = m.id || m.name || m.model;
          if (id) models.push(String(id));
          if (typeof m.reasoning === "boolean") reasoningFlag = m.reasoning;
        }
      });
    } else if (p.models && typeof p.models === "object") {
      Object.keys(p.models).forEach(function (key) {
        var meta = p.models[key];
        models.push(key);
        if (meta && typeof meta === "object") {
          if (meta.id && models.indexOf(meta.id) === -1) models.push(meta.id);
          if (typeof meta.reasoning === "boolean") reasoningFlag = meta.reasoning;
        }
      });
    }

    return {
      name: p.name || "Custom Router",
      baseUrl: String(baseUrl || "").trim().replace(/\/+$/, ""),
      apiKey: String(apiKey || "").trim(),
      models: models.filter(Boolean),
      reasoning: reasoningFlag,
    };
  }
  window.parseProviderJson = parseProviderJson;

  /* -------------------------------------------- Safe Vanilla JS Markdown */
  function appendInlineNodes(parent, text) {
    // Parse inline `code`, **bold**, *italic* purely via DOM nodes (zero innerHTML)
    var pattern = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g;
    var lastIdx = 0;
    var match;
    while ((match = pattern.exec(text)) !== null) {
      if (match.index > lastIdx) {
        parent.appendChild(document.createTextNode(text.slice(lastIdx, match.index)));
      }
      var tok = match[0];
      var el;
      if (tok[0] === "`") {
        el = document.createElement("code");
        el.textContent = tok.slice(1, -1);
      } else if (tok.slice(0, 2) === "**") {
        el = document.createElement("strong");
        el.textContent = tok.slice(2, -2);
      } else {
        el = document.createElement("em");
        el.textContent = tok.slice(1, -1);
      }
      parent.appendChild(el);
      lastIdx = pattern.lastIndex;
    }
    if (lastIdx < text.length) {
      parent.appendChild(document.createTextNode(text.slice(lastIdx)));
    }
  }

  function isTableDivider(line) {
    return /^\s*\|?(\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$/.test(line);
  }

  function splitTableRow(line) {
    var trimmed = line.trim();
    if (trimmed[0] === "|") trimmed = trimmed.slice(1);
    if (trimmed[trimmed.length - 1] === "|") trimmed = trimmed.slice(0, -1);
    return trimmed.split("|").map(function (c) {
      return c.trim();
    });
  }

  function renderSafeMarkdown(container, raw) {
    container.textContent = "";
    var lines = String(raw || "").replace(/\r\n/g, "\n").split("\n");
    var i = 0;
    var paraBuf = [];

    function flushPara() {
      if (!paraBuf.length) return;
      var p = document.createElement("p");
      paraBuf.forEach(function (ln, idx) {
        if (idx > 0) p.appendChild(document.createElement("br"));
        appendInlineNodes(p, ln);
      });
      container.appendChild(p);
      paraBuf = [];
    }

    while (i < lines.length) {
      var line = lines[i];

      // Fenced code block
      if (/^\s*```/.test(line)) {
        flushPara();
        i++;
        var codeLines = [];
        while (i < lines.length && !/^\s*```/.test(lines[i])) {
          codeLines.push(lines[i]);
          i++;
        }
        if (i < lines.length) i++;
        var pre = document.createElement("pre");
        var code = document.createElement("code");
        code.textContent = codeLines.join("\n");
        pre.appendChild(code);
        container.appendChild(pre);
        continue;
      }

      // Table
      if (line.indexOf("|") !== -1 && i + 1 < lines.length && isTableDivider(lines[i + 1])) {
        flushPara();
        var headers = splitTableRow(line);
        i += 2;
        var rows = [];
        while (i < lines.length && lines[i].indexOf("|") !== -1 && lines[i].trim() !== "") {
          rows.push(splitTableRow(lines[i]));
          i++;
        }
        var wrap = document.createElement("div");
        wrap.className = "ai-table-wrap";
        var table = document.createElement("table");
        table.className = "ai-table" + (headers.length > 3 ? " wide" : "");
        var thead = document.createElement("thead");
        var hr = document.createElement("tr");
        headers.forEach(function (h) {
          var th = document.createElement("th");
          appendInlineNodes(th, h);
          hr.appendChild(th);
        });
        thead.appendChild(hr);
        table.appendChild(thead);

        var tbody = document.createElement("tbody");
        rows.forEach(function (r) {
          var tr = document.createElement("tr");
          headers.forEach(function (_, colIdx) {
            var td = document.createElement("td");
            appendInlineNodes(td, r[colIdx] || "");
            tr.appendChild(td);
          });
          tbody.appendChild(tr);
        });
        table.appendChild(tbody);
        wrap.appendChild(table);
        container.appendChild(wrap);
        continue;
      }

      // Headings
      var hMatch = line.match(/^\s*(#{1,3})\s+(.*)$/);
      if (hMatch) {
        flushPara();
        var lvl = hMatch[1].length;
        var hEl = document.createElement("h" + lvl);
        appendInlineNodes(hEl, hMatch[2]);
        container.appendChild(hEl);
        i++;
        continue;
      }

      // Bullet list
      if (/^\s*[-*]\s+/.test(line)) {
        flushPara();
        var ul = document.createElement("ul");
        while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
          var li = document.createElement("li");
          appendInlineNodes(li, lines[i].replace(/^\s*[-*]\s+/, ""));
          ul.appendChild(li);
          i++;
        }
        container.appendChild(ul);
        continue;
      }

      // Numbered list
      if (/^\s*\d+\.\s+/.test(line)) {
        flushPara();
        var ol = document.createElement("ol");
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          var oli = document.createElement("li");
          appendInlineNodes(oli, lines[i].replace(/^\s*\d+\.\s+/, ""));
          ol.appendChild(oli);
          i++;
        }
        container.appendChild(ol);
        continue;
      }

      if (line.trim() === "") {
        flushPara();
      } else {
        paraBuf.push(line);
      }
      i++;
    }
    flushPara();
  }
  window.renderCatatMarkdown = renderSafeMarkdown;

  /* ---------------------------- Ekstraksi Reasoning & Blok ```catat */
  function extractThinkAndCatat(rawText) {
    var text = String(rawText || "");
    var reasoningParts = [];

    text = text.replace(/<think>([\s\S]*?)<\/think>/gi, function (_, inner) {
      if (inner.trim()) reasoningParts.push(inner.trim());
      return "";
    });
    // Tag <think> yang masih terbuka saat streaming
    var openThink = text.indexOf("<think>");
    if (openThink !== -1) {
      reasoningParts.push(text.slice(openThink + 7).trim());
      text = text.slice(0, openThink);
    }

    var proposals = [];
    text = text.replace(/```catat\s*([\s\S]*?)```/gi, function (_, jsonBody) {
      try {
        var parsed = JSON.parse(jsonBody.trim());
        var list = Array.isArray(parsed) ? parsed : parsed.actions || [];
        if (Array.isArray(list)) {
          list.forEach(function (act) {
            if (act && typeof act === "object" && act.type) {
              proposals.push(act);
            }
          });
        }
      } catch (_) {}
      return "";
    });

    return {
      cleanText: text.trim(),
      reasoning: reasoningParts.join("\n\n").trim(),
      proposals: proposals,
    };
  }

  /* ------------------------------------------- AI Proxy / Direct Client */
  async function fetchModels(baseUrl, apiKey, useProxy) {
    var normUrl = normalizeBaseUrl(baseUrl);
    if (useProxy) {
      var res = await fetch("/api/ai-proxy/models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ base_url: normUrl, api_key: apiKey || "" }),
      });
      var data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Gagal mengambil daftar model");
      return data.models || [];
    } else {
      var target = normUrl.replace(/\/+$/, "") + "/models";
      var headers = { Accept: "application/json" };
      if (apiKey) headers["Authorization"] = "Bearer " + apiKey;
      var directRes = await fetch(target, { headers: headers });
      var directData = await directRes.json();
      if (!directRes.ok) throw new Error(directData.error?.message || "HTTP " + directRes.status);
      var list = directData.data || directData.models || [];
      return list
        .map(function (m) {
          return typeof m === "string" ? m : m.id || m.name || "";
        })
        .filter(Boolean);
    }
  }

  async function callChatApi(cfg, payload, signal, onChunk) {
    var normUrl = normalizeBaseUrl(cfg.baseUrl);
    var res;
    if (cfg.useProxy !== false) {
      res = await fetch("/api/ai-proxy/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          base_url: normUrl,
          api_key: cfg.apiKey || "",
          payload: payload,
        }),
        signal: signal,
      });
    } else {
      var target = normUrl.replace(/\/+$/, "");
      if (!/\/chat\/completions$/.test(target)) target += "/chat/completions";
      var headers = { "Content-Type": "application/json" };
      if (cfg.apiKey) headers["Authorization"] = "Bearer " + cfg.apiKey;
      res = await fetch(target, {
        method: "POST",
        headers: headers,
        body: JSON.stringify(payload),
        signal: signal,
      });
    }

    if (!res.ok) {
      var errTxt = "";
      try {
        var ej = await res.json();
        errTxt = ej.detail || (ej.error && (ej.error.message || ej.error)) || JSON.stringify(ej);
      } catch (_) {
        errTxt = "HTTP " + res.status;
      }
      throw new Error(errTxt);
    }

    if (!payload.stream) {
      var data = await res.json();
      var choice = data.choices && data.choices[0];
      var msg = (choice && choice.message) || {};
      return {
        content: msg.content || "",
        reasoning: msg.reasoning_content || msg.reasoning || "",
      };
    }

    var reader = res.body.getReader();
    var decoder = new TextDecoder("utf-8");
    var buffer = "";
    var accContent = "";
    var accReason = "";

    while (true) {
      var step = await reader.read();
      if (step.done) break;
      buffer += decoder.decode(step.value, { stream: true });
      var lines = buffer.split("\n");
      buffer = lines.pop() || "";

      for (var i = 0; i < lines.length; i++) {
        var line = lines[i].trim();
        if (!line || line.indexOf("data:") !== 0) continue;
        var payloadStr = line.slice(5).trim();
        if (payloadStr === "[DONE]") continue;
        try {
          var chunk = JSON.parse(payloadStr);
          var c = chunk.choices && chunk.choices[0];
          var delta = (c && (c.delta || c.message)) || {};
          if (delta.reasoning_content) accReason += delta.reasoning_content;
          if (delta.reasoning) accReason += delta.reasoning;
          if (delta.content) accContent += delta.content;
          onChunk(accContent, accReason);
        } catch (_) {}
      }
    }
    return { content: accContent, reasoning: accReason };
  }

  /* -------------------------------------------- Settings Page Controller */
  function initSettingsAiBot() {
    var card = document.getElementById("ai-bot");
    if (!card) return;

    var cfg = getConfig();
    var elEnabled = document.getElementById("ai-cfg-enabled");
    var elShowFab = document.getElementById("ai-cfg-show-fab");
    var elName = document.getElementById("ai-cfg-name");
    var elBaseUrl = document.getElementById("ai-cfg-baseurl");
    var elApiKey = document.getElementById("ai-cfg-apikey");
    var elModel = document.getElementById("ai-cfg-model");
    var elProxy = document.getElementById("ai-cfg-proxy");
    var elStream = document.getElementById("ai-cfg-stream");
    var elReason = document.getElementById("ai-cfg-reasoning");
    var elExtra = document.getElementById("ai-cfg-extra-prompt");
    var elBanner = document.getElementById("ai-cfg-banner");
    var elBannerText = document.getElementById("ai-cfg-banner-text");
    var elChips = document.getElementById("ai-model-chips");
    var elBrowseModels = document.getElementById("ai-btn-browse-models");
    var elModelsDialog = document.getElementById("ai-models-dialog");
    var elModelsTitle = document.getElementById("ai-models-dialog-title");
    var elModelsSearch = document.getElementById("ai-models-search");
    var elModelsPrefixes = document.getElementById("ai-models-prefixes");
    var elModelsFullList = document.getElementById("ai-models-full-list");
    var elTestRes = document.getElementById("ai-test-result");
    var activePrefixFilter = "";

    function renderFullModelPicker(list, selected) {
      if (!elModelsFullList || !elModelsPrefixes) return;
      var all = list || [];
      if (elModelsTitle) elModelsTitle.textContent = "Pilih Model AI (" + all.length + ")";

      var prefixes = [];
      all.forEach(function (m) {
        if (m.indexOf("/") !== -1) {
          var p = m.split("/")[0];
          if (prefixes.indexOf(p) === -1) prefixes.push(p);
        }
      });

      elModelsPrefixes.textContent = "";
      var allBtn = document.createElement("button");
      allBtn.type = "button";
      allBtn.className = "choice-pill" + (!activePrefixFilter ? " active" : "");
      allBtn.textContent = "Semua (" + all.length + ")";
      allBtn.addEventListener("click", function () {
        activePrefixFilter = "";
        renderFullModelPicker(all, elModel.value);
      });
      elModelsPrefixes.appendChild(allBtn);

      prefixes.slice(0, 12).forEach(function (pref) {
        var pb = document.createElement("button");
        pb.type = "button";
        pb.className = "choice-pill" + (activePrefixFilter === pref ? " active" : "");
        pb.textContent = pref;
        pb.addEventListener("click", function () {
          activePrefixFilter = pref;
          renderFullModelPicker(all, elModel.value);
        });
        elModelsPrefixes.appendChild(pb);
      });

      var q = (elModelsSearch ? elModelsSearch.value : "").trim().toLowerCase();
      var filtered = all.filter(function (m) {
        if (activePrefixFilter && m.indexOf(activePrefixFilter + "/") !== 0) return false;
        if (q && m.toLowerCase().indexOf(q) === -1) return false;
        return true;
      });

      elModelsFullList.textContent = "";
      if (!filtered.length) {
        var empty = document.createElement("div");
        empty.className = "muted";
        empty.textContent = "Tidak ada model yang cocok dengan pencarian.";
        elModelsFullList.appendChild(empty);
        return;
      }

      filtered.forEach(function (m) {
        var rowBtn = document.createElement("button");
        rowBtn.type = "button";
        rowBtn.className = "model-pick-row" + (m === selected ? " active" : "");
        var nameSpan = document.createElement("span");
        nameSpan.textContent = m;
        rowBtn.appendChild(nameSpan);
        if (m === selected) {
          var badge = document.createElement("span");
          badge.className = "badge badge-ok";
          badge.textContent = "Dipilih";
          rowBtn.appendChild(badge);
        }
        rowBtn.addEventListener("click", function () {
          elModel.value = m;
          renderModelChips(all, m);
          if (elModelsDialog) elModelsDialog.close();
        });
        elModelsFullList.appendChild(rowBtn);
      });
    }

    function renderModelChips(list, selected) {
      elChips.textContent = "";
      var all = list || [];
      if (elBrowseModels) {
        elBrowseModels.style.display = all.length ? "inline-flex" : "none";
        elBrowseModels.textContent = "Lihat & pilih semua model (" + all.length + ")";
      }
      if (!all.length) {
        elChips.style.display = "none";
        return;
      }
      elChips.style.display = "flex";
      all.slice(0, 12).forEach(function (m) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "choice-pill" + (m === selected ? " active" : "");
        btn.textContent = m;
        btn.addEventListener("click", function () {
          elModel.value = m;
          renderModelChips(all, m);
        });
        elChips.appendChild(btn);
      });
    }

    if (elBrowseModels && elModelsDialog) {
      elBrowseModels.addEventListener("click", function () {
        activePrefixFilter = "";
        if (elModelsSearch) elModelsSearch.value = "";
        renderFullModelPicker(cfg.models || [], elModel.value);
        elModelsDialog.showModal();
        if (elModelsSearch) elModelsSearch.focus();
      });
    }
    if (elModelsSearch) {
      elModelsSearch.addEventListener("input", function () {
        renderFullModelPicker(cfg.models || [], elModel.value);
      });
    }

    function updateBanner(c) {
      var ready = isConfigReady(c);
      elBanner.className = "ai-status-banner " + (ready ? "is-ok" : "is-warn");
      elBannerText.textContent = ready
        ? "Siap digunakan: " + (c.name || "Router") + " · " + c.model
        : "Lengkapi API Router (Base URL & Model ID) untuk mulai chat.";
    }

    function readForm() {
      var activeLimit = document.querySelector("#ai-history-pills .choice-pill.active");
      return {
        enabled: elEnabled.checked,
        name: elName.value.trim() || "Custom Router",
        baseUrl: normalizeBaseUrl(elBaseUrl.value),
        apiKey: elApiKey.value.trim(),
        model: elModel.value.trim(),
        models: cfg.models || [],
        useProxy: elProxy.checked,
        stream: elStream.checked,
        showReasoning: elReason.checked,
        historyLimit: activeLimit ? parseInt(activeLimit.dataset.historyLimit, 10) : 12,
        extraPrompt: elExtra.value.trim(),
      };
    }

    function hydrateForm(c) {
      elEnabled.checked = c.enabled !== false;
      if (elShowFab) {
        var showFab = localStorage.getItem(SHOW_FAB_KEY) !== "0";
        elShowFab.checked = showFab;
        document.documentElement.classList.toggle("hide-ai-fab", !showFab);
      }
      elName.value = c.name || "";
      elBaseUrl.value = c.baseUrl || "";
      elApiKey.value = c.apiKey || "";
      elModel.value = c.model || "";
      elProxy.checked = c.useProxy !== false;
      elStream.checked = c.stream !== false;
      elReason.checked = c.showReasoning !== false;
      elExtra.value = c.extraPrompt || "";
      document.querySelectorAll("#ai-history-pills .choice-pill").forEach(function (p) {
        p.classList.toggle("active", parseInt(p.dataset.historyLimit, 10) === (c.historyLimit || 12));
      });
      renderModelChips(c.models || [], c.model);
      updateBanner(c);
    }

    hydrateForm(cfg);

    if (elShowFab) {
      elShowFab.addEventListener("change", function () {
        var show = Boolean(elShowFab.checked);
        try {
          localStorage.setItem(SHOW_FAB_KEY, show ? "1" : "0");
        } catch (_) {}
        document.documentElement.classList.toggle("hide-ai-fab", !show);
      });
    }

    document.querySelectorAll(".ai-preset-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        elName.value = btn.dataset.presetName || "";
        elBaseUrl.value = btn.dataset.presetUrl || "";
        elModel.value = btn.dataset.presetModel || "";
        elTestRes.textContent = "Preset diterapkan. Lengkapi API Key (jika perlu) lalu klik Simpan.";
      });
    });

    document.querySelectorAll("#ai-history-pills .choice-pill").forEach(function (pill) {
      pill.addEventListener("click", function () {
        document.querySelectorAll("#ai-history-pills .choice-pill").forEach(function (x) {
          x.classList.remove("active");
        });
        pill.classList.add("active");
      });
    });

    var btnImport = document.getElementById("ai-btn-import-json");
    if (btnImport) {
      btnImport.addEventListener("click", function () {
        var raw = document.getElementById("ai-json-import").value;
        try {
          var parsed = parseProviderJson(raw);
          if (parsed.name) elName.value = parsed.name;
          if (parsed.baseUrl) elBaseUrl.value = parsed.baseUrl;
          if (parsed.apiKey) elApiKey.value = parsed.apiKey;
          if (parsed.models.length) {
            cfg.models = parsed.models;
            if (!elModel.value || parsed.models.indexOf(elModel.value) === -1) {
              elModel.value = parsed.models[0];
            }
            renderModelChips(cfg.models, elModel.value);
          }
          if (parsed.reasoning !== null) elReason.checked = parsed.reasoning;
          cfg = readForm();
          saveConfig(cfg);
          updateBanner(cfg);
          elTestRes.textContent = "JSON provider berhasil diimpor & disimpan lokal.";
        } catch (err) {
          window.showAlert("Gagal impor JSON: " + err.message, "error");
        }
      });
    }

    document.getElementById("ai-btn-save").addEventListener("click", function () {
      cfg = readForm();
      saveConfig(cfg);
      updateBanner(cfg);
      elTestRes.textContent = "Pengaturan disimpan secara lokal di browser.";
    });

    document.getElementById("ai-btn-fetch-models").addEventListener("click", async function () {
      var cur = readForm();
      if (!cur.baseUrl) {
        window.showAlert("Isi Base URL terlebih dahulu.", "warning");
        return;
      }
      elTestRes.textContent = "Mengambil daftar model...";
      try {
        var models = await fetchModels(cur.baseUrl, cur.apiKey, cur.useProxy);
        cfg.models = models;
        if (models.length && !elModel.value.trim()) elModel.value = models[0];
        renderModelChips(models, elModel.value);
        cfg = readForm();
        saveConfig(cfg);
        elTestRes.textContent = models.length
          ? "Ditemukan " + models.length + " model."
          : "Endpoint tidak mengembalikan daftar model.";
      } catch (err) {
        elTestRes.textContent = "Gagal: " + err.message;
      }
    });

    document.getElementById("ai-btn-test").addEventListener("click", async function () {
      var cur = readForm();
      if (!cur.baseUrl || !cur.model) {
        window.showAlert("Lengkapi Base URL dan Model ID terlebih dahulu.", "warning");
        return;
      }
      saveConfig(cur);
      updateBanner(cur);
      elTestRes.textContent = "Menguji koneksi ke router...";
      try {
        var resp = await callChatApi(
          Object.assign({}, cur, { stream: false }),
          {
            model: cur.model,
            stream: false,
            max_tokens: 16,
            messages: [{ role: "user", content: "Balas hanya kata: OK" }],
          },
          null,
          function () {}
        );
        elTestRes.textContent = "Koneksi berhasil: " + (resp.content || "OK").slice(0, 60);
      } catch (err) {
        elTestRes.textContent = "Tes gagal: " + err.message;
      }
    });

    document.getElementById("ai-btn-clear-chats").addEventListener("click", async function () {
      if (!window.confirm("Hapus semua riwayat chat? Perubahan ikut tersinkron ke HP.")) return;
      try {
        var res = await fetch("/api/web-chat/sessions", { method: "DELETE" });
        if (!res.ok) throw new Error("Gagal menghapus riwayat");
        localStorage.removeItem(TITLES_KEY);
        localStorage.removeItem(META_KEY);
        window.showAlert("Semua riwayat chat dihapus.", "success");
      } catch (err) {
        window.showAlert(err.message, "error");
      }
    });
  }

  /* ---------------------------------------------- FAB & Chat Popup State */
  var fab = document.getElementById("ai-fab");
  var fabDot = document.getElementById("ai-fab-dot");
  var overlay = document.getElementById("ai-overlay");
  var popup = document.getElementById("ai-popup");
  var messagesEl = document.getElementById("ai-messages");
  var quickPromptsEl = document.getElementById("ai-quick-prompts");
  var composerForm = document.getElementById("ai-composer");
  var inputEl = document.getElementById("ai-input");
  var btnSend = document.getElementById("ai-btn-send");
  var btnStop = document.getElementById("ai-btn-stop");
  var btnAttach = document.getElementById("ai-btn-attach");
  var imageInput = document.getElementById("ai-image-input");
  var attachPreview = document.getElementById("ai-attach-preview");
  var attachThumb = document.getElementById("ai-attach-thumb");
  var attachName = document.getElementById("ai-attach-name");
  var attachClear = document.getElementById("ai-attach-clear");
  var sessionsDrawer = document.getElementById("ai-sessions-drawer");
  var sessionsListEl = document.getElementById("ai-sessions-list");

  var activeSessionId = null;
  var activeMessages = [];
  var activeAbort = null;
  var cachedContext = null;
  var pendingAttachment = null;

  function clearAttachment() {
    pendingAttachment = null;
    if (imageInput) imageInput.value = "";
    if (attachPreview) attachPreview.classList.remove("open");
    if (attachThumb) attachThumb.src = "";
  }

  function compressImageToDataUrl(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onerror = function () { reject(new Error("Gagal membaca gambar")); };
      reader.onload = function (ev) {
        var img = new Image();
        img.onerror = function () { reject(new Error("Format gambar tidak didukung")); };
        img.onload = function () {
          var maxDim = 1280;
          var w = img.width;
          var h = img.height;
          if (w > maxDim || h > maxDim) {
            if (w >= h) {
              h = Math.round((h * maxDim) / w);
              w = maxDim;
            } else {
              w = Math.round((w * maxDim) / h);
              h = maxDim;
            }
          }
          var canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          var ctx = canvas.getContext("2d");
          ctx.drawImage(img, 0, 0, w, h);
          resolve(canvas.toDataURL("image/jpeg", 0.82));
        };
        img.src = ev.target.result;
      };
      reader.readAsDataURL(file);
    });
  }

  function syncFabStatus() {
    var cfg = getConfig();
    var isEn = document.documentElement.dataset.lang === "en";
    if (fabDot) fabDot.classList.toggle("is-ready", isConfigReady(cfg));
    var pName = document.getElementById("ai-popup-provider");
    var mLabel = document.getElementById("ai-popup-model-label");
    var pDot = document.getElementById("ai-popup-dot");
    if (pName) pName.textContent = cfg.name || (isEn ? "Catat Assistant" : "Asisten Catat");
    if (mLabel) {
      mLabel.textContent = isConfigReady(cfg)
        ? cfg.model + (isEn ? " · synced" : " · tersinkron")
        : (isEn ? "Not configured · open API Settings" : "Belum disetel · klik Pengaturan API");
    }
    if (pDot) {
      pDot.style.background = isConfigReady(cfg) ? "var(--live)" : "var(--complementary)";
    }
  }

  function getMetaMap() {
    return loadJson(META_KEY, {});
  }
  function saveMessageMeta(localId, patch) {
    var map = getMetaMap();
    map[localId] = Object.assign({}, map[localId] || {}, patch);
    var keys = Object.keys(map);
    if (keys.length > 200) {
      keys.slice(0, keys.length - 200).forEach(function (k) {
        delete map[k];
      });
    }
    saveJson(META_KEY, map);
  }

  function actionBadgeLabel(type) {
    if (type === "transaction") return "Transaksi";
    if (type === "budget") return "Budget";
    if (type === "goal_deposit") return "Setor Target";
    if (type === "edit_transaction") return "Ubah Transaksi";
    return type;
  }

  function summarizeAction(act) {
    if (act.type === "transaction") {
      var kindLbl = act.kind === "income" ? "Masuk" : act.kind === "transfer" ? "Transfer" : "Keluar";
      return (
        kindLbl +
        " " +
        formatIdr(act.amount) +
        (act.category ? " · " + act.category : "") +
        (act.account ? " · " + act.account : "") +
        (act.merchant ? " (" + act.merchant + ")" : "")
      );
    }
    if (act.type === "budget") {
      return "Budget " + (act.category || "-") + ": " + formatIdr(act.amount) + (act.period ? " (" + act.period + ")" : "");
    }
    if (act.type === "goal_deposit") {
      return "Setor ke " + (act.goal || "-") + ": " + formatIdr(act.amount);
    }
    if (act.type === "edit_transaction") {
      return "Ubah #" + String(act.targetId || act.target_id || "").slice(0, 8) + (act.amount ? " -> " + formatIdr(act.amount) : "");
    }
    return JSON.stringify(act);
  }

  function buildProposalCard(msgLocalId, initialProposals, initialState) {
    var meta = getMetaMap()[msgLocalId] || {};
    var state = initialState || meta.proposalState || "pending";
    var items = (meta.proposals || initialProposals || []).map(function (p) {
      return Object.assign({ _checked: true, _editing: false }, p);
    });

    var card = document.createElement("div");
    card.className = "proposal-card";

    function renderCard() {
      card.textContent = "";
      var head = document.createElement("div");
      head.className = "card-head";
      head.style.marginBottom = "4px";
      var hTitle = document.createElement("strong");
      hTitle.textContent = "Usulan Aksi (" + items.length + ")";
      var statusBadge = document.createElement("span");
      statusBadge.className =
        "badge " + (state === "confirmed" ? "badge-ok" : state === "ignored" ? "badge-off" : "badge-pending");
      statusBadge.textContent =
        state === "confirmed" ? "Terkonfirmasi" : state === "ignored" ? "Diabaikan" : "Menunggu konfirmasi";
      head.appendChild(hTitle);
      head.appendChild(statusBadge);
      card.appendChild(head);

      items.forEach(function (act, idx) {
        var row = document.createElement("div");
        row.className = "proposal-item";

        var rowHead = document.createElement("div");
        rowHead.className = "proposal-item-head";

        var checkLabel = document.createElement("label");
        checkLabel.className = "proposal-item-check";
        var cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = act._checked !== false;
        cb.disabled = state !== "pending";
        cb.addEventListener("change", function () {
          act._checked = cb.checked;
          updateConfirmCount();
        });

        var badge = document.createElement("span");
        badge.className = "badge-source";
        badge.textContent = actionBadgeLabel(act.type);

        var summary = document.createElement("span");
        summary.style.fontSize = "12.5px";
        summary.textContent = summarizeAction(act);

        checkLabel.appendChild(cb);
        checkLabel.appendChild(badge);
        checkLabel.appendChild(summary);
        rowHead.appendChild(checkLabel);

        if (state === "pending") {
          var editBtn = document.createElement("button");
          editBtn.type = "button";
          editBtn.className = "btn btn-sm btn-ghost";
          editBtn.textContent = act._editing ? "Selesai" : "Ubah";
          editBtn.addEventListener("click", function () {
            act._editing = !act._editing;
            renderCard();
          });
          rowHead.appendChild(editBtn);
        }

        row.appendChild(rowHead);

        if (act._editing && state === "pending") {
          var editor = document.createElement("div");
          editor.className = "proposal-editor";

          function addInput(labelText, key, type) {
            var f = document.createElement("div");
            f.className = "field";
            var lb = document.createElement("label");
            lb.textContent = labelText;
            var inp = document.createElement("input");
            inp.type = type || "text";
            inp.value = act[key] == null ? "" : String(act[key]);
            inp.addEventListener("input", function () {
              act[key] = type === "number" ? Number(inp.value) || 0 : inp.value;
              summary.textContent = summarizeAction(act);
            });
            f.appendChild(lb);
            f.appendChild(inp);
            editor.appendChild(f);
          }

          if (act.type === "transaction") {
            var kf = document.createElement("div");
            kf.className = "field";
            var klb = document.createElement("label");
            klb.textContent = "Jenis";
            var ksel = document.createElement("select");
            [
              ["expense", "Pengeluaran"],
              ["income", "Pemasukan"],
              ["transfer", "Transfer"],
            ].forEach(function (pair) {
              var opt = document.createElement("option");
              opt.value = pair[0];
              opt.textContent = pair[1];
              if ((act.kind || "expense") === pair[0]) opt.selected = true;
              ksel.appendChild(opt);
            });
            ksel.addEventListener("change", function () {
              act.kind = ksel.value;
              summary.textContent = summarizeAction(act);
            });
            kf.appendChild(klb);
            kf.appendChild(ksel);
            editor.appendChild(kf);
          }
          addInput("Nominal", "amount", "number");
          if (act.type === "transaction" || act.type === "edit_transaction") {
            addInput("Dompet", "account");
            if (act.kind === "transfer" || act.toAccount || act.to_account) {
              addInput("Ke Dompet", "toAccount");
            }
            addInput("Kategori", "category");
            addInput("Merchant", "merchant");
            addInput("Tanggal (YYYY-MM-DD)", "date");
            addInput("Catatan", "note");
          } else if (act.type === "budget") {
            addInput("Kategori", "category");
            addInput("Periode (YYYY-MM)", "period");
          } else if (act.type === "goal_deposit") {
            addInput("Nama Target", "goal");
            addInput("Catatan", "note");
          }
          row.appendChild(editor);
        }

        card.appendChild(row);
      });

      if (state === "pending") {
        var foot = document.createElement("div");
        foot.className = "row-actions end";

        var ignoreBtn = document.createElement("button");
        ignoreBtn.type = "button";
        ignoreBtn.className = "btn btn-sm btn-ghost";
        ignoreBtn.textContent = "Abaikan";
        ignoreBtn.addEventListener("click", function () {
          state = "ignored";
          saveMessageMeta(msgLocalId, { proposals: items, proposalState: "ignored" });
          renderCard();
        });

        var confirmBtn = document.createElement("button");
        confirmBtn.type = "button";
        confirmBtn.className = "btn btn-sm btn-primary";

        function updateConfirmCount() {
          var cnt = items.filter(function (x) {
            return x._checked !== false;
          }).length;
          confirmBtn.textContent = "Konfirmasi (" + cnt + ")";
          confirmBtn.disabled = cnt === 0;
        }
        updateConfirmCount();

        confirmBtn.addEventListener("click", async function () {
          var selected = items.filter(function (x) {
            return x._checked !== false;
          });
          if (!selected.length) return;
          confirmBtn.disabled = true;
          confirmBtn.textContent = "Menyimpan...";
          try {
            var res = await fetch("/api/web-chat/apply-actions", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ actions: selected }),
            });
            var data = await res.json();
            if (!res.ok) throw new Error(data.detail || "Gagal menerapkan aksi");
            if (data.errors && data.errors.length) {
              window.showAlert(data.errors.join("\n"), "warning");
            }
            if (data.applied && data.applied.length) {
              state = "confirmed";
              saveMessageMeta(msgLocalId, { proposals: items, proposalState: "confirmed" });
              renderCard();
              cachedContext = null;
              window.showAlert(
                data.applied.length + " aksi berhasil disimpan. Muat ulang halaman untuk melihat angka terbaru.",
                "success"
              );
            } else {
              updateConfirmCount();
            }
          } catch (err) {
            window.showAlert(err.message, "error");
            updateConfirmCount();
          }
        });

        foot.appendChild(ignoreBtn);
        foot.appendChild(confirmBtn);
        card.appendChild(foot);
      }
    }

    renderCard();
    return card;
  }

  function renderPopupMessages() {
    if (!messagesEl) return;
    messagesEl.textContent = "";
    if (quickPromptsEl) {
      quickPromptsEl.style.display = activeMessages.length ? "none" : "flex";
    }

    if (!activeMessages.length) {
      var empty = document.createElement("div");
      empty.className = "empty";
      var st = document.createElement("strong");
      st.textContent = "Mulai percakapan dengan Asisten Catat";
      empty.appendChild(st);
      empty.appendChild(
        document.createTextNode("Tanyakan ringkasan pengeluaran, cek budget, atau catat transaksi baru.")
      );
      messagesEl.appendChild(empty);
      return;
    }

    var cfg = getConfig();
    var metaMap = getMetaMap();

    activeMessages.forEach(function (msg) {
      var wrap = document.createElement("div");
      wrap.className = "ai-msg " + (msg.role === "user" ? "user" : "assistant");

      var bubble = document.createElement("div");
      bubble.className = "ai-bubble";

      var meta = metaMap[msg.local_id] || {};
      var reasonText = msg.reasoning || meta.reasoning || "";
      if (msg.role === "assistant" && cfg.showReasoning !== false && reasonText) {
        var det = document.createElement("details");
        det.className = "ai-reasoning";
        if (msg.streaming && !msg.content) det.open = true;
        var sum = document.createElement("summary");
        sum.textContent = "Proses berpikir";
        var rBody = document.createElement("div");
        rBody.className = "ai-reasoning-body";
        rBody.textContent = reasonText;
        det.appendChild(sum);
        det.appendChild(rBody);
        bubble.appendChild(det);
      }

      if (msg.role === "assistant") {
        var mdDiv = document.createElement("div");
        mdDiv.className = "ai-markdown";
        renderSafeMarkdown(mdDiv, msg.content || (msg.streaming ? "..." : ""));
        bubble.appendChild(mdDiv);
      } else {
        var txtDiv = document.createElement("div");
        txtDiv.style.whiteSpace = "pre-wrap";
        txtDiv.textContent = msg.content || "";
        bubble.appendChild(txtDiv);
      }

      wrap.appendChild(bubble);

      var props = msg.proposals || meta.proposals || [];
      if (msg.role === "assistant" && props.length) {
        wrap.appendChild(buildProposalCard(msg.local_id, props));
      }

      var footer = document.createElement("div");
      footer.className = "ai-msg-meta";
      var who = document.createElement("span");
      who.textContent = msg.role === "user" ? "Kamu" : "Asisten AI";
      var copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "btn btn-sm btn-ghost";
      copyBtn.style.padding = "2px 8px";
      copyBtn.textContent = "Salin";
      copyBtn.addEventListener("click", function () {
        if (navigator.clipboard) navigator.clipboard.writeText(msg.content || "");
      });
      footer.appendChild(who);
      footer.appendChild(copyBtn);
      wrap.appendChild(footer);

      messagesEl.appendChild(wrap);
    });

    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  async function saveMessagesToServer(msgs) {
    try {
      await fetch("/api/web-chat/messages", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: msgs }),
      });
    } catch (_) {}
  }

  async function loadContext() {
    if (cachedContext) return cachedContext;
    var res = await fetch("/api/web-chat/context");
    if (!res.ok) throw new Error("Gagal mengambil konteks keuangan");
    cachedContext = await res.json();
    return cachedContext;
  }

  function buildSystemPrompt(snapshotText, extraPrompt) {
    var lines = [
      "Kamu adalah asisten keuangan pribadi di aplikasi Catat.",
      "Jawab dalam bahasa Indonesia yang ringkas, akurat, dan berdasarkan data nyata pengguna.",
      "",
      snapshotText,
      "",
      "ATURAN USULAN AKSI:",
      "Jangan pernah mengklaim sudah menyimpan ke database — setiap mutasi wajib user konfirmasi dulu.",
      "Jika user meminta mencatat/mengubah transaksi, mengatur budget, atau menyetor target tabungan,",
      "sertakan tepat satu blok ```catat berisi JSON valid dengan format:",
      "```catat",
      '{"actions":[',
      '  {"type":"transaction","kind":"expense","amount":25000,"account":"Cash","category":"Makanan","merchant":"Warkop","note":"","date":"YYYY-MM-DD"},',
      '  {"type":"budget","category":"Makanan","amount":1500000,"period":"YYYY-MM"},',
      '  {"type":"goal_deposit","goal":"Dana Darurat","amount":500000,"note":"","date":"YYYY-MM-DD"},',
      '  {"type":"edit_transaction","targetId":"<id>","amount":30000,"account":"BCA"}',
      "]}",
      "```",
      "Pakai nama dompet, kategori, target, dan ID persis dari KONDISI SEKARANG di atas.",
    ];
    if (extraPrompt && extraPrompt.trim()) {
      lines.push("", "INSTRUKSI TAMBAHAN USER:", extraPrompt.trim());
    }
    return lines.join("\n");
  }

  async function sendMessage(text) {
    var trimmed = (text || "").trim();
    var attachment = pendingAttachment;
    if ((!trimmed && !attachment) || activeAbort) return;

    var cfg = getConfig();
    if (!isConfigReady(cfg)) {
      window.location.href = "/settings#ai-bot";
      return;
    }

    var promptForUser = trimmed || "Baca struk/gambar ini dan usulkan catatan transaksinya dalam blok catat.";
    var storedContent = attachment ? "[Foto struk] " + promptForUser : promptForUser;
    clearAttachment();

    if (!activeSessionId) activeSessionId = uuid4();
    var userMsg = {
      local_id: uuid4(),
      session_id: activeSessionId,
      role: "user",
      content: storedContent,
      created_at: new Date().toISOString(),
    };
    activeMessages.push(userMsg);

    var assistantId = uuid4();
    var assistantMsg = {
      local_id: assistantId,
      session_id: activeSessionId,
      role: "assistant",
      content: "",
      reasoning: "",
      proposals: [],
      streaming: true,
      created_at: new Date().toISOString(),
    };
    activeMessages.push(assistantMsg);
    renderPopupMessages();

    if (btnSend) btnSend.style.display = "none";
    if (btnStop) btnStop.style.display = "inline-flex";
    activeAbort = new AbortController();

    try {
      await saveMessagesToServer([userMsg]);
      var ctx = await loadContext();
      var systemPrompt = buildSystemPrompt(ctx.snapshot_text, cfg.extraPrompt);

      var limit = cfg.historyLimit || 12;
      var prior = activeMessages
        .slice(0, activeMessages.length - 1)
        .slice(-limit)
        .map(function (m, idx, arr) {
          if (attachment && idx === arr.length - 1 && m.local_id === userMsg.local_id) {
            return {
              role: "user",
              content: [
                { type: "text", text: promptForUser },
                { type: "image_url", image_url: { url: attachment.dataUrl } },
              ],
            };
          }
          return { role: m.role, content: m.content };
        });

      var payload = {
        model: cfg.model,
        stream: cfg.stream !== false,
        messages: [{ role: "system", content: systemPrompt }].concat(prior),
      };

      var result = await callChatApi(
        cfg,
        payload,
        activeAbort.signal,
        function (rawContent, rawReason) {
          var parsed = extractThinkAndCatat(rawContent);
          assistantMsg.content = parsed.cleanText;
          assistantMsg.reasoning = [rawReason, parsed.reasoning].filter(Boolean).join("\n\n").trim();
          renderPopupMessages();
        }
      );

      var finalParsed = extractThinkAndCatat(result.content);
      var cleanText =
        finalParsed.cleanText ||
        (finalParsed.proposals.length
          ? "Berikut usulan aksi yang siap kamu periksa dan konfirmasi:"
          : "");
      var finalReason = [result.reasoning, finalParsed.reasoning]
        .filter(Boolean)
        .join("\n\n")
        .trim();

      assistantMsg.content = cleanText;
      assistantMsg.reasoning = finalReason;
      assistantMsg.proposals = finalParsed.proposals;
      assistantMsg.streaming = false;

      if (finalReason || finalParsed.proposals.length) {
        saveMessageMeta(assistantId, {
          reasoning: finalReason,
          proposals: finalParsed.proposals,
          proposalState: "pending",
        });
      }
      await saveMessagesToServer([assistantMsg]);
    } catch (err) {
      assistantMsg.streaming = false;
      if (err && err.name === "AbortError") {
        if (!assistantMsg.content) assistantMsg.content = "(Respons dihentikan)";
      } else {
        assistantMsg.content = "Gagal menghubungi router AI: " + (err ? err.message : "error");
      }
    } finally {
      activeAbort = null;
      if (btnSend) btnSend.style.display = "inline-flex";
      if (btnStop) btnStop.style.display = "none";
      renderPopupMessages();
    }
  }

  async function openSessionInPopup(sessionId) {
    activeSessionId = sessionId;
    activeMessages = [];
    renderPopupMessages();
    openPopup();
    try {
      var res = await fetch("/api/web-chat/sessions/" + encodeURIComponent(sessionId));
      var data = await res.json();
      activeMessages = (data.messages || []).map(function (m) {
        return {
          local_id: m.local_id,
          session_id: m.session_id,
          role: m.role,
          content: m.content,
          created_at: m.created_at,
        };
      });
      renderPopupMessages();
    } catch (_) {}
  }

  async function loadSessionsIntoDrawer() {
    if (!sessionsListEl) return;
    sessionsListEl.textContent = "Memuat sesi...";
    try {
      var res = await fetch("/api/web-chat/sessions");
      var data = await res.json();
      var titles = loadJson(TITLES_KEY, {});
      sessionsListEl.textContent = "";
      var list = data.sessions || [];
      if (!list.length) {
        sessionsListEl.textContent = "Belum ada riwayat sesi.";
        return;
      }
      list.forEach(function (s) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className =
          "chat-session-item" + (s.session_id === activeSessionId ? " active" : "");
        btn.style.textAlign = "left";
        btn.style.cursor = "pointer";
        var t = document.createElement("strong");
        t.textContent = titles[s.session_id] || s.preview || "Sesi " + s.session_id.slice(0, 8);
        var sub = document.createElement("span");
        sub.className = "cell-sub";
        sub.textContent = s.count + " pesan";
        btn.appendChild(t);
        btn.appendChild(sub);
        btn.addEventListener("click", function () {
          sessionsDrawer.classList.remove("open");
          openSessionInPopup(s.session_id);
        });
        sessionsListEl.appendChild(btn);
      });
    } catch (_) {
      sessionsListEl.textContent = "Gagal memuat sesi.";
    }
  }

  function openPopup() {
    if (!overlay) return;
    syncFabStatus();
    overlay.classList.add("open");
    overlay.setAttribute("aria-hidden", "false");
    renderPopupMessages();
    if (inputEl) inputEl.focus();
  }

  function closePopup() {
    if (!overlay) return;
    overlay.classList.remove("open");
    overlay.setAttribute("aria-hidden", "true");
    if (sessionsDrawer) sessionsDrawer.classList.remove("open");
  }

  function initDraggableFab() {
    if (!fab) return;
    var POS_KEY = "catat_ai_fab_pos";
    var margin = 20;
    var hasDragged = false;
    var suppressNextClick = false;
    var pointerId = null;
    var startX = 0, startY = 0, origLeft = 0, origTop = 0;

    function clampRatio(r) {
      return Math.max(0.1, Math.min(0.88, r));
    }

    function applyPos(edge, yRatio, animate) {
      var w = fab.offsetWidth || 120;
      var h = fab.offsetHeight || 44;
      var vw = window.innerWidth;
      var vh = window.innerHeight;
      var safeY = 72;
      var left = edge === "left" ? margin : Math.max(margin, vw - w - margin);
      var maxTop = Math.max(safeY, vh - h - safeY);
      var top = Math.max(safeY, Math.min(maxTop, Math.round(clampRatio(yRatio) * vh)));
      if (animate) fab.classList.add("snap-anim");
      else fab.classList.remove("snap-anim");
      fab.style.right = "auto";
      fab.style.bottom = "auto";
      fab.style.left = left + "px";
      fab.style.top = top + "px";
    }

    function restoreSavedPos() {
      try {
        var raw = localStorage.getItem(POS_KEY);
        if (!raw) return;
        var parsed = JSON.parse(raw);
        if (parsed && (parsed.edge === "left" || parsed.edge === "right") && typeof parsed.yRatio === "number") {
          applyPos(parsed.edge, parsed.yRatio, false);
        }
      } catch (_) {}
    }

    restoreSavedPos();
    window.addEventListener("resize", restoreSavedPos);

    fab.addEventListener("pointerdown", function (ev) {
      if (ev.button !== 0 && ev.pointerType === "mouse") return;
      pointerId = ev.pointerId;
      hasDragged = false;
      var rect = fab.getBoundingClientRect();
      startX = ev.clientX;
      startY = ev.clientY;
      origLeft = rect.left;
      origTop = rect.top;
      fab.classList.remove("snap-anim");
      if (fab.setPointerCapture) {
        try { fab.setPointerCapture(ev.pointerId); } catch (_) {}
      }
    });

    fab.addEventListener("pointermove", function (ev) {
      if (pointerId === null || ev.pointerId !== pointerId) return;
      var dx = ev.clientX - startX;
      var dy = ev.clientY - startY;
      if (!hasDragged && Math.hypot(dx, dy) < 6) return;
      hasDragged = true;
      fab.classList.add("is-dragging");
      var w = fab.offsetWidth || 120;
      var h = fab.offsetHeight || 44;
      var nextLeft = Math.max(8, Math.min(window.innerWidth - w - 8, origLeft + dx));
      var nextTop = Math.max(8, Math.min(window.innerHeight - h - 8, origTop + dy));
      fab.style.right = "auto";
      fab.style.bottom = "auto";
      fab.style.left = nextLeft + "px";
      fab.style.top = nextTop + "px";
    });

    function endDrag(ev) {
      if (pointerId === null || ev.pointerId !== pointerId) return;
      pointerId = null;
      fab.classList.remove("is-dragging");
      if (!hasDragged) return;
      suppressNextClick = true;
      setTimeout(function () { suppressNextClick = false; }, 120);
      var rect = fab.getBoundingClientRect();
      var edge = (rect.left + rect.width / 2) < (window.innerWidth / 2) ? "left" : "right";
      var yRatio = clampRatio(rect.top / Math.max(1, window.innerHeight));
      applyPos(edge, yRatio, true);
      try {
        localStorage.setItem(POS_KEY, JSON.stringify({ edge: edge, yRatio: yRatio }));
      } catch (_) {}
    }

    fab.addEventListener("pointerup", endDrag);
    fab.addEventListener("pointercancel", endDrag);

    return function shouldSuppressClick() {
      if (suppressNextClick) {
        suppressNextClick = false;
        return true;
      }
      return false;
    };
  }

  function initPopup() {
    syncFabStatus();
    if (!fab || !overlay) return;
    var shouldSuppressClick = initDraggableFab();

    fab.addEventListener("click", function () {
      if (shouldSuppressClick()) return;
      var cfg = getConfig();
      if (!isConfigReady(cfg)) {
        window.location.href = "/settings#ai-bot";
        return;
      }
      if (!activeSessionId) activeSessionId = uuid4();
      openPopup();
    });

    overlay.addEventListener("click", function (ev) {
      if (ev.target === overlay) closePopup();
    });

    document.getElementById("ai-btn-close").addEventListener("click", closePopup);
    document.getElementById("ai-btn-expand").addEventListener("click", function () {
      if (popup) popup.classList.toggle("is-expanded");
    });
    document.getElementById("ai-btn-new").addEventListener("click", function () {
      if (activeAbort) activeAbort.abort();
      activeSessionId = uuid4();
      activeMessages = [];
      if (sessionsDrawer) sessionsDrawer.classList.remove("open");
      renderPopupMessages();
    });
    document.getElementById("ai-btn-sessions").addEventListener("click", function () {
      if (!sessionsDrawer) return;
      var willOpen = !sessionsDrawer.classList.contains("open");
      sessionsDrawer.classList.toggle("open", willOpen);
      if (willOpen) loadSessionsIntoDrawer();
    });
    document.getElementById("ai-sessions-close").addEventListener("click", function () {
      if (sessionsDrawer) sessionsDrawer.classList.remove("open");
    });

    if (btnStop) {
      btnStop.addEventListener("click", function () {
        if (activeAbort) activeAbort.abort();
      });
    }

    if (btnAttach && imageInput) {
      btnAttach.addEventListener("click", function () {
        imageInput.click();
      });
      imageInput.addEventListener("change", async function () {
        var file = imageInput.files && imageInput.files[0];
        if (!file) return;
        try {
          var dataUrl = await compressImageToDataUrl(file);
          pendingAttachment = { name: file.name || "struk.jpg", dataUrl: dataUrl };
          if (attachThumb) attachThumb.src = dataUrl;
          if (attachName) attachName.textContent = pendingAttachment.name;
          if (attachPreview) attachPreview.classList.add("open");
        } catch (err) {
          window.showAlert(err.message || "Gagal memuat gambar", "error");
        }
      });
    }
    if (attachClear) {
      attachClear.addEventListener("click", clearAttachment);
    }

    document.querySelectorAll("#ai-quick-prompts .choice-pill").forEach(function (chip) {
      chip.addEventListener("click", function () {
        var promptText = chip.dataset.prompt || "";
        if (chip.dataset.prefill === "1" && inputEl) {
          inputEl.value = promptText;
          inputEl.focus();
        } else {
          sendMessage(promptText);
        }
      });
    });

    if (composerForm) {
      composerForm.addEventListener("submit", function (ev) {
        ev.preventDefault();
        var val = inputEl ? inputEl.value : "";
        if (inputEl) inputEl.value = "";
        sendMessage(val);
      });
    }
    if (inputEl) {
      inputEl.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" && !ev.shiftKey) {
          ev.preventDefault();
          var val = inputEl.value;
          inputEl.value = "";
          sendMessage(val);
        }
      });
    }
  }

  /* ------------------------------------------------ /chats Page Enhancer */
  function initChatsPage() {
    var transcript = document.getElementById("chats-transcript");
    var sessionList = document.getElementById("chats-session-list");
    if (!transcript && !sessionList) return;

    var titles = loadJson(TITLES_KEY, {});
    document.querySelectorAll("[data-session-title-id]").forEach(function (el) {
      var sid = el.dataset.sessionTitleId;
      if (titles[sid]) el.textContent = titles[sid];
    });

    document.querySelectorAll(".chat-page-md[data-raw-content]").forEach(function (el) {
      var parsed = extractThinkAndCatat(el.dataset.rawContent || "");
      renderSafeMarkdown(el, parsed.cleanText || el.dataset.rawContent || "");
    });

    document.querySelectorAll(".chat-rename-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var sid = btn.dataset.sessionId;
        var cur = titles[sid] || "";
        var next = window.prompt("Nama sesi baru:", cur);
        if (next && next.trim()) {
          titles[sid] = next.trim();
          saveJson(TITLES_KEY, titles);
          var titleEl = document.querySelector('[data-session-title-id="' + sid + '"]');
          if (titleEl) titleEl.textContent = titles[sid];
        }
      });
    });

    document.querySelectorAll(".chat-delete-btn").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        if (!window.confirm("Hapus sesi percakapan ini? Perubahan ikut tersinkron ke HP.")) return;
        var sid = btn.dataset.sessionId;
        try {
          var res = await fetch("/api/web-chat/sessions/" + encodeURIComponent(sid), {
            method: "DELETE",
          });
          if (!res.ok) throw new Error("Gagal menghapus sesi");
          window.location.href = "/chats";
        } catch (err) {
          window.showAlert(err.message, "error");
        }
      });
    });

    document.querySelectorAll(".chat-copy-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        if (navigator.clipboard) navigator.clipboard.writeText(btn.dataset.copyText || "");
      });
    });

    var btnContinue = document.getElementById("chats-continue-popup");
    if (btnContinue) {
      btnContinue.addEventListener("click", function () {
        var cfg = getConfig();
        if (!isConfigReady(cfg)) {
          window.location.href = "/settings#ai-bot";
          return;
        }
        openSessionInPopup(btnContinue.dataset.sessionId);
      });
    }

    var btnNewPage = document.getElementById("chats-page-new");
    if (btnNewPage) {
      btnNewPage.addEventListener("click", function () {
        var cfg = getConfig();
        if (!isConfigReady(cfg)) {
          window.location.href = "/settings#ai-bot";
          return;
        }
        activeSessionId = uuid4();
        activeMessages = [];
        openPopup();
      });
    }
  }

  initSettingsAiBot();
  initPopup();
  initChatsPage();
})();
