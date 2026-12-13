const DEFAULT_API_BASE = "https://email-finder-au9a.onrender.com";
const DRAFT_KEY = "formDraft";

function normalizeDomainInput(value) {
  const raw = (value || "").trim();
  if (!raw) return "";
  try {
    const withScheme = raw.includes("://") ? raw : `https://${raw}`;
    return new URL(withScheme).hostname.toLowerCase().replace(/^www\./, "");
  } catch {
    return raw
      .replace(/^https?:\/\//i, "")
      .replace(/^www\./i, "")
      .split("/")[0]
      .split("?")[0]
      .toLowerCase();
  }
}

const els = {
  form: document.getElementById("find-form"),
  fullName: document.getElementById("fullName"),
  companyDomain: document.getElementById("companyDomain"),
  companyName: document.getElementById("companyName"),
  ceoName: document.getElementById("ceoName"),
  hrName: document.getElementById("hrName"),
  url: document.getElementById("url"),
  verifySmtp: document.getElementById("verifySmtp"),
  publicSearch: document.getElementById("publicSearch"),
  submit: document.getElementById("submit"),
  spinner: document.getElementById("spinner"),
  submitLabel: document.getElementById("submit-label"),
  status: document.getElementById("status"),
  error: document.getElementById("error"),
  results: document.getElementById("results"),
  health: document.getElementById("health"),
  apiBase: document.getElementById("apiBase"),
  apiKey: document.getElementById("apiKey"),
  saveSettings: document.getElementById("save-settings"),
  clearForm: document.getElementById("clear-form"),
};

async function getSettings() {
  const data = await chrome.storage.sync.get({
    apiBase: DEFAULT_API_BASE,
    apiKey: "",
  });
  return {
    apiBase: (data.apiBase || DEFAULT_API_BASE).replace(/\/$/, ""),
    apiKey: data.apiKey || "",
  };
}

function readDraftFromForm() {
  return {
    fullName: els.fullName.value,
    companyDomain: els.companyDomain.value,
    companyName: els.companyName.value,
    ceoName: els.ceoName.value,
    hrName: els.hrName.value,
    verifySmtp: els.verifySmtp.checked,
    publicSearch: els.publicSearch.checked,
    // url always refreshed from LinkedIn; track which profile draft belongs to
    linkedProfileKey: profileKeyFromUrl(els.url.value),
  };
}

function profileKeyFromUrl(url) {
  try {
    const u = new URL(url);
    if (!u.hostname.includes("linkedin.com")) return "";
    const parts = u.pathname.replace(/\/+$/, "").split("/").filter(Boolean);
    // /in/slug or /company/slug
    if (parts.length >= 2) return `${parts[0]}/${parts[1]}`.toLowerCase();
  } catch {
    /* ignore */
  }
  return "";
}

/** Strip LinkedIn vanity IDs: "Rinki Kumari 1b6937215" → "Rinki Kumari" */
function cleanPersonName(name) {
  let n = (name || "").replace(/\s+/g, " ").trim();
  if (!n) return "";
  // Trailing hex/alnum id from URL slug (5+ chars, has a digit)
  n = n.replace(/\s+[a-z0-9]*\d[a-z0-9]*$/i, "").trim();
  // Also handle hyphenated leftovers
  n = n.replace(/-[a-z0-9]*\d[a-z0-9]*$/i, "").trim();
  return n;
}

function nameFromLinkedInSlug(pathname) {
  const parts = (pathname || "").split("/").filter(Boolean);
  if (parts[0] !== "in" || !parts[1]) return "";
  let segs = parts[1].split("-").filter(Boolean);
  // Drop trailing LinkedIn id segment (e.g. 1b6937215)
  while (
    segs.length >= 2 &&
    /^[a-z0-9]{4,}$/i.test(segs[segs.length - 1]) &&
    /\d/.test(segs[segs.length - 1])
  ) {
    segs = segs.slice(0, -1);
  }
  return segs.map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(" ");
}

/**
 * Resolve company name → mail domain (Clearbit first, then our API).
 * Returns e.g. "xoriant.com" or "".
 */
async function resolveCompanyDomain(companyName, companySlug) {
  const query = (companyName || companySlug || "").trim();
  if (!query) return "";

  // 1) Clearbit autocomplete (fast, no key)
  try {
    const res = await fetch(
      `https://autocomplete.clearbit.com/v1/companies/suggest?query=${encodeURIComponent(query)}`,
      { method: "GET" },
    );
    if (res.ok) {
      const data = await res.json();
      if (Array.isArray(data) && data.length) {
        // Prefer exact/closest name match
        const q = query.toLowerCase();
        const exact =
          data.find((row) => (row.name || "").toLowerCase() === q) ||
          data.find((row) => (row.domain || "").toLowerCase().startsWith(q.replace(/\s+/g, ""))) ||
          data[0];
        const domain = (exact?.domain || "").toLowerCase().replace(/^www\./, "");
        if (domain && domain.includes(".")) return domain;
      }
    }
  } catch {
    /* try API fallback */
  }

  // 2) Our API (same Clearbit logic server-side)
  try {
    const res = await apiFetch(
      `/api/suggest-domain?q=${encodeURIComponent(query)}`,
      {},
      20000,
    );
    if (res.ok) {
      const data = await res.json();
      const domain = (data.domain || "").toLowerCase().replace(/^www\./, "");
      if (domain && domain.includes(".")) return domain;
    }
  } catch {
    /* ignore */
  }

  // Do not invent domains (e.g. slug + ".com") — wrong domain is worse than empty
  return "";
}

async function saveDraft() {
  await chrome.storage.local.set({ [DRAFT_KEY]: readDraftFromForm() });
}

async function loadDraft() {
  const data = await chrome.storage.local.get(DRAFT_KEY);
  const draft = data[DRAFT_KEY];
  if (!draft || typeof draft !== "object") return;
  els.fullName.value = cleanPersonName(draft.fullName || "");
  els.companyDomain.value = draft.companyDomain || "";
  els.companyName.value = draft.companyName || "";
  els.ceoName.value = draft.ceoName || "";
  els.hrName.value = draft.hrName || "";
  if (typeof draft.verifySmtp === "boolean") els.verifySmtp.checked = draft.verifySmtp;
  if (typeof draft.publicSearch === "boolean") {
    els.publicSearch.checked = draft.publicSearch;
  }
}

async function clearDraft() {
  await chrome.storage.local.remove(DRAFT_KEY);
  els.fullName.value = "";
  els.companyDomain.value = "";
  els.companyName.value = "";
  els.ceoName.value = "";
  els.hrName.value = "";
  els.verifySmtp.checked = true;
  els.publicSearch.checked = true;
  // Keep LinkedIn URL auto-capture behavior — refresh from page after clear
  els.url.value = "";
  els.results.innerHTML = "";
  els.error.classList.add("hidden");
  await prefillsFromPage({ forceUrl: true });
  await saveDraft();
}

let draftTimer = null;
function scheduleSaveDraft() {
  clearTimeout(draftTimer);
  draftTimer = setTimeout(() => {
    void saveDraft();
  }, 200);
}

function headers(apiKey, json = false) {
  const h = {};
  if (json) h["Content-Type"] = "application/json";
  if (apiKey) h["X-API-Key"] = apiKey;
  return h;
}

async function apiFetch(path, options = {}, timeoutMs = 180000) {
  const { apiBase, apiKey } = await getSettings();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(`${apiBase}${path}`, {
      ...options,
      headers: { ...headers(apiKey, Boolean(options.body)), ...(options.headers || {}) },
      signal: controller.signal,
    });
    return response;
  } catch (err) {
    if (err?.name === "AbortError") {
      throw new Error(
        "Request timed out. Open https://email-finder-au9a.onrender.com/api/health once to wake Render, then try again.",
      );
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

/** Free Render sleeps — hit health first so /api/find is less likely to time out. */
async function wakeApi() {
  try {
    await apiFetch("/api/health", {}, 60000);
  } catch {
    /* find will surface errors */
  }
}

function setLoading(loading) {
  els.submit.disabled = loading;
  els.spinner.classList.toggle("hidden", !loading);
  els.submitLabel.textContent = loading ? "Finding…" : "Find contacts";
  els.status.classList.toggle("hidden", !loading);
  if (loading) {
    els.status.textContent = "Searching & verifying… first Render request can take up to a minute.";
    els.error.classList.add("hidden");
    els.results.innerHTML = "";
  }
}

function showError(message) {
  els.error.textContent = message;
  els.error.classList.remove("hidden");
}

function sectionHtml(title, items) {
  if (!items?.length) {
    return `<div class="section"><div class="section-head">${title}<span class="pill">0</span></div><p class="empty">None found</p></div>`;
  }
  const rows = items
    .map((item) => {
      const status = item.status
        ? `<span class="badge ${item.status}">${String(item.status).replace("_", " ")}</span>`
        : "";
      return `<li class="item">
        <div class="value">${escapeHtml(item.value)}</div>
        <div class="item-actions">
          ${status}
          <span class="confidence">${Number(item.confidence || 0).toFixed(0)}% confidence</span>
          <button type="button" class="copy" data-copy="${escapeAttr(item.value)}">Copy</button>
        </div>
      </li>`;
    })
    .join("");
  return `<div class="section"><div class="section-head">${title}<span class="pill">${items.length}</span></div><ul class="list">${rows}</ul></div>`;
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function escapeAttr(value) {
  return escapeHtml(value).replaceAll("'", "&#39;");
}

function renderResults(data) {
  els.results.innerHTML = [
    data.summary ? `<p class="status">${escapeHtml(data.summary)}</p>` : "",
    sectionHtml("Personal", data.personal_emails || []),
    sectionHtml("CEO", data.ceo_emails || []),
    sectionHtml("HR", data.hr_emails || []),
    sectionHtml("Company", data.company_emails || []),
    (data.other_emails || []).length
      ? sectionHtml("Other", data.other_emails || [])
      : "",
    sectionHtml("Phones", data.phones || []),
  ].join("");
}

async function loadHealth() {
  try {
    const response = await apiFetch("/api/health", {}, 60000);
    if (!response.ok) throw new Error("Health check failed");
    const data = await response.json();
    els.health.innerHTML = `
      <span class="pill">api v${escapeHtml(data.version)}</span>
      <span class="pill">verifier: ${escapeHtml(data.api_verifier)}</span>
      <span class="pill">public search: ${data.public_search ? "on" : "off"}</span>
    `;
  } catch {
    els.health.innerHTML = `<span class="pill">API unreachable</span>`;
  }
}

/**
 * LinkedIn: always auto-fill URL + person name + company + company domain.
 */
async function prefillsFromPage({ forceUrl = true } = {}) {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab?.id || !tab.url?.includes("linkedin.com")) return;

    const stored = await chrome.storage.local.get(DRAFT_KEY);
    const prevKey = stored[DRAFT_KEY]?.linkedProfileKey || "";

    const [{ result } = {}] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => {
        const clean = (s) => (s || "").replace(/\s+/g, " ").trim();

        // Prefer visible profile name, then document title, then URL slug
        let name = clean(
          document.querySelector("h1.inline")?.textContent ||
            document.querySelector("main h1")?.textContent ||
            document.querySelector("h1")?.textContent ||
            document.querySelector(".text-heading-xlarge")?.textContent,
        );
        if (!name) {
          const title = clean(document.title).replace(/\s*\|\s*LinkedIn.*$/i, "");
          if (title) name = clean(title.split(/\s+[-–—]\s+/)[0]);
        }
        if (!name) {
          const parts = location.pathname.split("/").filter(Boolean);
          if (parts[0] === "in" && parts[1]) {
            let segs = parts[1].split("-").filter(Boolean);
            while (
              segs.length >= 2 &&
              /^[a-z0-9]{4,}$/i.test(segs[segs.length - 1]) &&
              /\d/.test(segs[segs.length - 1])
            ) {
              segs = segs.slice(0, -1);
            }
            name = segs
              .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
              .join(" ");
          }
        }

        let company = "";
        let companySlug = "";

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
            document.querySelector(".text-body-medium.break-words")?.textContent ||
              document.querySelector(".pv-text-details__left-panel .text-body-medium")
                ?.textContent,
          );
          const at = headline.match(/\bat\s+(.+)$/i);
          if (at) company = clean(at[1].split(/[|•·]/)[0]);
        }

        const companyLinks = Array.from(
          document.querySelectorAll('a[href*="/company/"]'),
        );
        for (const a of companyLinks) {
          const href = a.getAttribute("href") || "";
          const slugMatch = href.match(/\/company\/([^/?#]+)/i);
          if (slugMatch && !companySlug) {
            companySlug = decodeURIComponent(slugMatch[1]).replace(/\/$/, "");
          }
          const t = clean(a.textContent);
          if (!company && t && t.length > 1 && t.length < 80 && !/linkedin/i.test(t)) {
            company = t;
          }
          if (company && companySlug) break;
        }

        if (!company) {
          const expLink = document.querySelector(
            '#experience ~ * a[href*="/company/"], #experience a[href*="/company/"], section[id*="experience" i] a[href*="/company/"]',
          );
          if (expLink) {
            company = clean(expLink.textContent);
            const href = expLink.getAttribute("href") || "";
            const slugMatch = href.match(/\/company\/([^/?#]+)/i);
            if (slugMatch) companySlug = decodeURIComponent(slugMatch[1]);
          }
        }

        if (company) {
          company = company.replace(/\s*[·•|].*$/, "").trim();
        }
        // If we only got a slug, humanize it as company name
        if (!company && companySlug) {
          company = companySlug
            .split("-")
            .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
            .join(" ");
        }

        return {
          name,
          company,
          companySlug,
          url: location.href.split("?")[0],
        };
      },
    });
    if (!result) return;

    const newKey = profileKeyFromUrl(result.url || tab.url || "");
    const profileChanged = Boolean(newKey && prevKey && newKey !== prevKey);

    if (profileChanged) {
      els.companyDomain.value = "";
      els.ceoName.value = "";
      els.hrName.value = "";
    }

    if (result.url && forceUrl) {
      els.url.value = result.url;
    }

    // Always sanitize — fixes drafts that still have "... 1b6937215"
    const pageName = cleanPersonName(result.name) || nameFromLinkedInSlug(result.url || "");
    if (pageName) {
      els.fullName.value = pageName;
    }

    if (result.company) {
      els.companyName.value = result.company;
    }

    // Always resolve domain from LinkedIn company (never keep a stale domain)
    if (result.company || result.companySlug) {
      const domain = await resolveCompanyDomain(result.company, result.companySlug);
      if (domain) {
        els.companyDomain.value = domain;
      } else if (profileChanged) {
        els.companyDomain.value = "";
      }
    }

    await saveDraft();
  } catch {
    /* page may block scripting */
  }
}

for (const el of [
  els.fullName,
  els.companyDomain,
  els.companyName,
  els.ceoName,
  els.hrName,
]) {
  el.addEventListener("input", scheduleSaveDraft);
}
els.verifySmtp.addEventListener("change", scheduleSaveDraft);
els.publicSearch.addEventListener("change", scheduleSaveDraft);

els.form.addEventListener("submit", async (event) => {
  event.preventDefault();
  setLoading(true);
  try {
    els.status.textContent =
      "Waking API (Render free tier)… then searching. This can take 1–3 minutes.";
    await wakeApi();
    const domain = normalizeDomainInput(els.companyDomain.value);
    if (domain) els.companyDomain.value = domain;
    els.fullName.value = cleanPersonName(els.fullName.value);
    await saveDraft();
    const payload = {
      full_name: els.fullName.value.trim() || undefined,
      company_domain: domain || undefined,
      company_name: els.companyName.value.trim() || undefined,
      ceo_name: els.ceoName.value.trim() || undefined,
      hr_name: els.hrName.value.trim() || undefined,
      url: els.url.value.trim() || undefined,
      max_pages: 8,
      verify_smtp: els.verifySmtp.checked,
      public_search: els.publicSearch.checked,
    };
    els.status.textContent = "Searching & verifying contacts…";
    const response = await apiFetch(
      "/api/find",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
      180000,
    );
    if (!response.ok) {
      let detail = `Search failed (${response.status})`;
      try {
        const data = await response.json();
        if (typeof data.detail === "string") detail = data.detail;
      } catch {
        /* ignore */
      }
      throw new Error(detail);
    }
    const data = await response.json();
    renderResults(data);
  } catch (err) {
    showError(err instanceof Error ? err.message : "Something went wrong");
  } finally {
    setLoading(false);
  }
});

els.results.addEventListener("click", async (event) => {
  const btn = event.target.closest("[data-copy]");
  if (!btn) return;
  await navigator.clipboard.writeText(btn.getAttribute("data-copy") || "");
  btn.textContent = "Copied";
  setTimeout(() => {
    btn.textContent = "Copy";
  }, 1000);
});

els.saveSettings.addEventListener("click", async () => {
  await chrome.storage.sync.set({
    apiBase: els.apiBase.value.trim() || DEFAULT_API_BASE,
    apiKey: els.apiKey.value.trim(),
  });
  els.saveSettings.textContent = "Saved";
  setTimeout(() => {
    els.saveSettings.textContent = "Save settings";
  }, 1000);
  await loadHealth();
});

if (els.clearForm) {
  els.clearForm.addEventListener("click", async () => {
    await clearDraft();
  });
}

(async function init() {
  const settings = await getSettings();
  els.apiBase.value = settings.apiBase;
  els.apiKey.value = settings.apiKey;
  await loadDraft();
  // Restore draft (domain/CEO/HR), then overlay LinkedIn name + company + URL
  await prefillsFromPage({ forceUrl: true });
  await loadHealth();
})();
