window.PreservarrUtils = window.PreservarrUtils || {};

(function (utils) {
  "use strict";

  utils.formatBytes = function (value, emptyLabel) {
    const size = Number(value || 0);
    if (!size) return emptyLabel === undefined ? "0 B" : emptyLabel;
    const units = ["B", "KB", "MB", "GB", "TB"];
    let index = 0;
    let amount = size;
    while (amount >= 1024 && index < units.length - 1) {
      amount /= 1024;
      index += 1;
    }
    return amount.toFixed(index === 0 ? 0 : 1) + " " + units[index];
  };

  utils.createCell = function (text, options) {
    const settings = options || {};
    const td = document.createElement("td");
    if (settings.className) td.className = settings.className;
    td.textContent =
      text === undefined || text === null || text === ""
        ? settings.fallback || ""
        : text;
    return td;
  };

  utils.syncSelection = function (options) {
    const selected = options.selected;
    if (options.bar) options.bar.hidden = selected.size === 0;
    if (options.countLabel) {
      options.countLabel.textContent = String(selected.size);
    }
    const boxes = options.boxes || [];
    if (options.selectAll) {
      options.selectAll.checked =
        boxes.length > 0 &&
        boxes.every(function (box) {
          return box.checked;
        });
      options.selectAll.indeterminate =
        boxes.some(function (box) {
          return box.checked;
        }) && !options.selectAll.checked;
    }
  };

  utils.fillHiddenIds = function (container, selected) {
    if (!container) return;
    container.replaceChildren();
    selected.forEach(function (id) {
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = "ids";
      input.value = id;
      container.appendChild(input);
    });
  };
})(window.PreservarrUtils);

(function () {
  "use strict";

  window.PreservarrT = function (key) {
    if (typeof window.gettext === "function") return window.gettext(key);
    return key;
  };

  window.PreservarrFormat = function (message, values) {
    if (typeof window.interpolate === "function") {
      return window.interpolate(message, values, true);
    }
    return message;
  };

  window.PreservarrN = function (singular, plural, count) {
    if (typeof window.ngettext === "function") {
      return window.ngettext(singular, plural, count);
    }
    return count === 1 ? singular : plural;
  };

  // Tooltips live outside scrollable tables, so they are never clipped by
  // their parent container. A single fixed element is positioned above the
  // target (or below it when there is no room at the top).
  (function setupFloatingTooltip() {
    const tooltip = document.createElement("div");
    tooltip.className = "floating-tooltip";
    tooltip.setAttribute("role", "tooltip");
    document.body.appendChild(tooltip);
    let current = null;

    function place(target) {
      const text = target.getAttribute("data-tooltip");
      if (!text) return;
      current = target;
      tooltip.textContent = text;
      tooltip.classList.remove("is-visible", "is-below");
      tooltip.style.left = "0px";
      tooltip.style.top = "0px";
      const targetRect = target.getBoundingClientRect();
      const tipRect = tooltip.getBoundingClientRect();
      const margin = 8;
      let left = targetRect.left + targetRect.width / 2;
      left = Math.min(
        Math.max(left, tipRect.width / 2 + margin),
        window.innerWidth - tipRect.width / 2 - margin
      );
      let top = targetRect.top - 6;
      let below = false;
      if (top - tipRect.height < margin) {
        top = targetRect.bottom + 6;
        below = true;
      }
      tooltip.style.left = left + "px";
      tooltip.style.top = top + "px";
      tooltip.classList.toggle("is-below", below);
      tooltip.classList.add("is-visible");
    }

    function hide(target) {
      if (target && current && target !== current) return;
      current = null;
      tooltip.classList.remove("is-visible");
    }

    document.addEventListener("mouseover", function (event) {
      const target = event.target.closest
        ? event.target.closest("[data-tooltip]")
        : null;
      if (target && target !== current) place(target);
    });
    document.addEventListener("mouseout", function (event) {
      const target = event.target.closest
        ? event.target.closest("[data-tooltip]")
        : null;
      if (target && !target.contains(event.relatedTarget)) hide(target);
    });
    document.addEventListener("focusin", function (event) {
      const target = event.target.closest
        ? event.target.closest("[data-tooltip]")
        : null;
      if (target) place(target);
    });
    document.addEventListener("focusout", function (event) {
      const target = event.target.closest
        ? event.target.closest("[data-tooltip]")
        : null;
      if (target) hide(target);
    });
    window.addEventListener("scroll", function () { hide(); }, true);
    window.addEventListener("resize", function () { hide(); });
  })();

  window.PreservarrDisableGameActions = function (gameId, disabled) {
    const actions = document.querySelector(
      '[data-game-actions="' + gameId + '"]'
    );
    if (!actions) return;
    actions.querySelectorAll("button, a").forEach(function (element) {
      element.classList.toggle("is-disabled", disabled);
      if (element.tagName === "BUTTON") {
        element.disabled = disabled;
      } else if (disabled) {
        element.setAttribute("aria-disabled", "true");
      } else {
        element.removeAttribute("aria-disabled");
      }
    });
  };

  const eventStreams = new Set();

  function openStream(entry) {
    if (
      entry.source ||
      document.hidden ||
      typeof EventSource === "undefined"
    ) {
      return;
    }
    const source = new EventSource(entry.url);
    entry.source = source;
    entry.listeners.forEach(function (listener) {
      source.addEventListener(listener[0], listener[1]);
    });
    source.addEventListener("error", function () {
      if (source.readyState === EventSource.CLOSED) {
        source.close();
        if (entry.source === source) entry.source = null;
      }
    });
  }

  function closeStream(entry) {
    if (!entry.source) return;
    entry.source.close();
    entry.source = null;
  }

  function suspendAll() {
    eventStreams.forEach(closeStream);
  }

  function resumeAll() {
    eventStreams.forEach(openStream);
  }

  window.PreservarrEvents = {
    create: function (url) {
      const entry = {
        url: url,
        source: null,
        listeners: [],
      };
      const stream = {
        addEventListener: function (type, handler) {
          entry.listeners.push([type, handler]);
          if (entry.source) entry.source.addEventListener(type, handler);
        },
        close: function () {
          eventStreams.delete(entry);
          closeStream(entry);
        },
      };
      eventStreams.add(entry);
      openStream(entry);
      return stream;
    },
    close: function (stream) {
      if (stream && typeof stream.close === "function") stream.close();
    },
    closeAll: function () {
      eventStreams.forEach(closeStream);
      eventStreams.clear();
    },
  };

  function closeAllEvents() {
    window.PreservarrEvents.closeAll();
  }

  document.addEventListener("visibilitychange", function () {
    if (document.hidden) suspendAll();
    else resumeAll();
  });

  window.addEventListener("pagehide", function (event) {
    if (event.persisted) suspendAll();
    else closeAllEvents();
  });
  window.addEventListener("pageshow", function (event) {
    if (event.persisted) resumeAll();
  });
  window.addEventListener("beforeunload", closeAllEvents);

  // Close immediately when following an internal link. The browser will open
  // the next page's stream; this avoids leaving the previous one open while
  // the new document loads.
  document.addEventListener(
    "click",
    function (event) {
      const link = event.target.closest("a[href]");
      if (!link) return;
      if (link.target && link.target !== "_self") return;
      if (link.hasAttribute("download")) return;
      const url = new URL(link.href, window.location.href);
      if (url.origin === window.location.origin) closeAllEvents();
    },
    true
  );

  const sidebar = document.getElementById("sidebar");
  const backdrop = document.getElementById("sidebar-backdrop");
  const toggle = document.getElementById("menu-toggle");

  function closeSidebar() {
    if (!sidebar) return;
    sidebar.classList.remove("is-open");
    if (backdrop) backdrop.classList.remove("is-visible");
  }

  if (toggle && sidebar) {
    toggle.addEventListener("click", function () {
      sidebar.classList.toggle("is-open");
      if (backdrop) backdrop.classList.toggle("is-visible");
    });
  }

  if (backdrop) {
    backdrop.addEventListener("click", closeSidebar);
  }

  document.querySelectorAll(".nav-link").forEach(function (link) {
    link.addEventListener("click", closeSidebar);
  });

  function setupToast(toast, index) {
    const close = toast.querySelector(".toast-close");
    if (close) {
      close.addEventListener("click", function () {
        toast.remove();
      });
    }
    window.setTimeout(function () {
      toast.classList.add("toast-leaving");
      window.setTimeout(function () {
        toast.remove();
      }, 250);
    }, 6000 + (index || 0) * 500);
  }

  document.querySelectorAll(".toast").forEach(setupToast);

  const notifications = document.querySelector("[data-notifications]");
  if (notifications) {
    const toggle = notifications.querySelector("[data-notifications-toggle]");
    const panel = notifications.querySelector("[data-notifications-panel]");
    const badge = notifications.querySelector("[data-notifications-count]");
    const pollUrl = notifications.getAttribute("data-poll-url");
    const eventsUrl = notifications.getAttribute("data-events-url");
    const csrfToken = notifications.getAttribute("data-csrf-token") || "";
    let latestId = Number(notifications.getAttribute("data-latest-id") || 0);

    function setOpen(open) {
      if (!panel || !toggle) return;
      panel.hidden = !open;
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      notifications.classList.toggle("is-open", open);
    }

    if (toggle && panel) {
      toggle.addEventListener("click", function (event) {
        event.stopPropagation();
        setOpen(panel.hidden);
      });

      document.addEventListener("click", function (event) {
        if (!notifications.contains(event.target)) setOpen(false);
      });

      document.addEventListener("keydown", function (event) {
        if (event.key === "Escape") setOpen(false);
      });
    }

    function updateBadge(count) {
      if (!badge) return;
      badge.textContent = count > 99 ? "99+" : String(count);
      badge.classList.toggle("is-hidden", count === 0);
    }

    function showNotificationToast(notification) {
      const stack = document.getElementById("toast-stack");
      if (!stack) return;
      const toast = document.createElement("div");
      toast.className =
        "toast toast-" + (notification.level || "info");
      const text = document.createElement("span");
      text.textContent = notification.message
        ? notification.title + " — " + notification.message
        : notification.title;
      const close = document.createElement("button");
      close.type = "button";
      close.className = "toast-close";
      close.setAttribute("aria-label", window.PreservarrT("Dismiss"));
      close.textContent = "×";
      toast.appendChild(text);
      toast.appendChild(close);
      stack.appendChild(toast);
      setupToast(toast, 0);
    }

    function buildJobRow(job) {
      const row = document.createElement("div");
      row.className = "job-progress";
      row.setAttribute("data-job-id", String(job.id));

      const head = document.createElement("div");
      head.className = "job-progress-head";
      const label = document.createElement("span");
      label.textContent = job.label;
      const percent = document.createElement("small");
      percent.setAttribute("data-job-percent", "");
      head.appendChild(label);
      head.appendChild(percent);

      const bar = document.createElement("div");
      bar.className = "progress";
      const fill = document.createElement("span");
      fill.setAttribute("data-job-bar", "");
      bar.appendChild(fill);

      const detail = document.createElement("div");
      detail.className = "job-progress-detail";
      detail.setAttribute("data-job-detail", "");

      const meta = document.createElement("div");
      meta.className = "job-progress-meta";
      const status = document.createElement("span");
      status.setAttribute("data-job-status", "");
      const count = document.createElement("span");
      count.setAttribute("data-job-count", "");
      meta.appendChild(status);
      meta.appendChild(count);

      const cancelForm = document.createElement("form");
      cancelForm.method = "post";
      cancelForm.action = job.cancel_url || "";
      cancelForm.className = "job-cancel-form";
      const token = document.createElement("input");
      token.type = "hidden";
      token.name = "csrfmiddlewaretoken";
      token.value = csrfToken;
      cancelForm.appendChild(token);
      const next = document.createElement("input");
      next.type = "hidden";
      next.name = "next";
      next.value = window.location.pathname + window.location.search;
      cancelForm.appendChild(next);
      (job.cancel_ids || []).forEach(function (id) {
        const input = document.createElement("input");
        input.type = "hidden";
        input.name = "ids";
        input.value = String(id);
        cancelForm.appendChild(input);
      });
      const cancelButton = document.createElement("button");
      cancelButton.type = "submit";
      cancelButton.className = "icon-btn icon-action";
      cancelButton.setAttribute("data-tooltip", window.PreservarrT("Cancel"));
      cancelButton.setAttribute("aria-label", window.PreservarrT("Cancel"));
      cancelButton.innerHTML =
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
        'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" ' +
        'aria-hidden="true"><circle cx="12" cy="12" r="9"/>' +
        '<path d="m9 9 6 6M15 9l-6 6"/></svg>';
      cancelForm.appendChild(cancelButton);

      row.appendChild(head);
      row.appendChild(bar);
      row.appendChild(detail);
      row.appendChild(meta);
      row.appendChild(cancelForm);
      return row;
    }

    function updateActiveJobs(jobs) {
      const containers = document.querySelectorAll("[data-active-jobs]");
      if (!containers.length) return;
      const pending = jobs || [];

      containers.forEach(function (container) {
        const seen = new Set();
        pending.forEach(function (job) {
          const key = String(job.id);
          seen.add(key);
          let row = container.querySelector('[data-job-id="' + key + '"]');
          if (!row) {
            row = buildJobRow(job);
            container.appendChild(row);
          }
          const percent = row.querySelector("[data-job-percent]");
          const bar = row.querySelector("[data-job-bar]");
          const status = row.querySelector("[data-job-status]");
          const count = row.querySelector("[data-job-count]");
          const detail = row.querySelector("[data-job-detail]");
          const value = Number(job.percent || 0);
          if (percent) percent.textContent = value + "%";
          if (bar) bar.style.width = value + "%";
          if (detail) detail.textContent = job.detail || "";
          if (status) {
            status.textContent =
              job.status === "queued"
                ? window.PreservarrT("Queued")
                : job.status === "waiting"
                  ? window.PreservarrT("Waiting…")
                  : window.PreservarrT("Working…");
          }
          if (count) {
            count.textContent = job.total
              ? job.current + " / " + job.total
              : "";
          }
        });
        container.querySelectorAll("[data-job-id]").forEach(function (row) {
          if (!seen.has(row.getAttribute("data-job-id"))) row.remove();
        });
        container.classList.toggle("is-hidden", pending.length === 0);
      });
    }

    function applyNotifications(data) {
      const jobs = data.jobs || [];
      updateBadge(Number(data.count || 0));
      updateActiveJobs(jobs);
      if (data.latest && Number(data.latest.id) > latestId) {
        latestId = Number(data.latest.id);
        showNotificationToast(data.latest);
      }
    }

    if (eventsUrl && window.EventSource && window.PreservarrEvents) {
      const source = window.PreservarrEvents.create(eventsUrl);
      source.addEventListener("snapshot", function (event) {
        try {
          applyNotifications(JSON.parse(event.data));
        } catch (error) {
          /* Keep the last good state and let EventSource reconnect. */
        }
      });
    } else if (pollUrl) {
      const IDLE_POLL_MS = 15000;
      const ACTIVE_POLL_MS = 3000;

      async function pollNotifications() {
        let active = false;
        if (!document.hidden) {
          try {
            const response = await fetch(pollUrl, {
              headers: { "X-Requested-With": "XMLHttpRequest" },
            });
            if (response.ok) {
              const data = await response.json();
              active = (data.jobs || []).length > 0;
              applyNotifications(data);
            }
          } catch (error) {
            /* Keep polling silently; the server may be restarting. */
          }
        }
        window.setTimeout(
          pollNotifications,
          active ? ACTIVE_POLL_MS : IDLE_POLL_MS
        );
      }

      window.setTimeout(pollNotifications, 1000);
    }
  }


  function initRegionPriority(root) {

    const list = root.querySelector("[data-region-list]");
    const hidden = root.querySelector("[data-region-input]");
    const select = root.querySelector("[data-region-select]");
    const addButton = root.querySelector("[data-region-add]");
    const empty = root.querySelector("[data-region-empty]");
    if (!list || !hidden) return;
    let dragged = null;

    function sync() {
      const regions = Array.from(list.querySelectorAll(".region-item")).map(
        function (item) { return item.getAttribute("data-region"); }
      );
      hidden.value = regions.join(",");
      if (empty) empty.classList.toggle("is-hidden", regions.length > 0);
      if (select) {
        Array.from(select.options).forEach(function (option) {
          option.disabled = regions.indexOf(option.value) !== -1;
        });
      }
    }

    function buildItem(code, label) {
      const item = document.createElement("li");
      item.className = "region-item";
      item.draggable = true;
      item.setAttribute("data-region", code);

      const grip = document.createElement("span");
      grip.className = "region-grip";
      grip.setAttribute("aria-hidden", "true");
      grip.textContent = "⠿";

      const text = document.createElement("span");
      text.className = "region-label";
      text.textContent = label;

      const remove = document.createElement("button");
      remove.className = "region-remove";
      remove.type = "button";
      remove.setAttribute("data-region-remove", "");
      remove.setAttribute(
        "aria-label",
        window.PreservarrT("Remove") + " " + label
      );
      remove.textContent = "×";

      item.appendChild(grip);
      item.appendChild(text);
      item.appendChild(remove);
      return item;
    }

    list.addEventListener("dragstart", function (event) {
      const item = event.target.closest(".region-item");
      if (!item) return;
      dragged = item;
      item.classList.add("is-dragging");
      event.dataTransfer.effectAllowed = "move";
    });

    list.addEventListener("dragover", function (event) {
      if (!dragged) return;
      event.preventDefault();
      const target = event.target.closest(".region-item");
      if (!target || target === dragged) return;
      const box = target.getBoundingClientRect();
      const after = event.clientY - box.top > box.height / 2;
      list.insertBefore(dragged, after ? target.nextSibling : target);
    });

    list.addEventListener("dragend", function () {
      if (dragged) dragged.classList.remove("is-dragging");
      dragged = null;
      sync();
    });

    list.addEventListener("click", function (event) {
      const button = event.target.closest("[data-region-remove]");
      if (!button) return;
      button.closest(".region-item").remove();
      sync();
    });

    if (addButton && select) {
      addButton.addEventListener("click", function () {
        const option = select.options[select.selectedIndex];
        if (!option || option.disabled) return;
        list.appendChild(buildItem(option.value, option.textContent));
        sync();
      });
    }

    sync();
  }

  window.PreservarrInitRegionPriority = function (scope) {
    (scope || document).querySelectorAll("[data-region-priority]").forEach(function (root) {
      if (root.dataset.regionReady) return;
      root.dataset.regionReady = "1";
      initRegionPriority(root);
    });
  };
  window.PreservarrInitRegionPriority(document);

  function initChdCodecs(root) {
    const list = root.querySelector("[data-chd-codec-list]");
    const hidden = root.querySelector("[data-chd-codec-input]");
    const select = root.querySelector("[data-chd-codec-select]");
    const addButton = root.querySelector("[data-chd-codec-add]");
    const empty = root.querySelector("[data-chd-codec-empty]");
    if (!list || !hidden) return;
    let dragged = null;

    function sync() {
      const codecs = Array.from(
        list.querySelectorAll("[data-chd-codec]")
      ).map(function (item) {
        return item.getAttribute("data-chd-codec");
      });
      hidden.value = codecs.join(",");
      if (empty) empty.classList.toggle("is-hidden", codecs.length > 0);
      if (select) {
        Array.from(select.options).forEach(function (option) {
          option.disabled = codecs.indexOf(option.value) !== -1;
        });
      }
    }

    function buildItem(code, label) {
      const item = document.createElement("li");
      item.className = "region-item";
      item.draggable = true;
      item.setAttribute("data-chd-codec", code);

      const grip = document.createElement("span");
      grip.className = "region-grip";
      grip.setAttribute("aria-hidden", "true");
      grip.textContent = "⠿";

      const text = document.createElement("span");
      text.className = "region-label";
      text.textContent = label;

      const remove = document.createElement("button");
      remove.className = "region-remove";
      remove.type = "button";
      remove.setAttribute("data-chd-codec-remove", "");
      remove.setAttribute(
        "aria-label",
        window.PreservarrT("Remove") + " " + label
      );
      remove.textContent = "×";

      item.appendChild(grip);
      item.appendChild(text);
      item.appendChild(remove);
      return item;
    }

    list.addEventListener("dragstart", function (event) {
      const item = event.target.closest("[data-chd-codec]");
      if (!item) return;
      dragged = item;
      item.classList.add("is-dragging");
      event.dataTransfer.effectAllowed = "move";
    });

    list.addEventListener("dragover", function (event) {
      if (!dragged) return;
      event.preventDefault();
      const target = event.target.closest("[data-chd-codec]");
      if (!target || target === dragged) return;
      const box = target.getBoundingClientRect();
      const after = event.clientY - box.top > box.height / 2;
      list.insertBefore(dragged, after ? target.nextSibling : target);
    });

    list.addEventListener("dragend", function () {
      if (dragged) dragged.classList.remove("is-dragging");
      dragged = null;
      sync();
    });

    list.addEventListener("click", function (event) {
      const button = event.target.closest("[data-chd-codec-remove]");
      if (!button) return;
      button.closest("[data-chd-codec]").remove();
      sync();
    });

    if (addButton && select) {
      addButton.addEventListener("click", function () {
        const option = select.options[select.selectedIndex];
        if (!option || option.disabled) return;
        list.appendChild(buildItem(option.value, option.textContent));
        sync();
      });
    }

    sync();
  }

  window.PreservarrInitChdCodecs = function (scope) {
    (scope || document)
      .querySelectorAll("[data-chd-codecs]")
      .forEach(function (root) {
        if (root.dataset.chdReady) return;
        root.dataset.chdReady = "1";
        initChdCodecs(root);
      });
  };
  window.PreservarrInitChdCodecs(document);

  function initPlatformImportOptions() {
    const rom = document.getElementById("id_import_format");
    const disc = document.getElementById("id_disc_import_format");
    const codecSection = document.querySelector(
      "[data-chd-codecs-section]"
    );
    const romLevel = document.querySelector("[data-rom-compression]");
    const discLevel = document.querySelector("[data-disc-compression]");
    if (!codecSection && !romLevel && !discLevel) return;
    const update = function () {
      const romValue = rom ? rom.value : "";
      const discValue = disc ? disc.value : "";
      if (romLevel) {
        romLevel.classList.toggle("is-hidden", romValue === "chd");
      }
      if (discLevel) {
        discLevel.classList.toggle(
          "is-hidden",
          discValue === "" || discValue === "chd"
        );
      }
      if (codecSection) {
        codecSection.classList.toggle(
          "is-hidden",
          discValue !== "chd"
        );
      }
    };
    if (rom) rom.addEventListener("change", update);
    if (disc) disc.addEventListener("change", update);
    update();
  }

  window.PreservarrInitPlatformImportOptions =
    initPlatformImportOptions;
  window.PreservarrInitPlatformImportOptions();

  const metadataProvider = document.getElementById("id_metadata_provider");
  if (metadataProvider) {
    const updateProviderCredentials = function () {
      const provider = metadataProvider.value;
      [
        ["[data-screen-scraper-config]", "screenscraper"],
        ["[data-igdb-config]", "igdb"],
        ["[data-thegamesdb-config]", "thegamesdb"],
        ["[data-mobygames-config]", "mobygames"],
      ].forEach(function (entry) {
        document.querySelectorAll(entry[0]).forEach(function (element) {
          element.classList.toggle("is-hidden", provider !== entry[1]);
        });
      });
    };
    metadataProvider.addEventListener("change", updateProviderCredentials);
    updateProviderCredentials();
  }

  function initRegionOverride(scope) {
    const root = scope || document;
    const globalToggle = root.querySelector("#id_use_global_one_game_one_rom");
    if (!globalToggle || globalToggle.dataset.regionOverrideReady) return;
    const override = root.querySelector("[data-region-override]");
    if (!override) return;
    globalToggle.dataset.regionOverrideReady = "1";
    const update = function () {
      override.classList.toggle("is-hidden", globalToggle.checked);
    };
    globalToggle.addEventListener("change", update);
    update();
  }

  window.PreservarrInitRegionOverride = initRegionOverride;
  initRegionOverride(document);

  document.querySelectorAll("[data-monitor-form]").forEach(function (form) {
    form.addEventListener("submit", async function (event) {
      event.preventDefault();
      const button = form.querySelector("[data-monitor-toggle]");
      if (!button) return;
      try {
        const response = await fetch(form.action, {
          method: "POST",
          body: new FormData(form),
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        if (!response.ok) throw new Error("Request failed");
        const data = await response.json();
        button.classList.toggle("is-monitored", Boolean(data.monitored));
        button.setAttribute(
          "aria-pressed",
          data.monitored ? "true" : "false"
        );
        button.title = window.PreservarrT(
          data.monitored
            ? "Monitored — click to stop monitoring"
            : "Unmonitored — click to monitor"
        );
        const row = button.closest("tr");
        const badge = row && row.querySelector("[data-game-badge]");
        if (badge && data.label) {
          badge.textContent = window.PreservarrT(data.label);
          badge.className = "badge badge-" + data.badge;
        }
      } catch (error) {
        form.submit();
      }
    });
  });

  const renameModal = document.querySelector("[data-rename-modal]");
  if (renameModal) {
    const openButton = document.querySelector("[data-rename-open]");
    const closeButtons = renameModal.querySelectorAll("[data-rename-close]");
    const loading = renameModal.querySelector("[data-rename-loading]");
    const errorBox = renameModal.querySelector("[data-rename-error]");
    const progressBox = renameModal.querySelector("[data-rename-progress]");
    const progressBar = renameModal.querySelector("[data-rename-progress-bar]");
    const progressPercent = renameModal.querySelector(
      "[data-rename-progress-percent]"
    );
    const progressDetail = renameModal.querySelector(
      "[data-rename-progress-detail]"
    );
    const summary = renameModal.querySelector("[data-rename-summary]");
    const toolbar = renameModal.querySelector("[data-rename-toolbar]");
    const filter = renameModal.querySelector("[data-rename-filter]");
    const filterCount = renameModal.querySelector("[data-rename-filter-count]");
    const results = renameModal.querySelector("[data-rename-results]");
    const empty = renameModal.querySelector("[data-rename-empty]");
    const filterEmpty = renameModal.querySelector("[data-rename-filter-empty]");
    const rows = renameModal.querySelector("[data-rename-rows]");
    const form = renameModal.querySelector("[data-rename-form]");
    const applyButton = renameModal.querySelector("[data-rename-apply]");
    const previewUrl = renameModal.getAttribute("data-preview-url");
    const applyLabel = applyButton ? applyButton.textContent : "";
    const FILTER_LABELS = {
      all: "All",
      rename: "Will be renamed",
      unchanged: "Already correct",
      conflict: "Conflict",
      missing: "File not found",
    };
    let lastFocus = null;
    let isApplying = false;
    let currentItems = [];
    let currentCounts = {};

    const STATUS_BADGES = {
      rename: "info",
      unchanged: "muted",
      conflict: "danger",
      missing: "warning",
    };

    function setOpen(open) {
      if (!open && isApplying) return;
      renameModal.hidden = !open;
      if (open) {
        lastFocus = document.activeElement;
        const close = renameModal.querySelector(".modal-close");
        if (close) close.focus();
        loadPreview();
      } else if (lastFocus && typeof lastFocus.focus === "function") {
        lastFocus.focus();
      }
    }

    function resetState() {
      currentItems = [];
      currentCounts = {};
      if (loading) loading.classList.remove("is-hidden");
      if (errorBox) {
        errorBox.classList.add("is-hidden");
        errorBox.textContent = "";
      }
      if (progressBox) progressBox.classList.add("is-hidden");
      if (progressBar) progressBar.style.width = "0%";
      if (progressPercent) progressPercent.textContent = "0%";
      if (progressDetail) progressDetail.textContent = "";
      if (summary) summary.classList.add("is-hidden");
      if (toolbar) toolbar.classList.add("is-hidden");
      if (filter) {
        filter.value = "all";
        filter.disabled = false;
      }
      if (filterCount) filterCount.textContent = "";
      if (results) results.classList.add("is-hidden");
      if (empty) empty.classList.add("is-hidden");
      if (filterEmpty) filterEmpty.classList.add("is-hidden");
      if (rows) rows.replaceChildren();
      if (applyButton) {
        applyButton.disabled = true;
        applyButton.textContent = applyLabel;
      }
    }

    function showError(message) {
      if (loading) loading.classList.add("is-hidden");
      if (errorBox) {
        errorBox.textContent = message;
        errorBox.classList.remove("is-hidden");
      }
    }

    function setApplying(active) {
      isApplying = active;
      if (applyButton) {
        applyButton.disabled =
          active || Number(currentCounts.rename || 0) === 0;
        applyButton.textContent = active
          ? window.PreservarrT("Renaming…")
          : applyLabel;
      }
      if (filter) filter.disabled = active;
      closeButtons.forEach(function (button) {
        if (button.tagName === "BUTTON") button.disabled = active;
      });
      const modalClose = renameModal.querySelector(".modal-close");
      if (modalClose) modalClose.disabled = active;
    }

    function setProgress(done, total, detail) {
      const percent = total
        ? Math.max(0, Math.min(100, Math.round((done * 100) / total)))
        : 0;
      if (progressBar) progressBar.style.width = percent + "%";
      if (progressPercent) progressPercent.textContent = percent + "%";
      if (progressDetail && detail !== undefined) {
        progressDetail.textContent = detail;
      }
    }

    function handleProgressEvent(data) {
      if (data.event === "preparing") {
        setProgress(
          0,
          0,
          window.PreservarrT("Preparing rename plan…")
        );
        return;
      }
      if (data.event === "start") {
        setProgress(0, Number(data.total_files || 0), "");
        return;
      }
      if (data.event === "progress") {
        setProgress(
          Number(data.done || 0),
          Number(data.total || 0),
          window.PreservarrFormat(
            "%(done)s / %(total)s · %(file)s",
            {
              done: Number(data.done || 0),
              total: Number(data.total || 0),
              file: data.file || "",
            }
          )
        );
      }
    }

    function buildRow(item) {
      const row = document.createElement("tr");

      const current = document.createElement("td");
      const currentPath = document.createElement("div");
      currentPath.className = "rename-path";
      currentPath.textContent = item.current || item.current_name || "";
      current.appendChild(currentPath);

      const target = document.createElement("td");
      const targetPath = document.createElement("div");
      targetPath.className = "rename-path is-target";
      targetPath.textContent = item.target || item.target_name || "";
      target.appendChild(targetPath);

      const status = document.createElement("td");
      const badge = document.createElement("span");
      badge.className =
        "badge badge-" + (STATUS_BADGES[item.status] || "muted");
      badge.textContent = item.status_label || item.status;
      status.appendChild(badge);
      if (item.reason) {
        const reason = document.createElement("div");
        reason.className = "rename-reason";
        reason.textContent = item.reason;
        status.appendChild(reason);
      }

      row.appendChild(current);
      row.appendChild(target);
      row.appendChild(status);
      return row;
    }

    function updateFilterOptions(counts) {
      if (!filter) return;
      const total = Number(counts.total || 0);
      Object.keys(FILTER_LABELS).forEach(function (status) {
        const option = filter.querySelector(
          '[data-rename-option="' + status + '"]'
        );
        if (!option) return;
        const count = status === "all" ? total : Number(counts[status] || 0);
        option.textContent =
          window.PreservarrT(FILTER_LABELS[status]) + " (" + count + ")";
      });
    }

    function renderRows() {
      if (!rows) return;
      const selected = filter ? filter.value : "all";
      const filtered =
        selected === "all"
          ? currentItems
          : currentItems.filter(function (item) {
              return item.status === selected;
            });
      rows.replaceChildren();
      filtered.forEach(function (item) {
        rows.appendChild(buildRow(item));
      });
      if (results) results.classList.toggle("is-hidden", !filtered.length);
      if (filterEmpty) {
        filterEmpty.classList.toggle(
          "is-hidden",
          !currentItems.length || filtered.length > 0
        );
      }
      if (filterCount) {
        filterCount.textContent =
          filtered.length === currentItems.length
            ? ""
            : window.PreservarrFormat(
                window.PreservarrT("%(shown)s of %(total)s files"),
                { shown: filtered.length, total: currentItems.length }
              );
      }
    }

    function renderPreview(data) {
      if (loading) loading.classList.add("is-hidden");
      const items = data.items || [];
      const counts = data.counts || {};
      const renameCount = Number(counts.rename || 0);
      currentItems = items;
      currentCounts = counts;

      if (applyButton && !isApplying) applyButton.disabled = renameCount === 0;

      if (!items.length) {
        if (empty) empty.classList.remove("is-hidden");
        return;
      }

      updateFilterOptions(counts);
      if (toolbar) toolbar.classList.remove("is-hidden");
      if (filter) {
        filter.value = renameCount > 0 ? "rename" : "all";
        filter.disabled = false;
      }
      if (summary) {
        const parts = [];
        parts.push(
          renameCount
            ? window.PreservarrFormat(
                window.PreservarrN(
                  "%(count)s file will be renamed",
                  "%(count)s files will be renamed",
                  renameCount
                ),
                { count: renameCount }
              )
            : window.PreservarrT("No files need renaming")
        );
        if (counts.unchanged) {
          parts.push(
            window.PreservarrFormat(
              window.PreservarrT("%(count)s already correct"),
              { count: counts.unchanged }
            )
          );
        }
        if (counts.conflict) {
          parts.push(
            window.PreservarrFormat(
              window.PreservarrN(
                "%(count)s conflict",
                "%(count)s conflicts",
                counts.conflict
              ),
              { count: counts.conflict }
            )
          );
        }
        if (counts.missing) {
          parts.push(
            window.PreservarrFormat(
              window.PreservarrT("%(count)s missing"),
              { count: counts.missing }
            )
          );
        }
        summary.textContent = parts.join(" · ") + ".";
        summary.classList.remove("is-hidden");
      }
      renderRows();
    }

    async function loadPreview() {
      resetState();
      if (!previewUrl) {
        showError("The rename preview is not available.");
        return;
      }
      try {
        const response = await fetch(previewUrl, {
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        if (!response.ok) throw new Error("Request failed");
        renderPreview(await response.json());
      } catch (error) {
        showError("Could not build the rename preview. Try again.");
      }
    }

    function finishRename(result) {
      const renamed = Number(result.renamed || 0);
      const skipped = Number(result.skipped || 0);
      const failed = Number(result.failed || 0);
      const parts = [
        window.PreservarrFormat(
          window.PreservarrN(
            "%(count)s file renamed",
            "%(count)s files renamed",
            renamed
          ),
          { count: renamed }
        ),
      ];
      if (skipped) {
        parts.push(
          window.PreservarrFormat(
            window.PreservarrN(
              "%(count)s file skipped",
              "%(count)s files skipped",
              skipped
            ),
            { count: skipped }
          )
        );
      }
      if (failed) {
        parts.push(
          window.PreservarrFormat(
            window.PreservarrN(
              "%(count)s file failed",
              "%(count)s files failed",
              failed
            ),
            { count: failed }
          )
        );
      }
      setProgress(1, 1, parts.join(" · "));
      window.setTimeout(
        function () {
          window.location.reload();
        },
        failed ? 1500 : 700
      );
    }

    async function applyRenames(event) {
      event.preventDefault();
      if (!form || isApplying) return;
      if (Number(currentCounts.rename || 0) === 0) return;
      setApplying(true);
      if (errorBox) {
        errorBox.classList.add("is-hidden");
        errorBox.textContent = "";
      }
      if (progressBox) progressBox.classList.remove("is-hidden");
      setProgress(
        0,
        0,
        window.PreservarrT("Preparing rename plan…")
      );

      try {
        const csrfInput = form.querySelector(
          'input[name="csrfmiddlewaretoken"]'
        );
        const response = await fetch(form.action, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "X-Requested-With": "XMLHttpRequest",
            "X-CSRFToken": csrfInput ? csrfInput.value : "",
          },
          body: new FormData(form),
        });
        if (!response.ok) throw new Error("Request failed");
        if (!response.body) throw new Error("Streaming not supported");

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let finalEvent = null;

        function consumeLines(flush) {
          let newline = buffer.indexOf("\n");
          while (newline >= 0) {
            const line = buffer.slice(0, newline).trim();
            buffer = buffer.slice(newline + 1);
            newline = buffer.indexOf("\n");
            if (!line) continue;
            const data = JSON.parse(line);
            if (data.event === "done") finalEvent = data;
            else handleProgressEvent(data);
          }
          if (flush && buffer.trim()) {
            const data = JSON.parse(buffer.trim());
            buffer = "";
            if (data.event === "done") finalEvent = data;
            else handleProgressEvent(data);
          }
        }

        while (true) {
          const chunk = await reader.read();
          if (chunk.done) break;
          buffer += decoder.decode(chunk.value, { stream: true });
          consumeLines(false);
        }
        buffer += decoder.decode();
        consumeLines(true);
        if (!finalEvent) throw new Error("Incomplete progress response");
        finishRename(finalEvent);
      } catch (error) {
        setApplying(false);
        if (progressBox) progressBox.classList.add("is-hidden");
        showError(
          window.PreservarrT(
            "Could not rename the files. Try again."
          )
        );
      }
    }

    if (openButton) {
      openButton.addEventListener("click", function () {
        setOpen(true);
      });
    }

    closeButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        setOpen(false);
      });
    });

    if (filter) {
      filter.addEventListener("change", renderRows);
    }

    if (form) {
      form.addEventListener("submit", applyRenames);
    }

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !renameModal.hidden) {
        setOpen(false);
      }
    });
  }

  const duplicatesModal = document.querySelector("[data-duplicates-modal]");
  if (duplicatesModal) {
    const openButton = document.querySelector("[data-duplicates-open]");
    const closeButtons = duplicatesModal.querySelectorAll(
      "[data-duplicates-close]"
    );
    const loading = duplicatesModal.querySelector(
      "[data-duplicates-loading]"
    );
    const errorBox = duplicatesModal.querySelector("[data-duplicates-error]");
    const summary = duplicatesModal.querySelector("[data-duplicates-summary]");
    const results = duplicatesModal.querySelector("[data-duplicates-results]");
    const empty = duplicatesModal.querySelector("[data-duplicates-empty]");
    const rows = duplicatesModal.querySelector("[data-duplicates-rows]");
    const applyButton = duplicatesModal.querySelector(
      "[data-duplicates-apply]"
    );
    const form = duplicatesModal.querySelector("[data-duplicates-form]");
    const progressBox = duplicatesModal.querySelector(
      "[data-duplicates-progress]"
    );
    const progressBar = duplicatesModal.querySelector(
      "[data-duplicates-progress-bar]"
    );
    const progressPercent = duplicatesModal.querySelector(
      "[data-duplicates-progress-percent]"
    );
    const progressDetail = duplicatesModal.querySelector(
      "[data-duplicates-progress-detail]"
    );
    const previewUrl = duplicatesModal.getAttribute("data-preview-url");
    const ignoreUrl = duplicatesModal.getAttribute("data-ignore-url");
    const selectAll = duplicatesModal.querySelector(
      "[data-duplicates-select-all]"
    );
    const applyLabel = applyButton ? applyButton.textContent : "";
    let lastFocus = null;
    let isApplying = false;
    let currentItems = [];

    function setOpen(open) {
      if (!open && isApplying) return;
      duplicatesModal.hidden = !open;
      if (open) {
        lastFocus = document.activeElement;
        const close = duplicatesModal.querySelector(".modal-close");
        if (close) close.focus();
        loadPreview();
      } else if (lastFocus && typeof lastFocus.focus === "function") {
        lastFocus.focus();
      }
    }

    function resetState() {
      if (loading) loading.classList.remove("is-hidden");
      if (errorBox) {
        errorBox.classList.add("is-hidden");
        errorBox.textContent = "";
      }
      if (progressBox) progressBox.classList.add("is-hidden");
      if (progressBar) progressBar.style.width = "0%";
      if (progressPercent) progressPercent.textContent = "0%";
      if (progressDetail) progressDetail.textContent = "";
      if (applyButton) {
        applyButton.disabled = true;
        applyButton.textContent = applyLabel;
      }
      if (summary) summary.classList.add("is-hidden");
      if (results) results.classList.add("is-hidden");
      if (empty) empty.classList.add("is-hidden");
      if (rows) rows.replaceChildren();
      if (selectAll) selectAll.checked = true;
      currentItems = [];
    }

    function showError(message) {
      if (loading) loading.classList.add("is-hidden");
      if (errorBox) {
        errorBox.textContent = message;
        errorBox.classList.remove("is-hidden");
      }
    }

    function buildRow(item) {
      const row = document.createElement("tr");

      const selectCell = document.createElement("td");
      selectCell.className = "select-col";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = true;
      checkbox.value = item.key;
      checkbox.setAttribute("data-duplicates-select", "");
      checkbox.setAttribute(
        "aria-label",
        window.PreservarrT("Select duplicate to delete")
      );
      selectCell.appendChild(checkbox);

      const keepCell = document.createElement("td");
      const keepTitle = document.createElement("div");
      keepTitle.className = "rename-path is-target";
      keepTitle.textContent = item.keeper.title;
      const keepRegion = document.createElement("div");
      keepRegion.className = "rename-reason";
      keepRegion.textContent = item.keeper.region || "";
      keepCell.appendChild(keepTitle);
      keepCell.appendChild(keepRegion);

      const deleteCell = document.createElement("td");
      const deleteTitle = document.createElement("div");
      deleteTitle.className = "rename-path";
      deleteTitle.textContent = item.title;
      const deleteMeta = document.createElement("div");
      deleteMeta.className = "rename-reason";
      const metaParts = [];
      if (item.region) metaParts.push(item.region);
      metaParts.push(
        window.PreservarrFormat(
          window.PreservarrN(
            "%(count)s file",
            "%(count)s files",
            item.file_count || 0
          ),
          { count: item.file_count || 0 }
        )
      );
      if (item.size_bytes) {
        metaParts.push(window.PreservarrUtils.formatBytes(item.size_bytes));
      }
      deleteMeta.textContent = metaParts.join(" · ");
      deleteCell.appendChild(deleteTitle);
      deleteCell.appendChild(deleteMeta);

      const filesCell = document.createElement("td");
      (item.files || []).forEach(function (file) {
        const pathLine = document.createElement("div");
        pathLine.className = "rename-path";
        pathLine.textContent = file.path || file.relative_path || file.name;
        filesCell.appendChild(pathLine);
      });

      const ignoreCell = document.createElement("td");
      ignoreCell.className = "actions-col";
      const ignoreButton = document.createElement("button");
      ignoreButton.type = "button";
      ignoreButton.className = "btn btn-ghost btn-sm";
      ignoreButton.textContent = window.PreservarrT("Ignore");
      ignoreButton.setAttribute("data-duplicates-ignore", "");
      ignoreButton.addEventListener("click", function () {
        ignoreItem(item, row, ignoreButton);
      });
      ignoreCell.appendChild(ignoreButton);

      row.appendChild(selectCell);
      row.appendChild(keepCell);
      row.appendChild(deleteCell);
      row.appendChild(filesCell);
      row.appendChild(ignoreCell);
      return row;
    }

    function selectedItems() {
      if (!rows) return [];
      const selectedKeys = new Set(
        Array.from(
          rows.querySelectorAll("[data-duplicates-select]")
        )
          .filter(function (checkbox) {
            return checkbox.checked;
          })
          .map(function (checkbox) {
            return checkbox.value;
          })
      );
      return currentItems.filter(function (item) {
        return selectedKeys.has(item.key);
      });
    }

    function updateSummary() {
      const items = selectedItems();
      const gameCount = items.length;
      const fileCount = items.reduce(function (total, item) {
        return total + Number(item.file_count || 0);
      }, 0);
      const bytes = items.reduce(function (total, item) {
        return total + Number(item.size_bytes || 0);
      }, 0);
      if (applyButton) {
        applyButton.disabled = gameCount === 0 || isApplying;
      }
      if (summary) {
        if (!currentItems.length) {
          summary.classList.add("is-hidden");
          return;
        }
        const parts = [];
        parts.push(
          gameCount
            ? window.PreservarrFormat(
                window.PreservarrN(
                  "%(count)s duplicate release will be deleted",
                  "%(count)s duplicate releases will be deleted",
                  gameCount
                ),
                { count: gameCount }
              )
            : window.PreservarrT("No duplicates selected")
        );
        if (fileCount) {
          parts.push(
            window.PreservarrFormat(
              window.PreservarrN(
                "%(count)s file will be deleted",
                "%(count)s files will be deleted",
                fileCount
              ),
              { count: fileCount }
            )
          );
        }
        if (bytes) {
          parts.push(
            window.PreservarrFormat(
              window.PreservarrT("%(size)s will be freed"),
              { size: window.PreservarrUtils.formatBytes(bytes) }
            )
          );
        }
        summary.textContent = parts.join(" · ") + ".";
        summary.classList.remove("is-hidden");
      }
    }

    async function ignoreItem(item, row, button) {
      if (isApplying || !ignoreUrl) return;
      button.disabled = true;
      const csrfInput = form
        ? form.querySelector('input[name="csrfmiddlewaretoken"]')
        : null;
      const body = new FormData();
      body.append("key", item.key);
      try {
        const response = await fetch(ignoreUrl, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "X-Requested-With": "XMLHttpRequest",
            "X-CSRFToken": csrfInput ? csrfInput.value : "",
          },
          body: body,
        });
        if (!response.ok) throw new Error("Request failed");
        row.remove();
        currentItems = currentItems.filter(function (entry) {
          return entry.key !== item.key;
        });
        if (!currentItems.length) {
          if (results) results.classList.add("is-hidden");
          if (empty) empty.classList.remove("is-hidden");
          if (summary) summary.classList.add("is-hidden");
          if (applyButton) applyButton.disabled = true;
        } else {
          updateSummary();
          if (selectAll) {
            selectAll.checked =
              selectedItems().length === currentItems.length;
          }
        }
      } catch (error) {
        button.disabled = false;
        showError(
          window.PreservarrT(
            "Could not ignore this duplicate. Try again."
          )
        );
      }
    }

    function renderPreview(data) {
      if (loading) loading.classList.add("is-hidden");
      const items = data.items || [];
      currentItems = items;
      if (selectAll) selectAll.checked = true;

      if (!items.length) {
        if (applyButton) applyButton.disabled = true;
        if (empty) empty.classList.remove("is-hidden");
        return;
      }

      if (rows) {
        items.forEach(function (item) {
          rows.appendChild(buildRow(item));
        });
      }
      if (results) results.classList.remove("is-hidden");
      updateSummary();
    }

    async function loadPreview() {
      resetState();
      if (!previewUrl) {
        showError("The duplicate preview is not available.");
        return;
      }
      try {
        const response = await fetch(previewUrl, {
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        if (!response.ok) throw new Error("Request failed");
        renderPreview(await response.json());
      } catch (error) {
        showError("Could not build the duplicate preview. Try again.");
      }
    }

    function setProgress(done, total, detail) {
      const percent = total
        ? Math.max(0, Math.min(100, Math.round((done * 100) / total)))
        : 0;
      if (progressBar) progressBar.style.width = percent + "%";
      if (progressPercent) progressPercent.textContent = percent + "%";
      if (progressDetail && detail !== undefined) {
        progressDetail.textContent = detail;
      }
    }

    function handleProgressEvent(data) {
      if (data.event === "start") {
        setProgress(0, Number(data.total_files || 0), "");
        return;
      }
      if (data.event === "progress") {
        setProgress(
          Number(data.done || 0),
          Number(data.total || 0),
          window.PreservarrFormat(
            "%(done)s / %(total)s · %(file)s",
            {
              done: Number(data.done || 0),
              total: Number(data.total || 0),
              file: data.file || "",
            }
          )
        );
      }
    }

    function finishCleanup(result) {
      const deleted = Number(result.deleted_files || 0);
      const failed = Number(result.failed || 0);
      const parts = [
        window.PreservarrFormat(
          window.PreservarrN(
            "%(count)s file deleted",
            "%(count)s files deleted",
            deleted
          ),
          { count: deleted }
        ),
      ];
      if (result.bytes_freed) {
        parts.push(
          window.PreservarrFormat(
            window.PreservarrT("%(size)s freed"),
            { size: window.PreservarrUtils.formatBytes(result.bytes_freed) }
          )
        );
      }
      if (failed) {
        parts.push(
          window.PreservarrFormat(
            window.PreservarrN(
              "%(count)s file failed",
              "%(count)s files failed",
              failed
            ),
            { count: failed }
          )
        );
      }
      setProgress(1, 1, parts.join(" · "));
      window.setTimeout(function () {
        window.location.reload();
      }, failed ? 1500 : 700);
    }

    async function applyDuplicates(event) {
      event.preventDefault();
      if (!form || isApplying) return;
      const selected = selectedItems();
      if (!selected.length) return;
      isApplying = true;
      if (errorBox) {
        errorBox.classList.add("is-hidden");
        errorBox.textContent = "";
      }
      if (applyButton) {
        applyButton.disabled = true;
        applyButton.textContent = window.PreservarrT("Deleting…");
      }
      closeButtons.forEach(function (button) {
        button.disabled = true;
      });
      const modalClose = duplicatesModal.querySelector(".modal-close");
      if (modalClose) modalClose.disabled = true;
      if (progressBox) progressBox.classList.remove("is-hidden");
      setProgress(0, 0, window.PreservarrT("Preparing duplicate cleanup…"));

      try {
        const csrfInput = form.querySelector(
          'input[name="csrfmiddlewaretoken"]'
        );
        const formData = new FormData(form);
        formData.append("selection", "1");
        selected.forEach(function (item) {
          formData.append("items", item.key);
        });
        const response = await fetch(form.action, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "X-Requested-With": "XMLHttpRequest",
            "X-CSRFToken": csrfInput ? csrfInput.value : "",
          },
          body: formData,
        });
        if (!response.ok) throw new Error("Request failed");
        if (!response.body) throw new Error("Streaming not supported");

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let finalEvent = null;

        function consumeLines(flush) {
          let newline = buffer.indexOf("\n");
          while (newline >= 0) {
            const line = buffer.slice(0, newline).trim();
            buffer = buffer.slice(newline + 1);
            newline = buffer.indexOf("\n");
            if (!line) continue;
            const data = JSON.parse(line);
            if (data.event === "done") finalEvent = data;
            else handleProgressEvent(data);
          }
          if (flush && buffer.trim()) {
            const data = JSON.parse(buffer.trim());
            buffer = "";
            if (data.event === "done") finalEvent = data;
            else handleProgressEvent(data);
          }
        }

        while (true) {
          const chunk = await reader.read();
          if (chunk.done) break;
          buffer += decoder.decode(chunk.value, { stream: true });
          consumeLines(false);
        }
        buffer += decoder.decode();
        consumeLines(true);
        if (!finalEvent) throw new Error("Incomplete progress response");
        finishCleanup(finalEvent);
      } catch (error) {
        isApplying = false;
        if (applyButton) {
          applyButton.textContent = applyLabel;
        }
        updateSummary();
        closeButtons.forEach(function (button) {
          button.disabled = false;
        });
        const modalClose = duplicatesModal.querySelector(".modal-close");
        if (modalClose) modalClose.disabled = false;
        if (progressBox) progressBox.classList.add("is-hidden");
        showError(
          window.PreservarrT(
            "Could not delete the duplicate files. Try again."
          )
        );
      }
    }

    if (rows) {
      rows.addEventListener("change", function (event) {
        if (!event.target.matches("[data-duplicates-select]")) return;
        if (selectAll) {
          selectAll.checked =
            selectedItems().length === currentItems.length;
        }
        updateSummary();
      });
    }

    if (selectAll) {
      selectAll.addEventListener("change", function () {
        if (!rows) return;
        rows.querySelectorAll("[data-duplicates-select]").forEach(
          function (checkbox) {
            checkbox.checked = selectAll.checked;
          }
        );
        updateSummary();
      });
    }

    if (form) {
      form.addEventListener("submit", applyDuplicates);
    }

    if (openButton) {
      openButton.addEventListener("click", function () {
        setOpen(true);
      });
    }

    closeButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        setOpen(false);
      });
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !duplicatesModal.hidden) {
        setOpen(false);
      }
    });
  }
})();

window.PreservarrReleaseSearchView = function (root, config) {
  "use strict";

  config = config || {};
  const statusUrl =
    config.statusUrl || root.getAttribute("data-status-url");
  const eventsUrl =
    config.eventsUrl || root.getAttribute("data-events-url");
  const downloadUrl =
    config.downloadUrl || root.getAttribute("data-download-url");
  const cancelUrl =
    config.cancelUrl || root.getAttribute("data-cancel-url");
  const jobId = config.jobId || root.getAttribute("data-job-id") || "";
  const gameId =
    config.gameId || root.getAttribute("data-game-id") || "";
  const csrfInput = root.querySelector('input[name="csrfmiddlewaretoken"]');
  const csrfToken = csrfInput ? csrfInput.value : "";
  const bar = root.querySelector("[data-search-bar]");
  const current = root.querySelector("[data-search-current]");
  const rows = root.querySelector("[data-release-rows]");
  const results = root.querySelector("[data-release-results]");
  const empty = root.querySelector("[data-release-empty]");
  const errorBox = root.querySelector("[data-release-errors]");
  const errorList = root.querySelector("[data-release-error-list]");
  const existingBox = root.querySelector("[data-existing-download]");
  const existingText = root.querySelector("[data-existing-download-text]");
  let existingByHash = new Map();

  function torrentHash(url) {
    const match = String(url || "").match(/btih:([a-z0-9]+)/i);
    return match ? match[1].toLowerCase() : "";
  }

  function baseName(value) {
    return String(value || "").split("/").pop().toLowerCase();
  }

  const LABELS = {
    pending: window.PreservarrT("Pending"),
    checking: window.PreservarrT("Checking…"),
    done: window.PreservarrT("Done"),
    empty: window.PreservarrT("No releases"),
    error: window.PreservarrT("Error"),
  };
  const BADGES = {
    pending: "badge-muted",
    checking: "badge-info",
    done: "badge-success",
    empty: "badge-muted",
    error: "badge-danger",
  };

  function updateStatuses(statuses, indexers) {
    const list = root.querySelector("[data-indexer-list]");
    if (list && indexers && indexers.length) {
      indexers.forEach(function (indexer) {
        const id = String(indexer.id);
        if (list.querySelector('[data-indexer-id="' + id + '"]')) return;
        const item = document.createElement("li");
        item.setAttribute("data-indexer-id", id);
        const name = document.createElement("span");
        name.textContent = indexer.name;
        const badge = document.createElement("span");
        badge.className = "badge badge-muted";
        badge.setAttribute("data-indexer-state", "");
        badge.textContent = window.PreservarrT("Pending");
        item.appendChild(name);
        item.appendChild(badge);
        list.appendChild(item);
      });
    }
    root.querySelectorAll("[data-indexer-id]").forEach(function (item) {
      const id = item.getAttribute("data-indexer-id");
      const state = (statuses || {})[id] || "pending";
      const badge = item.querySelector("[data-indexer-state]");
      if (!badge) return;
      badge.className = "badge " + (BADGES[state] || "badge-muted");
      badge.textContent = LABELS[state] || state;
    });
  }

  function queueStatus(item) {
    if (!item) return window.PreservarrT("Already in queue");
    const label = item.status_label || item.status || "";
    if (item.status === "downloading" && item.progress) {
      return label + " · " + item.progress + "%";
    }
    return label;
  }

  function queueTooltip(item) {
    if (!item || !item.game) {
      return window.PreservarrT("This torrent is already in the download queue.");
    }
    return (
      window.PreservarrT("This torrent is already in the download queue for") +
      " " +
      item.game +
      ". " +
      window.PreservarrT("Add this file to it instead of creating a new torrent.")
    );
  }

  function buildRow(release) {
    const tr = document.createElement("tr");

    const releaseCell = document.createElement("td");
    const title = document.createElement(
      release.info_url ? "a" : "div"
    );
    title.className = "cell-main";
    if (release.info_url) {
      title.classList.add("release-link");
      title.href = release.info_url;
      title.target = "_blank";
      title.rel = "noopener";
      title.title = window.PreservarrT(
        "Open the release description"
      );
    }
    title.textContent = release.title;
    const filename = document.createElement("div");
    filename.className = "cell-sub";
    filename.textContent = release.filename;
    releaseCell.appendChild(title);
    releaseCell.appendChild(filename);
    if (release.platform) {
      const platformLabel = document.createElement("div");
      platformLabel.className = "cell-sub";
      platformLabel.textContent =
        window.PreservarrT("Console:") + " " + release.platform;
      releaseCell.appendChild(platformLabel);
    }
    if (release.source_path) {
      const source = document.createElement("div");
      source.className = "cell-sub release-path";
      source.textContent =
        window.PreservarrT("In torrent:") + " " + release.source_path;
      releaseCell.appendChild(source);
    }

    const indexerCell = document.createElement("td");
    indexerCell.textContent = release.indexer_name;

    const sizeCell = document.createElement("td");
    sizeCell.className = "nowrap";
    sizeCell.textContent = window.PreservarrUtils.formatBytes(
      release.size,
      "—"
    );

    const typeCell = document.createElement("td");
    const type = document.createElement("span");
    type.className =
      "badge " +
      (release.protocol === "torrent" ? "badge-info" : "badge-success");
    type.textContent = window.PreservarrT(
      release.protocol === "torrent" ? "Torrent" : "Direct"
    );
    typeCell.appendChild(type);

    const actionsCell = document.createElement("td");
    actionsCell.className = "actions";
    const hash = torrentHash(release.url);
    const existingFiles = existingByHash.get(hash) || [];
    const sameFileItem = existingFiles.find(function (item) {
      return baseName(item.target_file) === baseName(release.filename);
    });
    const queueItem =
      existingFiles.find(function (item) {
        return item.status === "downloading";
      }) ||
      existingFiles.find(function (item) {
        return item.status === "queued";
      }) ||
      sameFileItem ||
      existingFiles[0];
    const alreadyQueued =
      release.protocol === "torrent" && Boolean(sameFileItem);
    const canReuse =
      release.protocol === "torrent" &&
      !alreadyQueued &&
      existingFiles.length > 0;
    if (alreadyQueued) {
      const badge = document.createElement("span");
      badge.className =
        "badge " +
        (sameFileItem.status === "completed"
          ? "badge-success"
          : "badge-info");
      badge.textContent = queueStatus(sameFileItem);
      badge.title = queueTooltip(sameFileItem);
      actionsCell.appendChild(badge);
      tr.appendChild(releaseCell);
      tr.appendChild(indexerCell);
      tr.appendChild(sizeCell);
      tr.appendChild(typeCell);
      tr.appendChild(actionsCell);
      return tr;
    }
    const actions = document.createElement("div");
    actions.className = "table-actions";
    if (canReuse) {
      const badge = document.createElement("span");
      badge.className =
        "badge " + (queueItem.status === "downloading" ? "badge-info" : "badge-muted");
      badge.textContent = queueStatus(queueItem);
      badge.title = queueTooltip(queueItem);
      actions.appendChild(badge);
    }
    const form = document.createElement("form");
    form.method = "post";
    form.action = downloadUrl;
    form.className = "release-download-form";

    function hidden(name, value) {
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = name;
      input.value = value == null ? "" : String(value);
      form.appendChild(input);
    }

    hidden("csrfmiddlewaretoken", csrfToken);
    hidden("indexer_id", release.indexer_id);
    hidden("url", release.url);
    hidden("title", release.title);
    hidden("size", release.size || "");

    const button = document.createElement("button");
    button.type = "submit";
    button.className = "btn btn-primary btn-sm";
    button.textContent = canReuse
      ? window.PreservarrT("Add file to existing torrent")
      : release.protocol === "torrent"
        ? window.PreservarrT("Send to qBittorrent")
        : window.PreservarrT("Download");
    if (canReuse) {
      button.title = window.PreservarrT(
        "Add this file to the existing torrent"
      );
    }
    form.appendChild(button);
    actions.appendChild(form);
    actionsCell.appendChild(actions);

    tr.appendChild(releaseCell);
    tr.appendChild(indexerCell);
    tr.appendChild(sizeCell);
    tr.appendChild(typeCell);
    tr.appendChild(actionsCell);
    return tr;
  }

  function render(data) {
    const total = Number(data.progress_total || 0);
    const done = Number(data.progress_current || 0);
    if (bar) {
      bar.style.width = (total ? Math.round((done / total) * 100) : 0) + "%";
    }
    if (current) {
      if (data.current) {
        current.textContent =
          window.PreservarrT("Checking") + " " + data.current + "…";
      } else if (data.status === "success") {
        current.textContent = data.message || window.PreservarrT("Search finished.");
      } else if (data.status === "error") {
        current.textContent = data.message || window.PreservarrT("Search failed.");
      } else if (data.status === "running") {
        current.textContent =
          data.message || window.PreservarrT("Searching indexers…");
      } else {
        current.textContent = window.PreservarrT("Waiting for the worker…");
      }
    }

    updateStatuses(data.statuses, data.indexers);

    const existingDownloads = data.existing_downloads || [];
    const torrentDownloads = data.torrent_downloads || existingDownloads;
    existingByHash = new Map();
    torrentDownloads.forEach(function (item) {
      if (!item.hash) return;
      const items = existingByHash.get(item.hash) || [];
      items.push(item);
      existingByHash.set(item.hash, items);
    });
    const hasExisting = existingDownloads.length > 0;
    if (existingBox && existingText) {
      existingBox.hidden = !hasExisting;
      existingBox.classList.toggle("is-hidden", !hasExisting);
      existingText.textContent = hasExisting
        ? window.PreservarrT(
            "This game already has downloads in the queue. Matching files are marked; other files can reuse the same torrent."
          )
        : "";
    }

    const releases = data.releases || [];
    if (rows) {
      rows.replaceChildren();
      releases.forEach(function (release) {
        rows.appendChild(buildRow(release));
      });
    }
    if (results) {
      results.classList.toggle("is-hidden", releases.length === 0);
    }
    if (empty) {
      const finished =
        data.status === "success" || data.status === "error";
      empty.classList.toggle(
        "is-hidden",
        releases.length !== 0 || !finished
      );
    }

    if (errorList) {
      errorList.replaceChildren();
      (data.errors || []).forEach(function (message) {
        const p = document.createElement("p");
        p.className = "muted";
        p.textContent = message;
        errorList.appendChild(p);
      });
    }
    if (errorBox) {
      errorBox.hidden = !(data.errors || []).length;
    }
  }

  root.addEventListener("submit", async function (event) {
    const form = event.target.closest(".release-download-form");
    if (!form) return;
    event.preventDefault();
    const button = form.querySelector("button[type=submit]");
    if (button) button.disabled = true;
    try {
      const response = await fetch(form.action, {
        method: "POST",
        body: new FormData(form),
        headers: { "X-Requested-With": "XMLHttpRequest" },
      });
      const payload = await response.json();
      if (!response.ok || !payload.ok) {
        throw new Error(payload.message || "Could not queue the download.");
      }
      if (current) current.textContent = payload.message || "Queued.";
      if (gameId && window.PreservarrDisableGameActions) {
        window.PreservarrDisableGameActions(gameId, true);
      }
      if (button) {
        button.textContent = window.PreservarrT("Queued");
        button.classList.remove("btn-primary");
        button.classList.add("btn-ghost");
      }
    } catch (error) {
      if (button) button.disabled = false;
      if (current) current.textContent = error.message;
    }
  });

  let activeSource = null;
  let stopped = false;
  let finished = false;

  if (eventsUrl && window.EventSource && window.PreservarrEvents) {
    activeSource = window.PreservarrEvents.create(eventsUrl);
    activeSource.addEventListener("snapshot", function (event) {
      try {
        const data = JSON.parse(event.data);
        render(data);
        if (
          data.status === "success" ||
          data.status === "error" ||
          data.status === "cancelled"
        ) {
          finished = true;
          window.PreservarrEvents.close(activeSource);
          activeSource = null;
        }
      } catch (error) {
        /* Keep the last good state. */
      }
    });
  } else {
    async function poll() {
      if (stopped) return;
      try {
        const response = await fetch(statusUrl, {
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        if (!response.ok) throw new Error("Request failed");
        const data = await response.json();
        render(data);
        if (
          data.status === "success" ||
          data.status === "error" ||
          data.status === "cancelled"
        ) {
          finished = true;
        }
        if (data.status === "queued" || data.status === "running") {
          window.setTimeout(poll, 1000);
        }
      } catch (error) {
        if (current) {
          current.textContent = window.PreservarrT(
            "Connection lost; retrying…"
          );
        }
        window.setTimeout(poll, 2500);
      }
    }

    poll();
  }

  return {
    close: function () {
      stopped = true;
      if (activeSource) {
        window.PreservarrEvents.close(activeSource);
        activeSource = null;
      }
      if (!finished && cancelUrl && jobId) {
        fetch(cancelUrl, {
          method: "POST",
          headers: {
            "X-CSRFToken": csrfToken,
            "X-Requested-With": "XMLHttpRequest",
          },
          body: new URLSearchParams({ ids: String(jobId) }),
        }).catch(function () {
          /* The task will expire on its own if cancellation is lost. */
        });
      }
    },
  };
};

(function () {
  "use strict";

  const root = document.querySelector("[data-release-search]");
  if (!root) return;
  window.PreservarrReleaseSearchView(root);
})();

(function () {
  "use strict";

  const root = document.querySelector("[data-queue-live]");
  if (!root || !window.EventSource || !window.PreservarrEvents) return;

  const eventsUrl = root.getAttribute("data-events-url");
  const csrfToken = root.getAttribute("data-csrf-token") || "";
  const returnUrl = window.location.pathname + window.location.search;
  const rows = root.querySelector("[data-queue-rows]");
  const results = root.querySelector("[data-queue-results]");
  const empty = root.querySelector("[data-queue-empty]");
  if (!eventsUrl || !rows) return;

  const deleteModal = document.querySelector("[data-queue-delete-modal]");
  const deleteForm = deleteModal
    ? deleteModal.querySelector("[data-queue-delete-form]")
    : null;
  const deleteTitle = deleteModal
    ? deleteModal.querySelector("[data-queue-delete-title]")
    : null;
  const deleteNext = deleteModal
    ? deleteModal.querySelector("[data-queue-delete-next]")
    : null;
  const bulkModal = document.querySelector("[data-queue-bulk-delete-modal]");
  const bulkForm = bulkModal
    ? bulkModal.querySelector("[data-queue-bulk-delete-form]")
    : null;
  const bulkIds = bulkModal
    ? bulkModal.querySelector("[data-queue-bulk-delete-ids]")
    : null;
  const bulkCount = bulkModal
    ? bulkModal.querySelector("[data-queue-bulk-delete-count]")
    : null;
  const bulkNext = bulkModal
    ? bulkModal.querySelector("[data-queue-bulk-delete-next]")
    : null;
  const bulkBar = root.querySelector("[data-queue-bulk-bar]");
  const bulkCountLabel = root.querySelector("[data-queue-selected-count]");
  const retryAllModal = document.querySelector(
    "[data-queue-retry-all-modal]"
  );
  const selected = new Set();

  function closeRetryAllModal() {
    if (retryAllModal) retryAllModal.hidden = true;
  }

  function openRetryAllModal() {
    if (retryAllModal) retryAllModal.hidden = false;
  }

  function syncSelectionUI() {
    window.PreservarrUtils.syncSelection({
      selected: selected,
      bar: bulkBar,
      countLabel: bulkCountLabel,
      selectAll: root.querySelector("[data-queue-select-all]"),
      boxes: Array.from(root.querySelectorAll("[data-queue-select]")),
    });
  }

  function closeBulkModal() {
    if (bulkModal) bulkModal.hidden = true;
  }

  function openBulkModal() {
    if (!bulkModal || !bulkForm || !bulkIds || !selected.size) return;
    window.PreservarrUtils.fillHiddenIds(bulkIds, selected);
    if (bulkCount) {
      bulkCount.textContent =
        selected.size + " " + window.PreservarrT("selected");
    }
    if (bulkNext) bulkNext.value = returnUrl;
    bulkModal.hidden = false;
  }

  function closeDeleteModal() {
    if (deleteModal) deleteModal.hidden = true;
  }

  function openDeleteModal(trigger) {
    if (!deleteModal || !deleteForm) return;
    deleteForm.action = trigger.getAttribute("data-delete-url") || "";
    if (deleteTitle) {
      deleteTitle.textContent = trigger.getAttribute("data-item-title") || "";
    }
    if (deleteNext) deleteNext.value = returnUrl;
    deleteModal.hidden = false;
  }

  if (deleteModal) {
    deleteModal.querySelectorAll("[data-queue-delete-close]").forEach(
      function (button) {
        button.addEventListener("click", closeDeleteModal);
      }
    );
  }

  if (bulkModal) {
    bulkModal.querySelectorAll("[data-queue-bulk-delete-close]").forEach(
      function (button) {
        button.addEventListener("click", closeBulkModal);
      }
    );
  }

  if (retryAllModal) {
    retryAllModal.querySelectorAll("[data-queue-retry-all-close]").forEach(
      function (button) {
        button.addEventListener("click", closeRetryAllModal);
      }
    );
  }

  const selectAll = root.querySelector("[data-queue-select-all]");
  if (selectAll) {
    selectAll.addEventListener("change", function () {
      root.querySelectorAll("[data-queue-select]").forEach(function (box) {
        box.checked = selectAll.checked;
        if (selectAll.checked) selected.add(String(box.value));
        else selected.delete(String(box.value));
      });
      syncSelectionUI();
    });
  }

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") return;
    if (deleteModal && !deleteModal.hidden) closeDeleteModal();
    if (bulkModal && !bulkModal.hidden) closeBulkModal();
    if (retryAllModal && !retryAllModal.hidden) closeRetryAllModal();
  });

  document.addEventListener("click", function (event) {
    const deleteTrigger = event.target.closest("[data-queue-delete-open]");
    if (deleteTrigger) {
      event.preventDefault();
      openDeleteModal(deleteTrigger);
      return;
    }
    if (event.target.closest("[data-queue-bulk-delete-open]")) {
      event.preventDefault();
      openBulkModal();
      return;
    }
    if (event.target.closest("[data-queue-retry-all-open]")) {
      event.preventDefault();
      openRetryAllModal();
    }
  });

  const STATUS_BADGES = {
    queued: "badge-info",
    downloading: "badge-info",
    waiting_import: "badge-warning",
    importing: "badge-accent",
    completed: "badge-success",
    skipped: "badge-warning",
    failed: "badge-danger",
  };

  function cell(text, className) {
    return window.PreservarrUtils.createCell(text, {
      className: className,
    });
  }

  function buildRow(item) {
    const tr = document.createElement("tr");
    tr.setAttribute("data-queue-row-id", String(item.id));

    const selectCell = document.createElement("td");
    selectCell.className = "select-col";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.setAttribute("data-queue-select", "");
    checkbox.value = String(item.id);
    checkbox.checked = selected.has(String(item.id));
    checkbox.addEventListener("change", function () {
      if (checkbox.checked) selected.add(String(item.id));
      else selected.delete(String(item.id));
      syncSelectionUI();
    });
    selectCell.appendChild(checkbox);

    const releaseCell = document.createElement("td");
    const title = document.createElement("div");
    title.className = "cell-main";
    title.textContent = item.title;
    const game = document.createElement("div");
    game.className = "cell-sub";
    game.textContent = item.game || "";
    releaseCell.appendChild(title);
    releaseCell.appendChild(game);

    const statusCell = document.createElement("td");
    const badge = document.createElement("span");
    badge.className =
      "badge " + (STATUS_BADGES[item.status] || "badge-muted");
    badge.textContent = window.PreservarrT(
      item.status_label || item.status
    );
    statusCell.appendChild(badge);

    const progressCell = document.createElement("td");
    const wrap = document.createElement("div");
    wrap.className = "progress-cell";
    const progress = document.createElement("div");
    progress.className = "progress";
    const fill = document.createElement("span");
    fill.style.width = Math.max(0, Math.min(100, Number(item.progress || 0))) + "%";
    progress.appendChild(fill);
    const label = document.createElement("small");
    label.textContent = (item.progress || 0) + "%";
    wrap.appendChild(progress);
    wrap.appendChild(label);
    progressCell.appendChild(wrap);

    const imported = item.imported_at
      ? new Date(item.imported_at).toLocaleString()
      : "—";

    const actions = document.createElement("td");
    actions.className = "actions";
    const actionWrap = document.createElement("div");
    actionWrap.className = "table-actions";
    if (item.status === "failed" && item.retry_url) {
      const retryForm = document.createElement("form");
      retryForm.method = "post";
      retryForm.action = item.retry_url;
      const token = document.createElement("input");
      token.type = "hidden";
      token.name = "csrfmiddlewaretoken";
      token.value = csrfToken;
      const next = document.createElement("input");
      next.type = "hidden";
      next.name = "next";
      next.value = returnUrl;
      const retryButton = document.createElement("button");
      retryButton.type = "submit";
      retryButton.className = "icon-btn icon-action";
      retryButton.setAttribute("data-tooltip", window.PreservarrT("Retry"));
      retryButton.setAttribute("aria-label", window.PreservarrT("Retry"));
      retryButton.innerHTML =
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
        'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" ' +
        'aria-hidden="true"><path d="M20 11a8 8 0 1 0-2.3 5.7"/>' +
        '<path d="M20 4v7h-7"/></svg>';
      retryForm.appendChild(token);
      retryForm.appendChild(next);
      retryForm.appendChild(retryButton);
      actionWrap.appendChild(retryForm);
    }
    const link = document.createElement("button");
    link.type = "button";
    link.className = "icon-btn icon-action danger";
    link.setAttribute("data-queue-delete-open", "");
    link.setAttribute("data-delete-url", item.delete_url);
    link.setAttribute("data-item-title", item.title);
    link.setAttribute("data-tooltip", window.PreservarrT("Delete"));
    link.setAttribute("aria-label", window.PreservarrT("Delete"));
    link.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" ' +
      'aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13' +
      'M10 11v5M14 11v5"/></svg>';
    actionWrap.appendChild(link);
    actions.appendChild(actionWrap);

    tr.appendChild(selectCell);
    tr.appendChild(releaseCell);
    tr.appendChild(cell(item.client || ""));
    tr.appendChild(statusCell);
    tr.appendChild(progressCell);
    tr.appendChild(
      cell(
        window.PreservarrUtils.formatBytes(item.size_bytes, "—"),
        "nowrap"
      )
    );
    tr.appendChild(cell(imported, "nowrap"));
    const errorCell = document.createElement("td");
    const errorText = document.createElement("div");
    errorText.textContent = item.error || "—";
    errorCell.appendChild(errorText);
    if (item.retry_label) {
      const retryText = document.createElement("div");
      retryText.className = "cell-sub";
      retryText.textContent = item.retry_label;
      errorCell.appendChild(retryText);
    }
    tr.appendChild(errorCell);
    tr.appendChild(actions);
    return tr;
  }

  function pageUrl(page) {
    const url = new URL(window.location.href);
    if (page <= 1) url.searchParams.delete("page");
    else url.searchParams.set("page", String(page));
    return url.pathname + url.search;
  }

  function updatePagination(payload) {
    const count = Number(payload.count || 0);
    const page = Number(payload.page || 1);
    const pages = Number(payload.pages || 1);
    const resultCount = root.querySelector(".result-count");
    if (resultCount) {
      resultCount.textContent = window.PreservarrFormat(
        window.PreservarrN("%(count)s item", "%(count)s items", count),
        { count: count }
      );
    }
    const pagination = root.querySelector("[data-queue-pagination]");
    if (!pagination) return;
    pagination.classList.toggle("is-hidden", pages <= 1);
    const summary = pagination.querySelector(
      "[data-queue-pagination-summary]"
    );
    if (summary) {
      summary.textContent = window.PreservarrFormat(
        window.PreservarrN(
          "Page %(page)s of %(total)s · %(count)s item",
          "Page %(page)s of %(total)s · %(count)s items",
          count
        ),
        { page: page, total: pages, count: count }
      );
    }
    const previous = pagination.querySelector("[data-queue-prev]");
    const next = pagination.querySelector("[data-queue-next]");
    if (previous) {
      previous.href = pageUrl(page - 1);
      previous.classList.toggle("disabled", page <= 1);
      previous.setAttribute("aria-disabled", page <= 1 ? "true" : "false");
    }
    if (next) {
      next.href = pageUrl(page + 1);
      next.classList.toggle("disabled", page >= pages);
      next.setAttribute("aria-disabled", page >= pages ? "true" : "false");
    }
  }

  function render(payload) {
    const items = payload.items || [];
    const visibleIds = new Set(
      items.map(function (item) {
        return String(item.id);
      })
    );
    selected.forEach(function (id) {
      if (!visibleIds.has(id)) selected.delete(id);
    });
    rows.replaceChildren();
    items.forEach(function (item) {
      rows.appendChild(buildRow(item));
    });
    if (results) results.classList.toggle("is-hidden", items.length === 0);
    if (empty) empty.classList.toggle("is-hidden", items.length !== 0);
    updatePagination(payload);
    syncSelectionUI();
  }

  const source = window.PreservarrEvents.create(eventsUrl);
  source.addEventListener("snapshot", function (event) {
    try {
      render(JSON.parse(event.data));
    } catch (error) {
      /* Keep the last good state. */
    }
  });
})();

(function () {
  "use strict";

  const modal = document.querySelector("[data-release-modal]");
  const template = document.getElementById("release-search-template");
  if (!modal || !template || !window.PreservarrReleaseSearchView) return;

  const content = modal.querySelector("[data-release-content]");
  const title = modal.querySelector("[data-release-title]");
  const closeButtons = modal.querySelectorAll("[data-release-close]");
  let handle = null;
  let trigger = null;

  function closeModal() {
    modal.hidden = true;
    if (handle) {
      handle.close();
      handle = null;
    }
    if (trigger) {
      trigger.disabled = false;
      trigger = null;
    }
    content.replaceChildren();
  }

  async function openModal(button) {
    closeModal();
    trigger = button;
    button.disabled = true;
    modal.hidden = false;
    if (title) {
      title.textContent =
        button.getAttribute("data-game-title") ||
        window.PreservarrT("Interactive search");
    }
    const fragment = template.content.cloneNode(true);
    content.replaceChildren(fragment);
    const root = content.querySelector("[data-release-search]");
    const current = root.querySelector("[data-search-current]");
    try {
      const response = await fetch(button.getAttribute("data-start-url"), {
        headers: { "X-Requested-With": "XMLHttpRequest" },
      });
      if (!response.ok) throw new Error("Could not start the search.");
      const data = await response.json();
      handle = window.PreservarrReleaseSearchView(root, {
        statusUrl: data.status_url,
        eventsUrl: data.events_url,
        downloadUrl: data.download_url,
        cancelUrl: data.cancel_url,
        jobId: data.job_id,
        gameId: button.getAttribute("data-game-id") || "",
      });
    } catch (error) {
      if (current) current.textContent = error.message;
    }
  }

  document.addEventListener("click", function (event) {
    const open = event.target.closest("[data-release-open]");
    if (open) {
      event.preventDefault();
      openModal(open);
      return;
    }
    if (event.target.closest("[data-release-close]")) {
      event.preventDefault();
      closeModal();
    }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !modal.hidden) closeModal();
  });
})();

(function () {
  "use strict";

  document.querySelectorAll("form[data-auto-search-form]").forEach(function (form) {
    form.addEventListener("submit", function () {
      const row = form.closest("[data-game-row]");
      const scope = row || form;
      scope.querySelectorAll("button, a.icon-btn").forEach(function (element) {
        element.classList.add("is-disabled");
        if (element.tagName === "BUTTON") element.disabled = true;
      });
    });
  });

  const root = document.querySelector("[data-games-live]");
  if (!root || !window.EventSource || !window.PreservarrEvents) return;
  const rows = Array.from(root.querySelectorAll("[data-game-row]"));
  if (!rows.length) return;
  const activeFilter = root.getAttribute("data-active-filter") || "all";
  const ids = rows.map(function (row) {
    return row.getAttribute("data-game-row");
  });
  const base = root.getAttribute("data-events-url");

  function matchesFilter(game) {
    if (activeFilter === "owned") return game.status === "owned";
    if (activeFilter === "missing") return game.status === "missing";
    if (activeFilter === "downloading") {
      return game.status === "downloading";
    }
    if (activeFilter === "unverified") {
      return (
        Number(game.file_count || 0) > 0 &&
        ["invalid", "partial", "unverified", "unsupported"].includes(
          game.verification_status
        )
      );
    }
    return true;
  }
  const source = window.PreservarrEvents.create(
    base + (base.includes("?") ? "&" : "?") + "ids=" + ids.join(",")
  );
  source.addEventListener("snapshot", function (event) {
    let payload;
    try {
      payload = JSON.parse(event.data);
    } catch (error) {
      return;
    }
    const counts = payload.counts || {};
    Object.keys(counts).forEach(function (key) {
      document.querySelectorAll(
        '[data-game-count="' + key + '"]'
      ).forEach(function (element) {
        element.textContent = String(counts[key]);
      });
      document.querySelectorAll(
        '[data-game-option="' + key + '"]'
      ).forEach(function (element) {
        element.textContent =
          (element.getAttribute("data-game-label") || "") +
          " (" + counts[key] + ")";
      });
    });
    const total = Number(counts.total || 0);
    const owned = Number(counts.owned || 0);
    const meter = document.querySelector("[data-game-progress]");
    if (meter) {
      meter.style.width =
        (total ? Math.round((owned / total) * 100) : 0) + "%";
    }
    (payload.games || []).forEach(function (game) {
      const badge = root.querySelector(
        '[data-game-badge="' + game.id + '"]'
      );
      if (badge) {
        badge.className = "badge badge-" + game.status_badge;
        badge.textContent = window.PreservarrT(game.status_label);
      }
      const files = root.querySelector(
        '[data-game-files="' + game.id + '"]'
      );
      if (files) files.textContent = String(game.file_count);
      const actions = root.querySelector(
        '[data-game-actions="' + game.id + '"]'
      );
      if (actions) {
        const disabled =
          Number(game.file_count) > 0 || game.status === "downloading";
        actions.querySelectorAll("button, a").forEach(function (element) {
          element.classList.toggle("is-disabled", disabled);
          if (element.tagName === "BUTTON") {
            element.disabled = disabled;
          } else if (disabled) {
            element.setAttribute("aria-disabled", "true");
          } else {
            element.removeAttribute("aria-disabled");
          }
        });
      }
      if (!matchesFilter(game)) {
        const row = root.querySelector(
          '[data-game-row="' + game.id + '"]'
        );
        if (row) row.remove();
      }
    });
  });
})();

(function () {
  "use strict";

  const root = document.querySelector("[data-platform-index-live]");
  if (!root || !window.EventSource || !window.PreservarrEvents) return;
  const cards = Array.from(root.querySelectorAll("[data-platform-card]"));
  if (!cards.length) return;
  const ids = cards.map(function (card) {
    return card.getAttribute("data-platform-card");
  });
  const base = root.getAttribute("data-events-url");
  const source = window.PreservarrEvents.create(
    base + (base.includes("?") ? "&" : "?") + "ids=" + ids.join(",")
  );
  source.addEventListener("snapshot", function (event) {
    let payload;
    try {
      payload = JSON.parse(event.data);
    } catch (error) {
      return;
    }
    (payload.platforms || []).forEach(function (platform) {
      const card = root.querySelector(
        '[data-platform-card="' + platform.id + '"]'
      );
      if (!card) return;
      ["owned", "game", "missing", "downloading", "incomplete"].forEach(function (key) {
        const element = card.querySelector(
          '[data-platform-count="' + key + '"]'
        );
        if (element) {
          element.textContent = String(platform[key + "_count"] || 0);
        }
      });
      const total = Number(platform.game_count || 0);
      const owned = Number(platform.owned_count || 0);
      const progress = card.querySelector("[data-platform-progress]");
      if (progress) {
        progress.style.width =
          (total ? Math.round((owned / total) * 100) : 0) + "%";
      }
      const title = card.querySelector("[data-platform-title]");
      if (title) {
        title.title = owned + " of " + total + " owned";
      }
      const missing = card.querySelector("[data-platform-missing]");
      const downloading = card.querySelector("[data-platform-downloading]");
      const incomplete = card.querySelector("[data-platform-incomplete]");
      if (missing) missing.hidden = !Number(platform.missing_count || 0);
      if (downloading) {
        downloading.hidden = !Number(platform.downloading_count || 0);
      }
      if (incomplete) {
        incomplete.hidden = !Number(platform.incomplete_count || 0);
      }
    });
  });
})();

(function () {
  "use strict";

  const modal = document.querySelector("[data-game-edit-modal]");
  if (!modal) return;

  function close() {
    if (window.location.pathname.endsWith("/edit/")) {
      window.location.href = modal.getAttribute("data-detail-url");
      return;
    }
    modal.hidden = true;
    const url = new URL(window.location.href);
    if (url.searchParams.get("edit") === "1") {
      url.searchParams.delete("edit");
      window.history.replaceState({}, "", url);
    }
  }

  document.querySelectorAll("[data-game-edit-open]").forEach(function (link) {
    link.addEventListener("click", function (event) {
      event.preventDefault();
      modal.hidden = false;
    });
  });
  modal.querySelectorAll("[data-game-edit-close]").forEach(function (button) {
    button.addEventListener("click", close);
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !modal.hidden) close();
  });
})();

(function () {
  "use strict";

  const menus = Array.from(document.querySelectorAll("[data-action-menu]"));
  if (!menus.length) return;

  function resetPanel(panel) {
    if (!panel) return;
    panel.style.position = "";
    panel.style.left = "";
    panel.style.top = "";
    panel.style.right = "";
  }

  function close(menu) {
    const panel = menu.querySelector("[data-action-menu-panel]");
    const toggle = menu.querySelector("[data-action-menu-toggle]");
    if (panel) {
      panel.hidden = true;
      resetPanel(panel);
    }
    if (toggle) toggle.setAttribute("aria-expanded", "false");
  }

  function positionPanel(toggle, panel) {
    const toggleRect = toggle.getBoundingClientRect();
    const panelRect = panel.getBoundingClientRect();
    const margin = 8;
    if (
      panelRect.left >= margin &&
      panelRect.right <= window.innerWidth - margin
    ) {
      return;
    }
    panel.style.position = "fixed";
    panel.style.right = "auto";
    panel.style.top = toggleRect.bottom + 6 + "px";
    let left = toggleRect.left;
    if (left + panelRect.width > window.innerWidth - margin) {
      left = window.innerWidth - panelRect.width - margin;
    }
    if (left < margin) left = margin;
    panel.style.left = left + "px";
  }

  menus.forEach(function (menu) {
    const toggle = menu.querySelector("[data-action-menu-toggle]");
    const panel = menu.querySelector("[data-action-menu-panel]");
    if (!toggle || !panel) return;
    toggle.addEventListener("click", function (event) {
      event.stopPropagation();
      const willOpen = panel.hidden;
      menus.forEach(close);
      panel.hidden = !willOpen;
      toggle.setAttribute("aria-expanded", willOpen ? "true" : "false");
      if (willOpen) positionPanel(toggle, panel);
    });
    menu.querySelectorAll(".action-menu-item").forEach(function (item) {
      item.addEventListener("click", function () {
        close(menu);
      });
    });
  });

  document.addEventListener("click", function (event) {
    if (!event.target.closest("[data-action-menu]")) {
      menus.forEach(close);
    }
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") menus.forEach(close);
  });
  window.addEventListener("scroll", function () {
    menus.forEach(close);
  }, true);
  window.addEventListener("resize", function () {
    menus.forEach(close);
  });
})();

(function () {
  "use strict";

  const root = document.querySelector("[data-game-filters]");
  if (!root) return;
  const key = "preservarr:platform-filters:" + root.getAttribute(
    "data-game-filters"
  );

  function read() {
    try {
      return JSON.parse(window.localStorage.getItem(key) || "null");
    } catch (error) {
      return null;
    }
  }

  function save(status, query, region) {
    try {
      window.localStorage.setItem(
        key,
        JSON.stringify({
          status: status || "all",
          q: query || "",
          region: region || "",
        })
      );
    } catch (error) {
      /* Storage may be disabled; filters simply will not persist. */
    }
  }

  function stateFromUrl(value) {
    const url = new URL(value, window.location.href);
    return {
      status: url.searchParams.get("status") || "all",
      q: url.searchParams.get("q") || "",
      region: url.searchParams.get("region") || "",
    };
  }

  function saveForm(form) {
    const data = new FormData(form);
    save(
      String(data.get("status") || "all"),
      String(data.get("q") || ""),
      String(data.get("region") || "")
    );
  }

  const params = new URLSearchParams(window.location.search);
  const hasFilter =
    params.has("status") || params.has("q") || params.has("region");
  if (!hasFilter) {
    const saved = read();
    if (
      saved &&
      (saved.q ||
        (saved.status && saved.status !== "all") ||
        saved.region)
    ) {
      const target = new URL(window.location.href);
      if (saved.status && saved.status !== "all") {
        target.searchParams.set("status", saved.status);
      } else {
        target.searchParams.delete("status");
      }
      if (saved.q) target.searchParams.set("q", saved.q);
      else target.searchParams.delete("q");
      if (saved.region) target.searchParams.set("region", saved.region);
      else target.searchParams.delete("region");
      window.location.replace(target.toString());
      return;
    }
  } else {
    save(
      params.get("status") || "all",
      params.get("q") || "",
      params.get("region") || ""
    );
  }

  root.querySelectorAll("a[href]").forEach(function (link) {
    link.addEventListener("click", function () {
      const state = stateFromUrl(link.href);
      save(state.status, state.q, state.region);
    });
  });

  const searchForm = root.querySelector("form.filter-search");
  if (searchForm) {
    searchForm.addEventListener("submit", function () {
      saveForm(searchForm);
    });
  }

  const selectForm = root.querySelector("form.filter-selects");
  if (selectForm) {
    selectForm.addEventListener("submit", function () {
      saveForm(selectForm);
    });
  }
})();

(function () {
  "use strict";

  const root = document.querySelector("[data-import-live]");
  if (!root) return;
  const rows = root.querySelector("[data-import-rows]");
  const bar = root.querySelector("[data-import-bar]");
  const message = root.querySelector("[data-import-message]");
  const errorBox = root.querySelector("[data-import-error]");
  const errorText = root.querySelector("[data-import-error-text]");
  const count = root.querySelector("[data-import-progress]");
  const status = root.querySelector("[data-import-status]");
  const submit = document.querySelector("[data-import-submit]");
  const eventsUrl = root.getAttribute("data-events-url");
  const statusUrl = root.getAttribute("data-status-url");
  const jobUrl = root.getAttribute("data-job-url") || "";
  const pagination = root.querySelector("[data-import-pagination]");
  const pageSummary = root.querySelector("[data-import-page-summary]");
  const previousPage = root.querySelector("[data-import-prev]");
  const nextPage = root.querySelector("[data-import-next]");
  const filterQuery = root.querySelector("[data-import-filter-q]");
  const filterStatus = root.querySelector("[data-import-filter-status]");
  const filterPlatform = root.querySelector("[data-import-filter-platform]");
  const counterValues = root.querySelectorAll("strong[data-import-count]");
  const BADGES = {
    ready: "badge-muted",
    duplicate: "badge-muted",
    imported: "badge-success",
    skipped: "badge-warning",
    unmatched: "badge-muted",
    failed: "badge-danger",
    moved: "badge-muted",
    renamed: "badge-muted",
  };
  let source = null;
  let currentPage = 1;
  let pollTimer = null;

  function label(value) {
    const text = String(value || "");
    return window.PreservarrT(
      text.charAt(0).toUpperCase() + text.slice(1)
    );
  }

  function cell(text) {
    return window.PreservarrUtils.createCell(text, { fallback: "—" });
  }

  function filterParams() {
    const params = new URLSearchParams();
    if (filterQuery && filterQuery.value.trim()) {
      params.set("q", filterQuery.value.trim());
    }
    if (filterStatus && filterStatus.value) {
      params.set("status", filterStatus.value);
    }
    if (filterPlatform && filterPlatform.value) {
      params.set("platform", filterPlatform.value);
    }
    return params;
  }

  function endpointUrl(base, page) {
    const url = new URL(base, window.location.href);
    url.searchParams.set("item_page", String(page));
    filterParams().forEach(function (value, key) {
      url.searchParams.set(key, value);
    });
    return url.pathname + url.search;
  }

  function pageUrl(page) {
    return endpointUrl(jobUrl, page);
  }

  function updatePagination(data) {
    const page = Number(data.item_page || 1);
    const pages = Number(data.item_pages || 1);
    const total = Number(data.item_count || 0);
    if (pagination) pagination.classList.toggle("is-hidden", pages <= 1);
    if (pageSummary) {
      pageSummary.textContent = window.PreservarrFormat(
        window.PreservarrN(
          "Page %(page)s of %(pages)s · %(count)s result",
          "Page %(page)s of %(pages)s · %(count)s results",
          total
        ),
        { page: page, pages: pages, count: total }
      );
    }
    if (previousPage) {
      previousPage.href = pageUrl(page - 1);
      previousPage.classList.toggle("disabled", page <= 1);
      previousPage.setAttribute("aria-disabled", page <= 1 ? "true" : "false");
    }
    if (nextPage) {
      nextPage.href = pageUrl(page + 1);
      nextPage.classList.toggle("disabled", page >= pages);
      nextPage.setAttribute("aria-disabled", page >= pages ? "true" : "false");
    }
  }

  function render(data) {
    currentPage = Number(data.item_page || 1);
    const percent = Number(data.percent || 0);
    const failed = data.status === "error" || data.status === "cancelled";
    if (bar) bar.style.width = percent + "%";
    if (message) {
      message.textContent = data.message || "";
      message.hidden =
        failed ||
        ![
          "queued",
          "running",
          "waiting",
        ].includes(String(data.status || ""));
    }
    if (errorBox) errorBox.hidden = !failed;
    if (errorText) {
      errorText.textContent = failed ? (data.message || "—") : "";
    }
    if (count) {
      count.textContent =
        Number(data.current || 0) +
        " " +
        window.PreservarrT("of") +
        " " +
        Number(data.total || 0);
    }
    const counts = data.counts || {};
    counterValues.forEach(function (element) {
      const key = element.getAttribute("data-import-count");
      element.textContent = String(Number(counts[key] || 0));
    });
    if (status) {
      status.textContent = label(data.status_label || data.status);
    }
    if (rows) {
      rows.replaceChildren();
      (data.items || []).forEach(function (item) {
        const tr = document.createElement("tr");
        tr.appendChild(cell(item.file));
        tr.appendChild(cell(item.destination));
        tr.appendChild(cell(item.game));
        tr.appendChild(cell(item.platform));
        const statusCell = document.createElement("td");
        const badge = document.createElement("span");
        badge.className =
          "badge " + (BADGES[item.status] || "badge-muted");
        badge.textContent = label(item.status);
        statusCell.appendChild(badge);
        tr.appendChild(statusCell);
        tr.appendChild(cell(item.message));
        rows.appendChild(tr);
      });
    }
    if (submit) submit.disabled = !data.finished;
    updatePagination(data);
    if (window.history && window.history.replaceState && jobUrl) {
      window.history.replaceState(null, "", pageUrl(currentPage));
    }
    if (data.finished && source) {
      window.PreservarrEvents.close(source);
      source = null;
    }
  }

  function handleSnapshot(event) {
    try {
      render(JSON.parse(event.data));
    } catch (error) {
      /* Keep the last good state. */
    }
  }

  function connect() {
    if (source) {
      window.PreservarrEvents.close(source);
      source = null;
    }
    if (!eventsUrl || !window.EventSource || !window.PreservarrEvents) {
      return false;
    }
    source = window.PreservarrEvents.create(
      endpointUrl(eventsUrl, currentPage)
    );
    source.addEventListener("snapshot", handleSnapshot);
    return true;
  }

  async function poll() {
    if (pollTimer) window.clearTimeout(pollTimer);
    let delay = 1500;
    try {
      const response = await fetch(endpointUrl(statusUrl, currentPage));
      if (response.ok) {
        const data = await response.json();
        render(data);
        if (data.finished) return;
      } else {
        delay = 3000;
      }
    } catch (error) {
      delay = 3000;
    }
    pollTimer = window.setTimeout(poll, delay);
  }

  function refreshFilters() {
    currentPage = 1;
    if (connect()) return;
    if (statusUrl) poll();
  }

  connect();
  if (!source && statusUrl) poll();

  let filterTimer = null;
  function scheduleFilterRefresh() {
    if (filterTimer) window.clearTimeout(filterTimer);
    filterTimer = window.setTimeout(refreshFilters, 250);
  }
  if (filterQuery) filterQuery.addEventListener("input", scheduleFilterRefresh);
  if (filterStatus) filterStatus.addEventListener("change", refreshFilters);
  if (filterPlatform) {
    filterPlatform.addEventListener("change", refreshFilters);
  }
})();

(function () {
  "use strict";

  const root = document.querySelector("[data-games-live]");
  if (!root) return;
  const bar = root.querySelector("[data-games-bulk-bar]");
  const countLabel = root.querySelector("[data-games-selected-count]");
  const selectAll = root.querySelector("[data-games-select-all]");
  const monitorForm = root.querySelector(
    "[data-games-bulk-monitor-form]"
  );
  const monitorIds = root.querySelector("[data-games-bulk-monitor-ids]");
  const statusForm = root.querySelector("[data-games-bulk-status-form]");
  const statusIds = root.querySelector("[data-games-bulk-status-ids]");
  const filesModal = document.querySelector(
    "[data-games-bulk-files-modal]"
  );
  const filesForm = filesModal
    ? filesModal.querySelector("[data-games-bulk-files-form]")
    : null;
  const filesIds = filesModal
    ? filesModal.querySelector("[data-games-bulk-files-ids]")
    : null;
  const filesCount = filesModal
    ? filesModal.querySelector("[data-games-bulk-files-count]")
    : null;
  const modal = document.querySelector("[data-games-bulk-delete-modal]");
  const modalForm = modal
    ? modal.querySelector("[data-games-bulk-delete-form]")
    : null;
  const modalIds = modal
    ? modal.querySelector("[data-games-bulk-delete-ids]")
    : null;
  const modalCount = modal
    ? modal.querySelector("[data-games-bulk-delete-count]")
    : null;
  const selected = new Set();

  function boxes() {
    return Array.from(root.querySelectorAll("[data-game-select]"));
  }

  function sync() {
    window.PreservarrUtils.syncSelection({
      selected: selected,
      bar: bar,
      countLabel: countLabel,
      selectAll: selectAll,
      boxes: boxes(),
    });
  }

  function closeModal() {
    if (modal) modal.hidden = true;
  }

  function openModal() {
    if (!modal || !modalForm || !modalIds || !selected.size) return;
    window.PreservarrUtils.fillHiddenIds(modalIds, selected);
    if (modalCount) {
      modalCount.textContent =
        selected.size + " " + window.PreservarrT("selected");
    }
    const next = modal.querySelector("[data-games-bulk-delete-next]");
    if (next) next.value = window.location.pathname + window.location.search;
    modal.hidden = false;
  }

  root.addEventListener("change", function (event) {
    const box = event.target;
    if (box === selectAll) {
      boxes().forEach(function (item) {
        item.checked = selectAll.checked;
        if (selectAll.checked) selected.add(String(item.value));
        else selected.delete(String(item.value));
      });
      sync();
    } else if (box.matches("[data-game-select]")) {
      if (box.checked) selected.add(String(box.value));
      else selected.delete(String(box.value));
      sync();
    }
  });

  if (monitorForm && monitorIds) {
    monitorForm.addEventListener("submit", function () {
      window.PreservarrUtils.fillHiddenIds(monitorIds, selected);
    });
  }
  if (statusForm && statusIds) {
    statusForm.addEventListener("submit", function () {
      window.PreservarrUtils.fillHiddenIds(statusIds, selected);
    });
  }
  function closeFilesModal() {
    if (filesModal) filesModal.hidden = true;
  }

  function openFilesModal() {
    if (!filesModal || !filesForm || !filesIds || !selected.size) return;
    window.PreservarrUtils.fillHiddenIds(filesIds, selected);
    if (filesCount) {
      filesCount.textContent =
        selected.size + " " + window.PreservarrT("selected");
    }
    const next = filesModal.querySelector("[data-games-bulk-files-next]");
    if (next) next.value = window.location.pathname + window.location.search;
    filesModal.hidden = false;
  }

  const openFilesButton = root.querySelector(
    "[data-games-bulk-files-open]"
  );
  if (openFilesButton) {
    openFilesButton.addEventListener("click", openFilesModal);
  }
  if (filesModal) {
    filesModal
      .querySelectorAll("[data-games-bulk-files-close]")
      .forEach(function (button) {
        button.addEventListener("click", closeFilesModal);
      });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !filesModal.hidden) closeFilesModal();
    });
  }

  const openButton = root.querySelector("[data-games-bulk-delete-open]");
  if (openButton) openButton.addEventListener("click", openModal);
  if (modal) {
    modal.querySelectorAll("[data-games-bulk-delete-close]").forEach(
      function (button) {
        button.addEventListener("click", closeModal);
      }
    );
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !modal.hidden) closeModal();
    });
  }

  const tbody = root.querySelector("[data-game-rows]");
  if (tbody && window.MutationObserver) {
    new MutationObserver(function () {
      const visible = new Set(
        boxes().map(function (box) {
          return String(box.value);
        })
      );
      selected.forEach(function (id) {
        if (!visible.has(id)) selected.delete(id);
      });
      sync();
    }).observe(tbody, { childList: true, subtree: true });
  }
})();

(function () {
  "use strict";

  const modal = document.querySelector("[data-game-delete-modal]");
  if (!modal) return;

  function close() {
    modal.hidden = true;
  }

  document.querySelectorAll("[data-game-delete-open]").forEach(function (button) {
    button.addEventListener("click", function () {
      modal.hidden = false;
    });
  });
  modal.querySelectorAll("[data-game-delete-close]").forEach(function (button) {
    button.addEventListener("click", close);
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !modal.hidden) close();
  });
})();

(function () {
  "use strict";

  const modal = document.querySelector("[data-file-delete-modal]");
  if (!modal) return;
  const form = modal.querySelector("[data-file-delete-form]");
  const name = modal.querySelector("[data-file-delete-name]");

  function close() {
    modal.hidden = true;
  }

  document.querySelectorAll("[data-file-delete-open]").forEach(function (link) {
    link.addEventListener("click", function (event) {
      event.preventDefault();
      if (form) form.action = link.getAttribute("data-delete-url") || "";
      if (name) name.textContent = link.getAttribute("data-file-name") || "";
      modal.hidden = false;
    });
  });
  modal.querySelectorAll("[data-file-delete-close]").forEach(function (button) {
    button.addEventListener("click", close);
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !modal.hidden) close();
  });
})();

(function () {
  "use strict";

  const modal = document.querySelector("[data-folder-modal]");
  const trigger = document.querySelector("[data-folder-browse]");
  if (!modal || !trigger) return;

  const input = document.querySelector('input[name="path"]');
  const endpoint = trigger.getAttribute("data-browse-url");
  const fallbackError = modal.getAttribute("data-error-fallback") || "";
  const networkError = modal.getAttribute("data-error-network") || "";
  const current = modal.querySelector("[data-folder-current]");
  const rootsBox = modal.querySelector("[data-folder-roots]");
  const list = modal.querySelector("[data-folder-list]");
  const empty = modal.querySelector("[data-folder-empty]");
  const loading = modal.querySelector("[data-folder-loading]");
  const error = modal.querySelector("[data-folder-error]");
  const up = modal.querySelector("[data-folder-up]");
  const select = modal.querySelector("[data-folder-select]");
  const breadcrumbs = modal.querySelector("[data-folder-breadcrumbs]");
  const selection = modal.querySelector("[data-folder-selection]");
  const filter = modal.querySelector("[data-folder-filter]");

  let currentPath = "";
  let currentParent = "";

  function clear(element) {
    if (element) element.replaceChildren();
  }

  function showError(message) {
    if (!error) return;
    error.textContent = message || "";
    error.hidden = !message;
  }

  function renderRoots(roots) {
    clear(rootsBox);
    (roots || []).forEach(function (root) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn btn-ghost btn-sm";
      button.textContent = root.name;
      button.title = root.path;
      button.addEventListener("click", function () {
        load(root.path);
      });
      rootsBox.appendChild(button);
    });
  }

  function renderBreadcrumbs(crumbs) {
    clear(breadcrumbs);
    (crumbs || []).forEach(function (crumb, index) {
      if (index) {
        const separator = document.createElement("span");
        separator.className = "folder-browser-separator";
        separator.textContent = "/";
        breadcrumbs.appendChild(separator);
      }
      const button = document.createElement("button");
      button.type = "button";
      button.className = "folder-browser-crumb";
      button.textContent = crumb.name;
      button.title = crumb.path;
      if (index === crumbs.length - 1) {
        button.classList.add("is-current");
        button.setAttribute("aria-current", "true");
      }
      button.addEventListener("click", function () {
        load(crumb.path);
      });
      breadcrumbs.appendChild(button);
    });
  }

  function applyFilter() {
    const term = filter ? filter.value.trim().toLowerCase() : "";
    let visible = 0;
    Array.from(list ? list.children : []).forEach(function (item) {
      const matches = !term || (item.dataset.name || "").includes(term);
      item.hidden = !matches;
      if (matches) visible += 1;
    });
    if (empty) empty.hidden = visible > 0;
  }

  function render(data) {
    currentPath = data.path || "";
    currentParent = data.parent || "";
    if (current) current.textContent = currentPath;
    if (selection) selection.textContent = currentPath || "—";
    if (up) up.disabled = !currentParent;
    if (select) select.disabled = !currentPath;
    renderRoots(data.roots);
    renderBreadcrumbs(data.breadcrumbs);
    showError("");

    clear(list);
    const directories = data.directories || [];
    directories.forEach(function (directory) {
      const item = document.createElement("li");
      item.dataset.name = directory.name.toLowerCase();
      const button = document.createElement("button");
      button.type = "button";
      button.className = "folder-browser-entry";
      button.title = directory.path;
      const icon = document.createElement("span");
      icon.className = "folder-browser-icon";
      icon.setAttribute("aria-hidden", "true");
      const name = document.createElement("span");
      name.className = "folder-browser-name";
      name.textContent = directory.name;
      const chevron = document.createElement("span");
      chevron.className = "folder-browser-chevron";
      chevron.setAttribute("aria-hidden", "true");
      chevron.textContent = "›";
      button.append(icon, name, chevron);
      button.addEventListener("click", function () {
        load(directory.path);
      });
      item.appendChild(button);
      list.appendChild(item);
    });
    if (filter) filter.value = "";
    applyFilter();
  }

  async function load(path) {
    if (loading) loading.hidden = false;
    if (empty) empty.hidden = true;
    showError("");
    try {
      const url = new URL(endpoint, window.location.href);
      if (path) url.searchParams.set("path", path);
      const response = await fetch(url, {
        headers: { Accept: "application/json" },
      });
      const data = await response.json().catch(function () {
        return {};
      });
      if (!response.ok) {
        currentPath = "";
        currentParent = "";
        if (current) current.textContent = "";
        if (selection) selection.textContent = "—";
        if (up) up.disabled = true;
        if (select) select.disabled = true;
        renderRoots(data.roots || []);
        renderBreadcrumbs([]);
        showError(data.error || fallbackError);
        return false;
      }
      render(data);
      return true;
    } catch (exception) {
      currentPath = "";
      currentParent = "";
      if (current) current.textContent = "";
      if (selection) selection.textContent = "—";
      if (up) up.disabled = true;
      if (select) select.disabled = true;
      renderBreadcrumbs([]);
      showError(networkError);
      return false;
    } finally {
      if (loading) loading.hidden = true;
    }
  }

  function close() {
    modal.hidden = true;
  }

  async function open() {
    modal.hidden = false;
    const requested = input ? input.value.trim() : "";
    const loaded = await load(requested);
    if (!loaded && requested) await load("");
  }

  trigger.addEventListener("click", open);
  modal.querySelectorAll("[data-folder-close]").forEach(function (button) {
    button.addEventListener("click", close);
  });
  if (up) {
    up.addEventListener("click", function () {
      if (currentParent) load(currentParent);
    });
  }
  if (filter) {
    filter.addEventListener("input", applyFilter);
  }
  if (select) {
    select.addEventListener("click", function () {
      if (!currentPath || !input) return;
      input.value = currentPath;
      close();
      input.focus();
    });
  }
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !modal.hidden) close();
  });
})();

(function () {
  "use strict";

  const platformFormModal = document.querySelector("[data-platform-form-modal]");
  if (platformFormModal) {
    const content = platformFormModal.querySelector("[data-platform-form-content]");
    let lastFocus = null;

    function enhance(scope) {
      if (window.PreservarrInitRegionPriority) {
        window.PreservarrInitRegionPriority(scope);
      }
      if (window.PreservarrInitRegionOverride) {
        window.PreservarrInitRegionOverride(scope);
      }
      if (window.PreservarrInitChdCodecs) {
        window.PreservarrInitChdCodecs(scope);
      }
      if (window.PreservarrInitPlatformImportOptions) {
        window.PreservarrInitPlatformImportOptions();
      }
    }

    function close() {
      platformFormModal.hidden = true;
      content.replaceChildren();
      document.body.classList.remove("modal-open");
      if (lastFocus && typeof lastFocus.focus === "function") lastFocus.focus();
      lastFocus = null;
    }

    async function open(url) {
      lastFocus = document.activeElement;
      platformFormModal.hidden = false;
      document.body.classList.add("modal-open");
      content.replaceChildren();
      try {
        const response = await fetch(
          url + (url.indexOf("?") === -1 ? "?" : "&") + "modal=1",
          { headers: { "X-Requested-With": "XMLHttpRequest" } }
        );
        if (response.redirected) {
          window.location.href = response.url;
          return;
        }
        content.innerHTML = await response.text();
        enhance(content);
        const field = content.querySelector(
          "input:not([type=hidden]), select, textarea"
        );
        if (field) field.focus();
      } catch (error) {
        window.location.href = url;
      }
    }

    document.addEventListener("click", function (event) {
      const link = event.target.closest("[data-platform-form-open]");
      if (!link) return;
      event.preventDefault();
      open(link.href);
    });

    platformFormModal.addEventListener("click", function (event) {
      if (event.target.closest("[data-platform-form-close]")) close();
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !platformFormModal.hidden) close();
    });

    content.addEventListener("submit", async function (event) {
      const form = event.target.closest("form[data-platform-form]");
      if (!form) return;
      event.preventDefault();
      const submit = form.querySelector('[type="submit"]');
      if (submit) submit.disabled = true;
      try {
        const response = await fetch(form.action, {
          method: "POST",
          body: new FormData(form),
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        if (response.redirected) {
          window.location.href = response.url;
          return;
        }
        const contentType = response.headers.get("content-type") || "";
        if (response.ok && contentType.indexOf("application/json") !== -1) {
          const payload = await response.json();
          if (payload.close) {
            close();
            window.location.reload();
            return;
          }
          if (payload.redirect) {
            window.location.href = payload.redirect;
            return;
          }
          window.location.reload();
          return;
        }
        content.innerHTML = await response.text();
        enhance(content);
      } catch (error) {
        form.submit();
      }
    });
  }
})();

(function () {
  "use strict";

  const root = document.querySelector("[data-bulk-root]");
  if (!root) return;

  const bar = root.querySelector("[data-bulk-bar]");
  const countLabel = root.querySelector("[data-bulk-count]");
  const selectAll = root.querySelector("[data-bulk-select-all]");
  const modal = document.querySelector("[data-bulk-modal]");
  const form = modal ? modal.querySelector("[data-bulk-form]") : null;
  const idsBox = modal ? modal.querySelector("[data-bulk-ids]") : null;
  const modalCount = modal
    ? modal.querySelector("[data-bulk-modal-count]")
    : null;
  const modalTitle = modal
    ? modal.querySelector("[data-bulk-title]")
    : null;
  const modalWarning = modal
    ? modal.querySelector("[data-bulk-warning]")
    : null;
  const modalConfirm = modal
    ? modal.querySelector("[data-bulk-confirm]")
    : null;
  const modalNext = modal
    ? modal.querySelector("[data-bulk-next]")
    : null;
  const selected = new Set();

  function boxes() {
    return Array.from(root.querySelectorAll("[data-bulk-select]"));
  }

  function sync() {
    window.PreservarrUtils.syncSelection({
      selected: selected,
      bar: bar,
      countLabel: countLabel,
      selectAll: selectAll,
      boxes: boxes(),
    });
  }

  function closeModal() {
    if (modal) modal.hidden = true;
  }

  function openModal(trigger) {
    if (!modal || !form || !idsBox || !selected.size) return;
    form.action = trigger.getAttribute("data-bulk-action") || "";
    window.PreservarrUtils.fillHiddenIds(idsBox, selected);
    if (modalTitle) {
      modalTitle.textContent =
        trigger.getAttribute("data-bulk-title") ||
        window.PreservarrT("Delete selected entries?");
    }
    if (modalWarning) {
      modalWarning.textContent =
        trigger.getAttribute("data-bulk-warning") ||
        window.PreservarrT("This action cannot be undone.");
    }
    if (modalConfirm) {
      modalConfirm.textContent =
        trigger.getAttribute("data-bulk-confirm") ||
        window.PreservarrT("Delete selected");
    }
    if (modalCount) {
      modalCount.textContent =
        selected.size + " " + window.PreservarrT("selected");
    }
    if (modalNext) {
      modalNext.value = window.location.pathname + window.location.search;
    }
    modal.hidden = false;
  }

  root.addEventListener("change", function (event) {
    const box = event.target;
    if (box === selectAll) {
      boxes().forEach(function (item) {
        item.checked = selectAll.checked;
        if (selectAll.checked) selected.add(String(item.value));
        else selected.delete(String(item.value));
      });
      sync();
      return;
    }
    if (box.matches("[data-bulk-select]")) {
      if (box.checked) selected.add(String(box.value));
      else selected.delete(String(box.value));
      sync();
    }
  });

  root.addEventListener("click", function (event) {
    const trigger = event.target.closest("[data-bulk-open]");
    if (trigger) openModal(trigger);
  });

  if (modal) {
    modal.addEventListener("click", function (event) {
      if (event.target.closest("[data-bulk-close]")) closeModal();
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !modal.hidden) closeModal();
    });
  }

  sync();
})();

(function () {
  "use strict";

  const modal = document.querySelector("[data-delete-modal]");
  if (!modal) return;

  const form = modal.querySelector("[data-delete-modal-form]");
  const title = modal.querySelector("[data-delete-modal-title]");
  const warning = modal.querySelector("[data-delete-modal-warning]");
  const name = modal.querySelector("[data-delete-modal-name]");
  const confirm = modal.querySelector("[data-delete-modal-confirm]");
  let lastFocus = null;

  function close() {
    modal.hidden = true;
    if (lastFocus && typeof lastFocus.focus === "function") lastFocus.focus();
    lastFocus = null;
  }

  function open(link) {
    if (!form) return;
    lastFocus = document.activeElement;
    form.action = link.getAttribute("data-delete-url") || link.href;
    if (title) {
      title.textContent =
        link.getAttribute("data-delete-title") ||
        window.PreservarrT("Delete this entry?");
    }
    if (warning) {
      warning.textContent =
        link.getAttribute("data-delete-warning") ||
        window.PreservarrT("This action cannot be undone.");
    }
    if (name) {
      name.textContent = link.getAttribute("data-delete-name") || "";
    }
    if (confirm) {
      confirm.textContent =
        link.getAttribute("data-delete-confirm") ||
        window.PreservarrT("Delete");
    }
    modal.hidden = false;
  }

  document.addEventListener("click", function (event) {
    const link = event.target.closest("[data-delete-modal-open]");
    if (!link) return;
    event.preventDefault();
    open(link);
  });

  modal.addEventListener("click", function (event) {
    if (event.target.closest("[data-delete-modal-close]")) close();
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !modal.hidden) close();
  });
})();

(function () {
  "use strict";

  const modal = document.querySelector("[data-romset-modal]");
  if (!modal) return;
  const form = modal.querySelector("[data-romset-modal-form]");
  const select = form.querySelector('select[name="set_layout"]');
  const platformLabel = modal.querySelector("[data-romset-platform]");
  const currentLayout = modal.querySelector("[data-romset-current-layout]");
  const currentVersion = modal.querySelector("[data-romset-current-version]");
  let lastFocus = null;

  function close() {
    modal.hidden = true;
    document.body.classList.remove("modal-open");
    if (lastFocus && typeof lastFocus.focus === "function") lastFocus.focus();
    lastFocus = null;
  }

  function open(trigger) {
    lastFocus = document.activeElement;
    form.action = trigger.getAttribute("data-layout-url") || "";
    const layout = trigger.getAttribute("data-set-layout") || "";
    const version = trigger.getAttribute("data-mame-version") || "—";
    select.value = layout;
    if (platformLabel) {
      platformLabel.textContent = trigger.getAttribute("data-platform-name") || "";
    }
    if (currentLayout) currentLayout.textContent = layout;
    if (currentVersion) currentVersion.textContent = version;
    modal.hidden = false;
    document.body.classList.add("modal-open");
    select.focus();
  }

  document.addEventListener("click", function (event) {
    const trigger = event.target.closest("[data-romset-layout-open]");
    if (!trigger) return;
    event.preventDefault();
    open(trigger);
  });

  modal.addEventListener("click", function (event) {
    if (event.target.closest("[data-romset-close]")) close();
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !modal.hidden) close();
  });
})();

(function () {
  "use strict";

  const modal = document.querySelector("[data-reset-modal]");
  if (!modal) return;
  const openButton = document.querySelector("[data-reset-open]");

  function close() {
    modal.hidden = true;
  }

  if (openButton) {
    openButton.addEventListener("click", function () {
      modal.hidden = false;
    });
  }
  modal.addEventListener("click", function (event) {
    if (event.target.closest("[data-reset-close]")) close();
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !modal.hidden) close();
  });
})();

(function () {
  "use strict";

  const url = document.body.getAttribute("data-live-stats-url");
  if (!url) return;

  const dashboard = document.querySelector("[data-dashboard-live]");
  const endpoint = dashboard
    ? url + (url.indexOf("?") === -1 ? "?" : "&") + "dashboard=1"
    : url;
  const POLL_MS = 15000;
  let timer = null;
  let refreshing = false;
  let revision = "";
  const lastPanels = {};

  function updateSidebar(data) {
    const count = Number(data.unmatched_files_count || 0);
    document.querySelectorAll("[data-unmatched-count]").forEach(function (el) {
      el.textContent = count > 99 ? "99+" : String(count);
      el.classList.toggle("is-hidden", count === 0);
    });
    const queueCount = Number(data.queue_active_count || 0);
    document.querySelectorAll("[data-queue-count]").forEach(function (el) {
      el.textContent = queueCount > 99 ? "99+" : String(queueCount);
      el.classList.toggle("is-hidden", queueCount === 0);
    });
  }

  function updateDashboard(stats) {
    if (!stats) return;

    document.querySelectorAll("[data-live-stat]").forEach(function (el) {
      const key = el.getAttribute("data-live-stat");
      if (!(key in stats)) return;
      el.textContent =
        key === "library_size"
          ? window.PreservarrUtils.formatBytes(stats[key])
          : String(stats[key]);
    });

    const fileLabel = document.querySelector("[data-live-file-label]");
    if (fileLabel) {
      fileLabel.textContent =
        Number(stats.file_count) === 1
          ? window.PreservarrT("ROM file")
          : window.PreservarrT("ROM files");
    }
    const gamesLabel = document.querySelector("[data-live-games-label]");
    if (gamesLabel) {
      gamesLabel.textContent =
        Number(stats.game_count) === 1
          ? window.PreservarrT("game")
          : window.PreservarrT("games");
    }

    const total = Number(stats.game_count || 0);
    const statuses = stats.statuses || {};
    document.querySelectorAll("[data-live-status]").forEach(function (row) {
      const key = row.getAttribute("data-live-status");
      const count = Number(statuses[key] || 0);
      const countEl = row.querySelector("[data-live-status-count]");
      const bar = row.querySelector("[data-live-status-bar]");
      if (countEl) countEl.textContent = String(count);
      if (bar) bar.style.width = (total ? Math.round((count / total) * 100) : 0) + "%";
    });

    const panels = {
      "recent-games": "recent_games_html",
      "recent-history": "recent_history_html",
      "root-folders": "root_folders_html",
      "last-scan": "last_scan_html",
    };
    Object.keys(panels).forEach(function (name) {
      const key = panels[name];
      const html = stats[key];
      if (typeof html !== "string" || lastPanels[name] === html) return;
      const container = document.querySelector(
        '[data-live-panel="' + name + '"]'
      );
      if (!container) return;
      container.innerHTML = html;
      lastPanels[name] = html;
    });
  }

  async function refresh() {
    if (!document.hidden && !refreshing) {
      refreshing = true;
      try {
        const target =
          dashboard && revision
            ? endpoint + "&revision=" + encodeURIComponent(revision)
            : endpoint;
        const response = await fetch(target, {
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        if (response.ok) {
          const data = await response.json();
          updateSidebar(data);
          if (data.revision !== undefined) revision = String(data.revision);
          if (data.dashboard) updateDashboard(data.dashboard);
        }
      } catch (error) {
        /* Keep the last good values; the next poll will retry. */
      } finally {
        refreshing = false;
      }
    }
    timer = window.setTimeout(refresh, POLL_MS);
  }

  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) {
      window.clearTimeout(timer);
      refresh();
    }
  });

  refresh();
})();
