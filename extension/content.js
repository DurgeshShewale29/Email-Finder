// LinkedIn helper — keeps a light page snapshot the popup can reuse.
// Popup still uses executeScript for the live prefill.

(() => {
  if (window.__emailFinderContentLoaded) return;
  window.__emailFinderContentLoaded = true;

  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();

  function readProfile() {
    let name = clean(
      document.querySelector("h1.inline")?.textContent ||
        document.querySelector("main h1")?.textContent ||
        document.querySelector("h1")?.textContent ||
        document.querySelector(".text-heading-xlarge")?.textContent,
    );

    let company = "";
    const companyCtl = document.querySelector(
      'button[aria-label*="Current company" i], a[aria-label*="Current company" i]',
    );
    if (companyCtl) {
      const label = companyCtl.getAttribute("aria-label") || "";
      const m = label.match(/Current company:\s*(.+)$/i);
      company = clean(m ? m[1] : companyCtl.textContent);
    }
    if (!company) {
      const headline = clean(
        document.querySelector(".text-body-medium.break-words")?.textContent,
      );
      const at = headline.match(/\bat\s+(.+)$/i);
      if (at) company = clean(at[1].split(/[|•·]/)[0]);
    }
    if (!company) {
      const a = document.querySelector(
        '.pv-top-card a[href*="/company/"], main a[href*="/company/"]',
      );
      if (a) company = clean(a.textContent);
    }
    if (company) {
      company = company.replace(/\s*[·•|].*$/, "").trim();
    }

    return {
      name,
      company,
      url: location.href.split("?")[0],
    };
  }

  window.__emailFinderProfile = readProfile;
})();
