(function () {
  "use strict";

  var THEME_KEY = "opc_theme";

  function applyTheme(theme) {
    var normalized = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = normalized;
    try {
      localStorage.setItem(THEME_KEY, normalized);
    } catch (_err) {
      /* ignore storage errors in restricted contexts */
    }
    var btn = document.querySelector("[data-theme-toggle]");
    if (btn) {
      var isDark = normalized === "dark";
      btn.setAttribute("aria-pressed", isDark ? "true" : "false");
      btn.setAttribute("aria-label", isDark ? "Zum Light Mode wechseln" : "Zum Dark Mode wechseln");
      var label = btn.querySelector("[data-theme-label]");
      if (label) {
        label.textContent = isDark ? "Light Mode" : "Dark Mode";
      }
    }
  }

  function initTheme() {
    var saved = "light";
    try {
      if (localStorage.getItem(THEME_KEY) === "dark") {
        saved = "dark";
      }
    } catch (_err) {
      saved = "light";
    }
    applyTheme(saved);
    var btn = document.querySelector("[data-theme-toggle]");
    if (btn) {
      btn.addEventListener("click", function () {
        var next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
        applyTheme(next);
      });
    }
  }

  function initMobileSidebar() {
    var sidebar = document.querySelector(".ds-sidebar");
    var menuBtn = document.querySelector("[data-menu-toggle]");
    var closeBtn = document.querySelector("[data-menu-close]");
    if (!sidebar || !menuBtn) {
      return;
    }

    function setOpen(open) {
      sidebar.dataset.open = open ? "true" : "false";
      menuBtn.setAttribute("aria-expanded", open ? "true" : "false");
      if (!open) {
        menuBtn.focus();
      } else if (closeBtn) {
        closeBtn.focus();
      }
    }

    menuBtn.addEventListener("click", function () {
      var isOpen = sidebar.dataset.open === "true";
      setOpen(!isOpen);
    });

    if (closeBtn) {
      closeBtn.addEventListener("click", function () {
        setOpen(false);
      });
    }

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && sidebar.dataset.open === "true") {
        setOpen(false);
      }
    });
  }

  function initDialogs() {
    var lastTrigger = null;
    document.querySelectorAll("[data-open-dialog]").forEach(function (trigger) {
      trigger.addEventListener("click", function () {
        var id = trigger.getAttribute("data-open-dialog");
        var dialog = id ? document.getElementById(id) : null;
        if (dialog && typeof dialog.showModal === "function") {
          lastTrigger = trigger;
          dialog.showModal();
        }
      });
    });

    document.querySelectorAll("dialog.ds-dialog").forEach(function (dialog) {
      dialog.addEventListener("close", function () {
        if (lastTrigger && typeof lastTrigger.focus === "function") {
          lastTrigger.focus();
          lastTrigger = null;
        }
      });
      dialog.querySelectorAll("[data-close-dialog]").forEach(function (cancelBtn) {
        cancelBtn.addEventListener("click", function () {
          dialog.close();
        });
      });
    });
  }

  function showToast(message) {
    var region = document.getElementById("ds-toast-region");
    if (!region || !message) {
      return;
    }
    var item = document.createElement("div");
    item.className = "opc-toast";
    item.textContent = message;
    region.appendChild(item);
    window.setTimeout(function () {
      item.remove();
    }, 5000);
  }

  function initSSE() {
    var sseUrl = document.body.getAttribute("data-sse-url");
    if (!sseUrl || typeof window.EventSource !== "function") {
      return;
    }
    var source = new window.EventSource(sseUrl);
    function onTaskEvent(ev) {
      try {
        var payload = JSON.parse(ev.data || "{}");
        if (payload.event === "task_unlocked") {
          showToast("Aufgabe " + (payload.task_id || "") + " wurde freigeschaltet.");
          window.setTimeout(function () {
            window.location.reload();
          }, 350);
        } else if (payload.event === "task_locked") {
          showToast("Aufgabe " + (payload.task_id || "") + " wurde gesperrt.");
          window.setTimeout(function () {
            window.location.reload();
          }, 350);
        } else if (payload.event === "announcement" && payload.message) {
          showToast(payload.message);
        }
      } catch (_err) {
        /* ignore malformed SSE payload */
      }
    }
    source.addEventListener("task_unlocked", onTaskEvent);
    source.addEventListener("task_locked", onTaskEvent);
    source.addEventListener("announcement", onTaskEvent);
    function onResetEvent(ev) {
      try {
        var payload = JSON.parse(ev.data || "{}");
        if (payload.message) {
          showToast(payload.message);
        }
        window.setTimeout(function () {
          window.location.reload();
        }, 450);
      } catch (_err) {
        /* ignore malformed SSE payload */
      }
    }
    source.addEventListener("project_reset_updated", onResetEvent);
    source.addEventListener("project_reset_completed", onResetEvent);
    source.addEventListener("poll_opened", function (ev) {
      try {
        var payload = JSON.parse(ev.data || "{}");
        showToast(payload.message || "Eine neue Umfrage ist geöffnet.");
      } catch (_err) {
        /* ignore malformed SSE payload */
      }
    });
  }

  function initPollTypeFields() {
    var select = document.querySelector("[data-poll-type-select]");
    if (!select) {
      return;
    }
    function update() {
      document.querySelectorAll("[data-poll-fields]").forEach(function (block) {
        var types = (block.getAttribute("data-poll-fields") || "").split(" ");
        block.hidden = types.indexOf(select.value) === -1;
      });
    }
    select.addEventListener("change", update);
    update();
  }

  function initConfirmForms() {
    var dialog = document.getElementById("ds-confirm-dialog");
    if (!dialog || typeof dialog.showModal !== "function") {
      return;
    }
    var pending = null;
    var text = document.getElementById("ds-confirm-text");
    document.addEventListener("submit", function (event) {
      var form = event.target;
      if (!form || !form.getAttribute || !form.getAttribute("data-confirm")) {
        return;
      }
      event.preventDefault();
      pending = form;
      if (text) {
        text.textContent = form.getAttribute("data-confirm");
      }
      dialog.showModal();
    });
    var cancel = dialog.querySelector("[data-confirm-cancel]");
    var ok = dialog.querySelector("[data-confirm-ok]");
    if (cancel) {
      cancel.addEventListener("click", function () {
        pending = null;
        dialog.close();
      });
    }
    if (ok) {
      ok.addEventListener("click", function () {
        var form = pending;
        pending = null;
        dialog.close();
        if (form) {
          form.removeAttribute("data-confirm");
          form.submit();
        }
      });
    }
  }

  function initPresentKeys() {
    if (document.body.getAttribute("data-present") !== "true") {
      return;
    }
    document.addEventListener("keydown", function (event) {
      var tag = (event.target && event.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || event.altKey || event.ctrlKey) {
        return;
      }
      var selector = null;
      if (event.key === "ArrowRight") {
        selector = "[data-present-next]";
      } else if (event.key === "ArrowLeft") {
        selector = "[data-present-prev]";
      } else if (event.key === "Escape") {
        selector = "[data-present-exit]";
      }
      var target = selector ? document.querySelector(selector) : null;
      if (target) {
        event.preventDefault();
        target.click();
      }
    });
  }

  function initPollForms() {
    var refreshPending = false;
    document.addEventListener("input", function (event) {
      var form = event.target && event.target.closest ? event.target.closest("[data-poll-answer-form]") : null;
      if (form) {
        form.setAttribute("data-dirty", "1");
      }
    });
    document.body.addEventListener("htmx:beforeSwap", function (event) {
      var target = event.detail && event.detail.target;
      if (target && target.id === "poll-list" && target.querySelector("[data-dirty='1']")) {
        event.detail.shouldSwap = false;
        refreshPending = true;
        showToast("Die Umfragen wurden geändert. Die Liste wird nach dem Absenden aktualisiert.");
      }
    });
    document.body.addEventListener("poll-answered", function () {
      if (refreshPending && window.htmx) {
        refreshPending = false;
        window.setTimeout(function () {
          window.htmx.trigger("#poll-list", "refresh");
        }, 50);
      }
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    initTheme();
    initMobileSidebar();
    initDialogs();
    initSSE();
    initPollTypeFields();
    initConfirmForms();
    initPresentKeys();
    initPollForms();
  });
})();
