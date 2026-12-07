/* NosoGraph docs glossary — one canonical definition list, linked everywhere.

   Progressive enhancement only:
   - docs/concepts/glossary.md is the single source of truth. It is complete
     and readable without JavaScript.
   - On every other page this script fetches that rendered page once per
     browser session, then links the first unlinked occurrence of each term to
     its definition. Definitions are also exposed to assistive technology via
     aria-describedby, and a small visual tooltip follows pointer/keyboard
     focus.
   - On the glossary page itself it builds the A–Z jump list and live filter.
   First-party, no dependencies, no external origins. If the fetch fails (for
   example when the site is opened from file://) the pages simply stay as
   written. */
(() => {
  'use strict';

  const CACHE_KEY = 'ng-glossary:v1';
  // Directory URLs are the MkDocs default; the .html fallback keeps the
  // feature working if use_directory_urls is ever turned off.
  const GLOSSARY_PATHS = ['concepts/glossary/', 'concepts/glossary.html'];
  const TOOLTIP_MAX = 280;

  // Inline links must never be created inside these: an anchor inside an
  // anchor is invalid, code and headings carry their own meaning, and the
  // glossary's own generated nodes must not be reprocessed.
  const SKIP_SELECTOR = [
    'a',
    'code',
    'pre',
    'kbd',
    'samp',
    'var',
    'svg',
    'h1',
    'h2',
    'h3',
    'h4',
    'h5',
    'h6',
    'script',
    'style',
    'template',
    '.headerlink',
    '.ng-gloss-tip',
    '.ng-visually-hidden',
  ].join(',');

  // Link element -> entry, so the tooltip never has to parse the DOM back.
  const linkEntries = new Map();
  let glossaryHref = '';

  function isWordChar(char) {
    // Hyphens count as word characters so "Source" never links inside
    // "source-linked" or "Evidence" inside "evidence-aware"; underscore and
    // digits keep HPO out of HPOA and L0 out of L00.
    return Boolean(char) && /[\p{L}\p{N}_-]/u.test(char);
  }

  function headingTerm(heading) {
    const clone = heading.cloneNode(true);
    clone.querySelectorAll('.headerlink').forEach((node) => node.remove());
    return clone.textContent.replace(/\s+/g, ' ').trim();
  }

  function shortDefinition(text) {
    const clean = text.replace(/\s+/g, ' ').trim();
    if (clean.length <= TOOLTIP_MAX) return clean;
    const cut = clean.slice(0, TOOLTIP_MAX);
    const lastSpace = cut.lastIndexOf(' ');
    return `${cut.slice(0, lastSpace > 120 ? lastSpace : TOOLTIP_MAX).trimEnd()}…`;
  }

  function isEntry(value) {
    return (
      value &&
      typeof value.term === 'string' &&
      typeof value.slug === 'string' &&
      typeof value.definition === 'string'
    );
  }

  function readCache() {
    try {
      const cached = JSON.parse(window.sessionStorage.getItem(CACHE_KEY) || 'null');
      if (!cached || typeof cached.url !== 'string' || !Array.isArray(cached.entries)) return null;
      const entries = cached.entries.filter(isEntry);
      if (!entries.length) return null;
      glossaryHref = cached.url;
      return entries;
    } catch {
      return null;
    }
  }

  function writeCache(url, entries) {
    try {
      window.sessionStorage.setItem(CACHE_KEY, JSON.stringify({ url, entries }));
    } catch {
      // Storage can be unavailable (private mode); the glossary still works
      // for this page load.
    }
  }

  function glossaryBase() {
    // The header logo always points at the site root, so it is the one
    // relative URL MkDocs resolves for us on every page.
    const logo = document.querySelector('.md-header .md-logo');
    const href = logo && logo.getAttribute('href');
    if (!href) return null;
    try {
      return new URL(href, window.location.href);
    } catch {
      return null;
    }
  }

  function parseGlossary(html) {
    const parsed = new DOMParser().parseFromString(html, 'text/html');
    const headings = [...parsed.querySelectorAll('h2[id^="term-"], h3[id^="term-"]')];
    const entries = [];
    for (const heading of headings) {
      let definition = '';
      for (let node = heading.nextElementSibling; node; node = node.nextElementSibling) {
        if (/^H[1-6]$/.test(node.tagName)) break;
        definition += ` ${node.textContent}`;
      }
      definition = definition.replace(/\s+/g, ' ').trim();
      const term = headingTerm(heading);
      if (term && definition) entries.push({ term, slug: heading.id, definition });
    }
    return entries;
  }

  async function loadGlossary() {
    const cached = readCache();
    if (cached) return cached;
    const base = glossaryBase();
    if (!base) return [];
    for (const candidate of GLOSSARY_PATHS) {
      let url;
      try {
        url = new URL(candidate, base);
      } catch {
        continue;
      }
      try {
        const response = await fetch(url.href, { credentials: 'same-origin' });
        if (!response.ok) continue;
        const entries = parseGlossary(await response.text());
        if (!entries.length) continue;
        glossaryHref = url.href;
        writeCache(glossaryHref, entries);
        return entries;
      } catch {
        // Networking is optional for documentation; keep going.
      }
    }
    return [];
  }

  function insertLink(node, index, length, entry) {
    const text = node.nodeValue;
    const link = document.createElement('a');
    link.className = 'ng-gloss';
    link.href = `${glossaryHref}#${entry.slug}`;
    link.textContent = text.slice(index, index + length);

    // The tooltip is visual only; the description is the accessible copy and
    // lives outside the reading flow so it is announced once, on demand.
    const descriptionId = `ng-gloss-desc-${entry.slug}`;
    link.setAttribute('aria-describedby', descriptionId);
    let description = document.getElementById(descriptionId);
    if (!description) {
      description = document.createElement('span');
      description.id = descriptionId;
      description.className = 'ng-visually-hidden';
      description.textContent = shortDefinition(entry.definition);
      const host = document.querySelector('.md-content .md-typeset') || document.body;
      host.append(description);
    }
    linkEntries.set(link, entry);

    const fragment = document.createDocumentFragment();
    if (index > 0) fragment.append(text.slice(0, index));
    fragment.append(link);
    if (index + length < text.length) fragment.append(text.slice(index + length));
    node.replaceWith(fragment);
  }

  function wrapFirstOccurrence(root, entry) {
    const needle = entry.term.toLowerCase();
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
        const parent = node.parentElement;
        if (!parent || parent.closest(SKIP_SELECTOR)) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      },
    });
    let node = walker.nextNode();
    while (node) {
      const text = node.nodeValue;
      const lower = text.toLowerCase();
      let from = 0;
      for (;;) {
        const index = lower.indexOf(needle, from);
        if (index === -1) break;
        // Whole words only: "HPO" must not match inside "HPOA", and "Entity"
        // must not match inside "entities".
        if (!isWordChar(text[index - 1]) && !isWordChar(text[index + needle.length])) {
          insertLink(node, index, needle.length, entry);
          return true;
        }
        from = index + 1;
      }
      node = walker.nextNode();
    }
    return false;
  }

  function initTooltip() {
    const tip = document.createElement('div');
    tip.className = 'ng-gloss-tip';
    tip.setAttribute('aria-hidden', 'true');
    document.body.append(tip);
    let active = null;

    const hide = () => {
      active = null;
      tip.classList.remove('is-visible');
    };

    const position = (link) => {
      const rect = link.getBoundingClientRect();
      const tipRect = tip.getBoundingClientRect();
      const margin = 8;
      const left = Math.min(Math.max(rect.left, margin), Math.max(margin, window.innerWidth - tipRect.width - margin));
      let top = rect.top - tipRect.height - 6;
      if (top < margin) top = rect.bottom + 6;
      tip.style.left = `${Math.round(left)}px`;
      tip.style.top = `${Math.round(top)}px`;
    };

    const show = (link) => {
      const entry = linkEntries.get(link);
      if (!entry) return;
      active = link;
      const title = document.createElement('strong');
      title.textContent = entry.term;
      const body = document.createElement('span');
      body.textContent = shortDefinition(entry.definition);
      tip.replaceChildren(title, body);
      tip.classList.add('is-visible');
      position(link);
    };

    document.addEventListener('mouseover', (event) => {
      const link = event.target.closest && event.target.closest('.ng-gloss');
      if (link && link !== active) show(link);
    });
    document.addEventListener('mouseout', (event) => {
      const link = event.target.closest && event.target.closest('.ng-gloss');
      if (link && !link.contains(event.relatedTarget)) hide();
    });
    document.addEventListener('focusin', (event) => {
      const link = event.target.closest && event.target.closest('.ng-gloss');
      if (link) show(link);
    });
    document.addEventListener('focusout', (event) => {
      if (event.target.closest && event.target.closest('.ng-gloss')) hide();
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && active) hide();
    });
    // Fixed positioning goes stale as soon as the page moves underneath it.
    window.addEventListener('scroll', hide, true);
    window.addEventListener('resize', hide);
  }

  function initGlossaryPage() {
    const content = document.querySelector('.md-content__inner');
    if (!content) return;
    content.classList.add('ng-glossary-page');

    const toolbar = document.querySelector('[data-ng-glossary-toolbar]');
    const input = document.querySelector('[data-ng-glossary-filter]');
    const count = document.querySelector('[data-ng-glossary-count]');
    const alpha = document.querySelector('[data-ng-glossary-alpha]');
    const headings = [...content.querySelectorAll('h2[id^="term-"]')];
    if (!headings.length) return;

    // Group each term with its definition so filtering hides them together.
    const entries = headings.map((heading) => {
      const section = document.createElement('section');
      section.className = 'ng-glossary-entry';
      heading.before(section);
      const moving = [];
      for (let node = heading.nextSibling; node; node = node.nextSibling) {
        if (node.nodeType === Node.ELEMENT_NODE && /^H[1-6]$/.test(node.tagName)) break;
        moving.push(node);
      }
      section.append(heading, ...moving);
      return { heading, section };
    });
    const total = entries.length;

    if (toolbar) toolbar.hidden = false;

    const updateCount = (visible) => {
      if (!count) return;
      count.textContent = visible === total ? `${total} terms` : `Showing ${visible} of ${total} terms`;
    };

    const applyFilter = () => {
      const query = (input && input.value ? input.value : '').trim().toLowerCase();
      let visible = 0;
      for (const entry of entries) {
        const match = !query || entry.section.textContent.toLowerCase().includes(query);
        entry.section.hidden = !match;
        if (match) visible += 1;
      }
      updateCount(visible);
    };

    if (input) input.addEventListener('input', applyFilter);
    updateCount(total);

    if (alpha) {
      const seen = new Set();
      for (const entry of entries) {
        const letter = headingTerm(entry.heading).charAt(0).toUpperCase();
        if (!letter || seen.has(letter)) continue;
        seen.add(letter);
        const link = document.createElement('a');
        link.href = `#${entry.heading.id}`;
        link.textContent = letter;
        // Jumping to a filtered-out term would go nowhere; clear the filter.
        link.addEventListener('click', () => {
          if (input && input.value) {
            input.value = '';
            applyFilter();
          }
        });
        alpha.append(link);
      }
    }
  }

  function init() {
    if (document.querySelector('[data-ng-glossary-index]')) {
      initGlossaryPage();
      return;
    }
    // The landing page is a composed brand surface; leave it untouched.
    if (document.documentElement.classList.contains('ng-page-home')) return;
    const content = document.querySelector('.md-content .md-typeset');
    if (!content) return;
    loadGlossary().then((entries) => {
      if (!entries.length || !glossaryHref) return;
      // Longest terms first: "Evidence Explorer" is considered before
      // "Evidence". Each term then searches independently for its first
      // still-unlinked occurrence.
      const ordered = [...entries].sort((a, b) => b.term.length - a.term.length);
      initTooltip();
      for (const entry of ordered) wrapFirstOccurrence(content, entry);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }
})();
