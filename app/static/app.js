/* Interaksi UI inti: tema dual-solid, adaptasi warna, SmoothAreaChart, dialog & OCR. */

(function () {
  "use strict";

  /* --------------------------------------------------------------- Tema */
  var THEME_KEY = "catat_theme_mode";

  function resolveIsDark(mode) {
    var prefersDark =
      window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    return mode === "dark" || (mode === "system" && prefersDark);
  }

  window.catatIsDark = function () {
    return document.documentElement.getAttribute("data-theme") === "dark";
  };

  function adaptAccentForTheme(hex, isDark) {
    if (!isDark || !/^#[0-9a-f]{6}$/i.test(hex || "")) return hex;
    var r = parseInt(hex.slice(1, 3), 16) / 255;
    var g = parseInt(hex.slice(3, 5), 16) / 255;
    var b = parseInt(hex.slice(5, 7), 16) / 255;
    var max = Math.max(r, g, b);
    var min = Math.min(r, g, b);
    var h = 0;
    var s = 0;
    var l = (max + min) / 2;
    if (max !== min) {
      var d = max - min;
      s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
      h =
        max === r
          ? (g - b) / d + (g < b ? 6 : 0)
          : max === g
          ? (b - r) / d + 2
          : (r - g) / d + 4;
      h /= 6;
    }
    if (s > 0.05) s = Math.min(0.58, Math.max(0.32, s));
    l = Math.min(0.72, Math.max(0.56, l));
    var hue2rgb = function (p, q, t) {
      if (t < 0) t += 1;
      if (t > 1) t -= 1;
      if (t < 1 / 6) return p + (q - p) * 6 * t;
      if (t < 1 / 2) return q;
      if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6;
      return p;
    };
    var q = l < 0.5 ? l * (1 + s) : l + s - l * s;
    var p = 2 * l - q;
    var toHex = function (x) {
      return Math.round(x * 255)
        .toString(16)
        .padStart(2, "0");
    };
    return (
      "#" +
      toHex(hue2rgb(p, q, h + 1 / 3)) +
      toHex(hue2rgb(p, q, h)) +
      toHex(hue2rgb(p, q, h - 1 / 3))
    );
  }
  window.adaptAccentForTheme = adaptAccentForTheme;

  window.applyThemeAccents = function () {
    var dark = window.catatIsDark();
    document.querySelectorAll("[data-accent-hex]").forEach(function (el) {
      var orig = el.dataset.accentHex;
      if (!orig) return;
      var adapted = adaptAccentForTheme(orig, dark);
      var prop = el.dataset.accentProp || "background";
      if (prop === "stroke") {
        el.setAttribute("stroke", adapted);
      } else if (prop === "color") {
        el.style.color = adapted;
      } else {
        el.style.backgroundColor = adapted;
      }
    });
  };

  function syncThemeControls(mode, isDark) {
    document.querySelectorAll("[data-theme-choice]").forEach(function (btn) {
      btn.classList.toggle("active", btn.dataset.themeChoice === mode);
    });
    var label = isDark ? "Mode Terang" : "Mode Gelap";
    var sideBtn = document.getElementById("sidebar-theme-toggle");
    var headBtn = document.getElementById("header-theme-toggle");
    if (sideBtn) sideBtn.textContent = label;
    if (headBtn) headBtn.textContent = label;
  }

  function applyThemeMode(mode) {
    var valid = mode === "dark" || mode === "system" ? mode : "light";
    var isDark = resolveIsDark(valid);
    if (isDark) {
      document.documentElement.setAttribute("data-theme", "dark");
    } else {
      document.documentElement.removeAttribute("data-theme");
    }
    var meta = document.getElementById("meta-theme-color");
    if (meta) meta.content = isDark ? "#131714" : "#f5f2eb";
    syncThemeControls(valid, isDark);
    window.applyThemeAccents();
  }

  window.catatSetTheme = function (mode) {
    var valid = mode === "dark" || mode === "system" ? mode : "light";
    localStorage.setItem(THEME_KEY, valid);
    applyThemeMode(valid);
  };

  window.catatToggleTheme = function () {
    window.catatSetTheme(window.catatIsDark() ? "light" : "dark");
  };

  applyThemeMode(localStorage.getItem(THEME_KEY) || "light");

  if (window.matchMedia) {
    var mq = window.matchMedia("(prefers-color-scheme: dark)");
    var onMqChange = function () {
      if ((localStorage.getItem(THEME_KEY) || "light") === "system") {
        applyThemeMode("system");
      }
    };
    if (mq.addEventListener) mq.addEventListener("change", onMqChange);
    else if (mq.addListener) mq.addListener(onMqChange);
  }

  /* ----------------------------------------------------- Alert & Confirm */
  window.showAlert = function (message, type) {
    var modal = document.getElementById("alert-modal");
    var icon = document.getElementById("alert-icon");
    var title = document.getElementById("alert-title");
    var msg = document.getElementById("alert-message");
    if (modal && icon && title && msg) {
      var config = {
        success: { icon: "✅", title: "Berhasil" },
        error: { icon: "❌", title: "Error" },
        warning: { icon: "⚠️", title: "Perhatian" },
        info: { icon: "ℹ️", title: "Info" },
      };
      var c = config[type] || config.info;
      icon.textContent = c.icon;
      title.textContent = c.title;
      msg.textContent = message;
      modal.style.display = "flex";
      return;
    }
    var alertDialog = document.getElementById("alert-dialog");
    var alertContent = document.getElementById("alert-content");
    if (alertDialog && alertContent) {
      alertContent.textContent = message;
      alertDialog.showModal();
    }
  };

  window.closeAlert = function () {
    var modal = document.getElementById("alert-modal");
    if (modal) modal.style.display = "none";
  };

  window.closeAlertDialog = function () {
    var alertDialog = document.getElementById("alert-dialog");
    if (alertDialog) alertDialog.close();
  };

  var confirmDialog = document.getElementById("confirm-dialog");
  var confirmContent = document.getElementById("confirm-content");
  var confirmResolve = null;

  window.closeConfirm = function (answer) {
    if (confirmDialog) confirmDialog.close();
    if (confirmResolve) {
      var resolve = confirmResolve;
      confirmResolve = null;
      resolve(answer);
    }
  };

  window.requestConfirm = function (form, message) {
    if (!confirmDialog || !confirmContent) return true;
    confirmContent.textContent = message;
    confirmDialog.showModal();
    confirmResolve = function (answer) {
      if (answer) form.submit();
    };
    return false;
  };

  /* -------------------------------------------------- Live Sync Status */
  function checkLiveSync() {
    var pill = document.getElementById("live-sync-pill");
    var txt = document.getElementById("live-sync-text");
    if (!pill || !txt) return;
    fetch("/health", { cache: "no-store" })
      .then(function (r) {
        if (!r.ok) throw new Error("offline");
        pill.classList.remove("is-error");
        txt.textContent = "Live · Sinkronisasi aktif";
      })
      .catch(function () {
        pill.classList.add("is-error");
        txt.textContent = "Terputus · Cek koneksi server";
      });
  }
  checkLiveSync();
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) checkLiveSync();
  });

  /* ------------------------------------------------- SmoothAreaChart SVG */
  function formatCompactIdr(val) {
    var n = Math.round(Number(val) || 0);
    var abs = Math.abs(n);
    var sign = n < 0 ? "-" : "";
    if (abs >= 1000000000) return sign + (abs / 1000000000).toFixed(1).replace(".", ",") + " M";
    if (abs >= 1000000) return sign + (abs / 1000000).toFixed(1).replace(".", ",") + " jt";
    if (abs >= 1000) return sign + Math.round(abs / 1000) + " rb";
    return sign + abs;
  }

  function formatFullIdr(val) {
    var n = Math.round(Number(val) || 0);
    var sign = n < 0 ? "-" : "";
    return sign + "Rp " + Math.abs(n).toLocaleString("id-ID");
  }

  function monotonePath(pts) {
    if (!pts.length) return "";
    if (pts.length === 1) return "M " + pts[0].x.toFixed(2) + " " + pts[0].y.toFixed(2);
    var n = pts.length;
    var dx = [];
    var dy = [];
    var m = [];
    for (var i = 0; i < n - 1; i++) {
      dx[i] = pts[i + 1].x - pts[i].x || 1;
      dy[i] = pts[i + 1].y - pts[i].y;
      m[i] = dy[i] / dx[i];
    }
    var t = [];
    t[0] = m[0];
    t[n - 1] = m[n - 2];
    for (var j = 1; j < n - 1; j++) {
      if (m[j - 1] * m[j] <= 0) {
        t[j] = 0;
      } else {
        t[j] = (m[j - 1] + m[j]) / 2;
      }
    }
    for (var k = 0; k < n - 1; k++) {
      if (m[k] === 0) {
        t[k] = 0;
        t[k + 1] = 0;
      } else {
        var a = t[k] / m[k];
        var b = t[k + 1] / m[k];
        var s = a * a + b * b;
        if (s > 9) {
          var tau = 3 / Math.sqrt(s);
          t[k] = tau * a * m[k];
          t[k + 1] = tau * b * m[k];
        }
      }
    }
    var d = "M " + pts[0].x.toFixed(2) + " " + pts[0].y.toFixed(2);
    for (var idx = 0; idx < n - 1; idx++) {
      var h = dx[idx];
      var cp1x = pts[idx].x + h / 3;
      var cp1y = pts[idx].y + (t[idx] * h) / 3;
      var cp2x = pts[idx + 1].x - h / 3;
      var cp2y = pts[idx + 1].y - (t[idx + 1] * h) / 3;
      d +=
        " C " +
        cp1x.toFixed(2) +
        " " +
        cp1y.toFixed(2) +
        ", " +
        cp2x.toFixed(2) +
        " " +
        cp2y.toFixed(2) +
        ", " +
        pts[idx + 1].x.toFixed(2) +
        " " +
        pts[idx + 1].y.toFixed(2);
    }
    return d;
  }

  function initDashboardChart() {
    var dataEl = document.getElementById("dash-chart-data");
    var svg = document.getElementById("smooth-area-svg");
    if (!dataEl || !svg) return;

    var chartData = JSON.parse(dataEl.textContent || "{}");
    var currentMode = "daily";
    var subtitleEl = document.getElementById("area-chart-subtitle");
    var legendPriEl = document.getElementById("chart-legend-primary");
    var legendCompEl = document.getElementById("chart-legend-comp");
    var tooltipEl = document.getElementById("area-chart-tooltip");
    var modeBtns = Array.prototype.slice.call(document.querySelectorAll("[data-chart-mode]"));

    var svgNS = "http://www.w3.org/2000/svg";
    function el(tag, attrs, text) {
      var node = document.createElementNS(svgNS, tag);
      for (var k in attrs) {
        if (Object.prototype.hasOwnProperty.call(attrs, k)) {
          node.setAttribute(k, String(attrs[k]));
        }
      }
      if (text !== undefined) node.textContent = String(text);
      return node;
    }

    function renderMode(modeKey) {
      currentMode = modeKey;
      var series = chartData[modeKey];
      if (!series) return;

      modeBtns.forEach(function (b) {
        b.classList.toggle("active", b.dataset.chartMode === modeKey);
      });
      if (subtitleEl) subtitleEl.textContent = series.summary || "";
      if (legendPriEl) legendPriEl.textContent = series.title_primary || "";
      if (legendCompEl) legendCompEl.textContent = series.title_comp || "";

      var points = series.points || [];
      while (svg.firstChild) svg.removeChild(svg.firstChild);

      var W = 640;
      var H = 220;
      var padL = 56;
      var padR = 16;
      var padT = 16;
      var padB = 30;
      var plotW = W - padL - padR;
      var plotH = H - padT - padB;
      var baseY = padT + plotH;

      var defs = el("defs", {});
      var grad = el("linearGradient", { id: "catatAreaGrad", x1: "0", y1: "0", x2: "0", y2: "1" });
      grad.appendChild(el("stop", { offset: "0%", "stop-color": "var(--chart-fill)" }));
      grad.appendChild(el("stop", { offset: "100%", "stop-color": "var(--surface)", "stop-opacity": "0" }));
      defs.appendChild(grad);
      svg.appendChild(defs);

      var maxVal = 1000;
      points.forEach(function (p) {
        if (p.primary > maxVal) maxVal = p.primary;
        if (p.comparison > maxVal) maxVal = p.comparison;
      });
      maxVal = Math.ceil((maxVal * 1.12) / 1000) * 1000 || 1000;

      // Gridlines (4 levels)
      for (var g = 0; g <= 3; g++) {
        var frac = g / 3;
        var gy = baseY - frac * plotH;
        svg.appendChild(
          el("line", {
            x1: padL,
            y1: gy.toFixed(1),
            x2: W - padR,
            y2: gy.toFixed(1),
            stroke: "var(--border)",
            "stroke-width": "1",
          })
        );
        svg.appendChild(
          el(
            "text",
            {
              x: padL - 8,
              y: (gy + 4).toFixed(1),
              "text-anchor": "end",
              fill: "var(--muted)",
              "font-size": "10.5",
              "font-family": "JetBrains Mono, monospace",
            },
            formatCompactIdr(Math.round(frac * maxVal))
          )
        );
      }

      if (!points.length) return;

      var n = points.length;
      var priPts = [];
      var compPts = [];
      for (var i = 0; i < n; i++) {
        var x = n === 1 ? padL + plotW / 2 : padL + (i / (n - 1)) * plotW;
        var yPri = baseY - (points[i].primary / maxVal) * plotH;
        var yComp = baseY - (points[i].comparison / maxVal) * plotH;
        priPts.push({ x: x, y: Math.min(baseY, Math.max(padT, yPri)) });
        compPts.push({ x: x, y: Math.min(baseY, Math.max(padT, yComp)) });
      }

      var priD = monotonePath(priPts);
      var compD = monotonePath(compPts);
      var areaD =
        priD +
        " L " +
        priPts[n - 1].x.toFixed(2) +
        " " +
        baseY.toFixed(2) +
        " L " +
        priPts[0].x.toFixed(2) +
        " " +
        baseY.toFixed(2) +
        " Z";

      svg.appendChild(el("path", { d: areaD, fill: "url(#catatAreaGrad)" }));
      svg.appendChild(
        el("path", {
          d: compD,
          fill: "none",
          stroke: "var(--complementary)",
          "stroke-width": "1.8",
          "stroke-dasharray": "6 5",
          "stroke-linecap": "round",
        })
      );
      svg.appendChild(
        el("path", {
          d: priD,
          fill: "none",
          stroke: "var(--primary)",
          "stroke-width": "2.5",
          "stroke-linecap": "round",
        })
      );

      // Sumbu X maksimal 5 label merata
      var labelIndices = [];
      if (n <= 5) {
        for (var li = 0; li < n; li++) labelIndices.push(li);
      } else {
        for (var s = 0; s < 5; s++) {
          var idx = Math.round((s * (n - 1)) / 4);
          if (labelIndices.indexOf(idx) === -1) labelIndices.push(idx);
        }
      }
      labelIndices.forEach(function (idx) {
        svg.appendChild(
          el(
            "text",
            {
              x: priPts[idx].x.toFixed(1),
              y: H - 8,
              "text-anchor": "middle",
              fill: "var(--muted)",
              "font-size": "11",
            },
            points[idx].label
          )
        );
      });

      // Elemen interaktif scrub
      var guideLine = el("line", {
        x1: 0,
        y1: padT,
        x2: 0,
        y2: baseY,
        stroke: "var(--muted)",
        "stroke-width": "1",
        "stroke-dasharray": "3 3",
        visibility: "hidden",
      });
      var dotComp = el("circle", {
        r: "4",
        fill: "var(--surface)",
        stroke: "var(--complementary)",
        "stroke-width": "2",
        visibility: "hidden",
      });
      var dotPri = el("circle", {
        r: "5",
        fill: "var(--primary)",
        stroke: "var(--surface)",
        "stroke-width": "2",
        visibility: "hidden",
      });
      svg.appendChild(guideLine);
      svg.appendChild(dotComp);
      svg.appendChild(dotPri);

      function setHover(idx) {
        var pt = points[idx];
        var pp = priPts[idx];
        var cp = compPts[idx];
        guideLine.setAttribute("x1", pp.x.toFixed(1));
        guideLine.setAttribute("x2", pp.x.toFixed(1));
        guideLine.setAttribute("visibility", "visible");
        dotPri.setAttribute("cx", pp.x.toFixed(1));
        dotPri.setAttribute("cy", pp.y.toFixed(1));
        dotPri.setAttribute("visibility", "visible");
        dotComp.setAttribute("cx", cp.x.toFixed(1));
        dotComp.setAttribute("cy", cp.y.toFixed(1));
        dotComp.setAttribute("visibility", "visible");

        if (tooltipEl) {
          tooltipEl.textContent = "";
          var strong = document.createElement("strong");
          strong.textContent = pt.detail;
          var spanPri = document.createElement("span");
          spanPri.textContent = series.title_primary + ": " + formatFullIdr(pt.primary);
          var spanComp = document.createElement("span");
          spanComp.style.color = "var(--muted)";
          spanComp.textContent = series.title_comp + ": " + formatFullIdr(pt.comparison);
          tooltipEl.appendChild(strong);
          tooltipEl.appendChild(spanPri);
          tooltipEl.appendChild(spanComp);
        }
      }

      function clearHover() {
        guideLine.setAttribute("visibility", "hidden");
        dotPri.setAttribute("visibility", "hidden");
        dotComp.setAttribute("visibility", "hidden");
        if (tooltipEl) {
          var lastPt = points[n - 1];
          tooltipEl.textContent = "";
          var strong = document.createElement("strong");
          strong.textContent = lastPt.detail;
          var spanPri = document.createElement("span");
          spanPri.textContent = series.title_primary + ": " + formatFullIdr(lastPt.primary);
          var spanComp = document.createElement("span");
          spanComp.style.color = "var(--muted)";
          spanComp.textContent = series.title_comp + ": " + formatFullIdr(lastPt.comparison);
          tooltipEl.appendChild(strong);
          tooltipEl.appendChild(spanPri);
          tooltipEl.appendChild(spanComp);
        }
      }

      clearHover();

      svg.onpointermove = function (ev) {
        var rect = svg.getBoundingClientRect();
        if (!rect.width) return;
        var svgX = ((ev.clientX - rect.left) / rect.width) * W;
        var best = 0;
        var bestDist = Infinity;
        for (var j = 0; j < n; j++) {
          var dist = Math.abs(priPts[j].x - svgX);
          if (dist < bestDist) {
            bestDist = dist;
            best = j;
          }
        }
        setHover(best);
      };
      svg.onpointerdown = svg.onpointermove;
      svg.onpointerleave = clearHover;
    }

    modeBtns.forEach(function (btn) {
      btn.addEventListener("click", function () {
        renderMode(btn.dataset.chartMode);
      });
    });

    renderMode(currentMode);
  }
  initDashboardChart();

  /* -------------------------------------------- Transaksi & OCR Dialogs */
  var dialog = document.getElementById("tx-dialog");
  var pickerDialog = document.getElementById("picker-dialog");

  window.openPicker = function () {
    if (pickerDialog) pickerDialog.showModal();
  };

  window.closePicker = function () {
    if (pickerDialog) pickerDialog.close();
  };

  var form = document.getElementById("tx-form");
  var title = document.getElementById("tx-dialog-title");
  var kindSelect = document.getElementById("tx-kind");
  var transferGroup = document.getElementById("transfer-group");

  function applyKind(kind) {
    if (transferGroup) transferGroup.hidden = kind !== "transfer";
  }

  if (kindSelect) {
    kindSelect.addEventListener("change", function () {
      applyKind(this.value);
    });
  }

  window.openTxCreate = function () {
    if (!form || !dialog) return;
    form.reset();
    form.action = "/transactions/create";
    title.textContent = "Transaksi baru";
    form.elements["occurred_at"].value = form.dataset.defaultOccurred;
    form.elements["kind"].value = "expense";
    applyKind("expense");
    dialog.showModal();
    form.elements["amount"].focus();
  };

  window.openTxEdit = function (button) {
    if (!form || !dialog) return;
    var data = JSON.parse(button.dataset.tx);
    form.action = "/transactions/" + data.id + "/update";
    title.textContent = "Ubah transaksi";
    form.elements["kind"].value = data.kind;
    form.elements["amount"].value = data.amount;
    form.elements["account_id"].value = String(data.account_id);
    form.elements["to_account_id"].value =
      data.kind === "transfer" && data.to_account_id != null ? String(data.to_account_id) : "";
    form.elements["merchant"].value = data.merchant;
    form.elements["note"].value = data.note;
    form.elements["occurred_at"].value = data.occurred_at;
    form.elements["category_id"].value = data.category_id == null ? "" : String(data.category_id);
    applyKind(data.kind);
    dialog.showModal();
  };

  window.closeTxDialog = function () {
    if (dialog) dialog.close();
  };

  var uploadPreviewDialog = document.getElementById("upload-preview-dialog");
  var saveUploadBtn = document.getElementById("save-upload-btn");

  window.openUpload = function () {
    if (!uploadPreviewDialog) return;
    getFileInput().click();
  };

  window.closeUploadPreview = function () {
    if (uploadPreviewDialog) uploadPreviewDialog.close();
    var loading = document.getElementById("upload-loading");
    if (loading) loading.style.display = "none";
  };

  var fileInput = null;
  function getFileInput() {
    if (!fileInput) {
      fileInput = document.createElement("input");
      fileInput.type = "file";
      fileInput.id = "file-input";
      fileInput.accept = "image/*";
      fileInput.style.display = "none";
      fileInput.addEventListener("change", handleFileSelect);
      document.body.appendChild(fileInput);
    }
    return fileInput;
  }

  function handleFileSelect(event) {
    var file = event.target.files[0];
    if (!file) return;

    var reader = new FileReader();
    reader.onload = function (e) {
      document.getElementById("preview-image").src = e.target.result;
      document.getElementById("preview-text").textContent = "";
      document.getElementById("preview-amount").value = "";
      document.getElementById("preview-merchant").value = "";
      document.getElementById("preview-date").value = "";
      document.getElementById("preview-category").selectedIndex = 0;
      document.getElementById("preview-account").selectedIndex = 0;

      var loading = document.getElementById("upload-loading");
      if (loading) loading.style.display = "flex";
      uploadPreviewDialog.showModal();

      var formData = new FormData();
      formData.append("file", file);

      fetch("/ocr", { method: "POST", body: formData })
        .then(function (res) {
          if (!res.ok) {
            return res
              .json()
              .then(function (errData) {
                throw new Error(errData.error || "OCR failed");
              })
              .catch(function () {
                throw new Error("OCR failed (HTTP " + res.status + ")");
              });
          }
          return res.json();
        })
        .then(function (data) {
          document.getElementById("preview-amount").value = data.amount ? String(data.amount) : "";
          document.getElementById("preview-merchant").value = data.merchant || "";
          document.getElementById("preview-date").value = data.occurred_at
            ? data.occurred_at.slice(0, 16)
            : "";
          var previewKind = document.getElementById("preview-kind");
          if (previewKind) previewKind.value = data.kind || "expense";
          document.getElementById("preview-text").textContent = data.text || "";
          if (data.category_id) {
            document.getElementById("preview-category").value = data.category_id;
          }
          if (data.account_id) {
            document.getElementById("preview-account").value = String(data.account_id);
          }
          if (loading) loading.style.display = "none";
        })
        .catch(function (err) {
          if (loading) loading.style.display = "none";
          document.getElementById("preview-text").textContent = "OCR gagal: " + err.message;
        });
    };
    reader.readAsDataURL(file);
  }

  if (saveUploadBtn) {
    saveUploadBtn.addEventListener("click", function () {
      var validated = validatePreviewForm();
      if (!validated) return;
      if (!form) {
        window.showAlert("Form transaksi tidak ditemukan", "error");
        return;
      }
      form.reset();
      form.action = "/transactions/create";
      form.elements["amount"].value = validated.amount;
      form.elements["merchant"].value = validated.merchant;
      form.elements["occurred_at"].value = validated.occurred_at;
      form.elements["category_id"].value = validated.category_id;
      form.elements["account_id"].value = validated.account_id;
      form.elements["kind"].value = validated.kind || "expense";
      form.elements["to_account_id"].value = validated.to_account_id || "";
      closeUploadPreview();
      dialog.showModal();
      form.elements["note"].focus();
    });
  }

  function validatePreviewForm() {
    var errors = [];
    var amount = document.getElementById("preview-amount").value;
    var merchant = document.getElementById("preview-merchant").value;
    var occurred_at = document.getElementById("preview-date").value;
    var category_id = document.getElementById("preview-category").value;
    var account_id = document.getElementById("preview-account").value;
    var kindControl = document.getElementById("preview-kind");

    if (!amount || isNaN(amount) || parseFloat(amount) <= 0) errors.push("Nominal harus > 0");
    if (!merchant || merchant.trim().length === 0) errors.push("Nama merchant/warung wajib diisi");
    if (!occurred_at) errors.push("Tanggal transaksi wajib diisi");
    if (!category_id || category_id === "0") errors.push("Kategori wajib dipilih");
    if (!account_id || account_id === "0") errors.push("Dompet sumber wajib dipilih");

    if (errors.length > 0) {
      window.showAlert(errors.join("\n"), "warning");
      return null;
    }
    return {
      amount: parseFloat(amount),
      merchant: merchant.trim(),
      occurred_at: occurred_at,
      category_id: parseInt(category_id, 10),
      account_id: parseInt(account_id, 10),
      kind: kindControl ? kindControl.value : "expense",
      to_account_id: null,
    };
  }

  /* --------------------------------------------------------- Bulk Delete */
  var bulkDeleteBtn = document.getElementById("bulk-delete");
  var checkAll = document.getElementById("check-all");
  var bulkCount = document.getElementById("bulk-count");
  var selectBoxes = Array.prototype.slice.call(document.querySelectorAll(".tx-select"));

  function checkedCount() {
    return selectBoxes.filter(function (cb) {
      return cb.checked;
    }).length;
  }

  function updateBulkDelete() {
    var checked = checkedCount();
    if (bulkDeleteBtn) {
      bulkDeleteBtn.disabled = checked === 0;
      bulkDeleteBtn.textContent = checked > 0 ? "Hapus " + checked + " Terpilih" : "Hapus Terpilih";
    }
    if (bulkCount) bulkCount.textContent = checked + " dipilih";
    if (checkAll) {
      checkAll.checked = checked > 0 && checked === selectBoxes.length;
      checkAll.indeterminate = checked > 0 && checked < selectBoxes.length;
    }
  }

  window.confirmBulkDelete = function () {
    var checked = checkedCount();
    var bulkForm = document.getElementById("bulk-form");
    if (checked === 0 || !bulkForm) return false;
    return window.requestConfirm(bulkForm, "Hapus " + checked + " transaksi terpilih?");
  };

  if (checkAll) {
    checkAll.addEventListener("change", function () {
      selectBoxes.forEach(function (cb) {
        cb.checked = checkAll.checked;
      });
      updateBulkDelete();
    });
  }

  selectBoxes.forEach(function (cb) {
    cb.addEventListener("change", updateBulkDelete);
  });

  updateBulkDelete();
})();
