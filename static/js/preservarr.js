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

  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm(form.getAttribute("data-confirm"))) {
        event.preventDefault();
      }
    });
  });
})();
