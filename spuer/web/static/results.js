(() => {
  const results = document.getElementById("group-results");
  const region = results.querySelector(".table-region");
  const count = document.getElementById("selection-count");
  const focusIds = ["all-groups", "needs-review", count.id];

  if (region) {
    const fund = region.querySelector("thead th");
    const amounts = Array.from(region.querySelectorAll("thead .amount"));
    const updateStickyColumn = () => {
      const widestAmount = Math.max(...amounts.map(cell => cell.getBoundingClientRect().width));
      const fits = fund.getBoundingClientRect().width + widestAmount <= region.clientWidth;
      // Only pin Fund ID when a complete monetary column can fit beside it.
      region.toggleAttribute("data-sticky-fund", fits);
    };
    const observer = new ResizeObserver(updateStickyColumn);
    for (const element of [region, fund, ...amounts]) observer.observe(element);
    updateStickyColumn();

    region.addEventListener("keydown", event => {
      const direction = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
      if (!direction || event.target !== region || event.altKey || event.ctrlKey ||
          event.metaKey || event.shiftKey || region.scrollWidth <= region.clientWidth) return;
      event.preventDefault();
      region.scrollBy(direction * 40, 0);
    });
  }

  results.addEventListener("click", event => {
    const link = event.target.closest("a[href]");
    if (!link || event.defaultPrevented || event.button !== 0 || event.altKey ||
        event.ctrlKey || event.metaKey || event.shiftKey) return;

    const url = new URL(link.href);
    const focus = url.hash.slice(1);
    if (!focusIds.includes(focus)) return;

    event.preventDefault();
    url.hash = "";
    const current = new URL(location.href);
    current.hash = "";
    if (url.href === current.href) return;

    // Keep the explicit action on this navigation. Plain URLs and restored
    // history entries have no pending reveal.
    url.hash = new URLSearchParams({
      results: focus,
      scroll: window.scrollY,
      offset: link.getBoundingClientRect().top,
      table: region?.scrollLeft ?? 0,
    }).toString();
    location.assign(url);
  });

  const intent = new URLSearchParams(location.hash.slice(1));
  const focus = intent.get("results");
  if (!focusIds.includes(focus)) return;
  const [scroll, offset, table] = ["scroll", "offset", "table"].map(key => Number(intent.get(key) ?? NaN));
  if (![scroll, offset, table].every(Number.isFinite)) return;

  const url = new URL(location.href);
  url.hash = "";
  history.replaceState(history.state, "", url);
  const navigation = performance.getEntriesByType("navigation")[0];
  if (navigation && navigation.type !== "navigate") return;

  const target = document.getElementById(focus);
  const topbar = document.querySelector(".topbar");
  const headerHeight = getComputedStyle(topbar).position === "sticky" ? topbar.offsetHeight : 0;
  const bounds = target.getBoundingClientRect();
  const firstResult = region?.querySelector("tbody tr") ?? results.querySelector(".empty-selection");
  const isPage = target === count;
  const bottom = isPage && firstResult ? firstResult.getBoundingClientRect().bottom : bounds.bottom;
  const focusGap = 6;
  const minScroll = window.scrollY + bottom - window.innerHeight + focusGap;
  const maxScroll = window.scrollY + bounds.top - headerHeight - focusGap;
  const preferred = isPage ? scroll : window.scrollY + bounds.top - offset;

  if (region) region.scrollLeft = table;
  target.focus({ preventScroll: true });
  window.scrollTo(0, Math.min(maxScroll, Math.max(minScroll, preferred)));
})();
