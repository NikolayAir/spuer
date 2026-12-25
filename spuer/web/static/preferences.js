(() => {
  const root = document.documentElement;
  const settings = [
    { id: "theme", attribute: "data-theme", values: ["system", "day", "night"] },
    { id: "text-size", attribute: "data-text-size", values: ["small", "medium", "large"] },
  ];

  for (const { id, attribute, values } of settings) {
    try {
      const saved = localStorage.getItem(`spuer.${id}`);
      if (values.includes(saved)) root.setAttribute(attribute, saved);
    } catch {
      // The defaults still apply when browser storage is disabled.
    }
  }

  function applySetting(attribute, value) {
    if (attribute !== "data-text-size" || window.scrollY === 0) {
      root.setAttribute(attribute, value);
      return;
    }

    const header = document.querySelector(".topbar");
    const readingEdge = () => Math.max(0, header.getBoundingClientRect().bottom);
    const edge = readingEdge();
    const anchor = Array.from(document.querySelectorAll("[data-reading-anchor]")).find(
      element => element.getBoundingClientRect().bottom > edge,
    );
    const offset = anchor ? anchor.getBoundingClientRect().top - edge : 0;
    root.setAttribute(attribute, value);
    if (anchor) {
      const shift = anchor.getBoundingClientRect().top - readingEdge() - offset;
      if (shift) window.scrollBy(0, shift);
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    for (const { id, attribute } of settings) {
      const select = document.getElementById(id);
      select.value = root.getAttribute(attribute);
      select.addEventListener("change", () => {
        applySetting(attribute, select.value);
        try {
          localStorage.setItem(`spuer.${id}`, select.value);
        } catch {
          // Keep the new setting on the open page.
        }
      });
    }
    document.querySelector(".preferences").hidden = false;
  });
})();
