(function () {
  "use strict";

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

  document.querySelectorAll(".toast").forEach(function (toast, index) {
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
    }, 6000 + index * 500);
  });


  document.querySelectorAll("[data-region-priority]").forEach(function (root) {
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
      remove.setAttribute("aria-label", "Remove " + label);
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
  });

  const globalToggle = document.getElementById("id_use_global_one_game_one_rom");
  if (globalToggle) {
    const override = document.querySelector("[data-region-override]");
    if (override) {
      const update = function () {
        override.classList.toggle("is-hidden", globalToggle.checked);
      };
      globalToggle.addEventListener("change", update);
      update();
    }
  }

  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm(form.getAttribute("data-confirm"))) {
        event.preventDefault();
      }
    });
  });
})();
