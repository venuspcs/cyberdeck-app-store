(function () {
  "use strict";
  var TOKEN = window.__casToken || "";
  var S = { boot: null, apps: [], view: "store", category: null, query: "", kind: "all", detail: null, updates: null, updatesLoading: false, updatesChecking: false, bgChecks: true, job: null };

  var CATS = [
    { id: "cyberdeck", label: "Cyberdeck", icon: "🛡️" },
    { id: "utilities", label: "Accessories", icon: "🧰" },
    { id: "development", label: "Development", icon: "💻" },
    { id: "education", label: "Education", icon: "🎓" },
    { id: "games", label: "Games", icon: "🎮" },
    { id: "graphics", label: "Graphics", icon: "🎨" },
    { id: "internet", label: "Internet", icon: "🌐" },
    { id: "multimedia", label: "Multimedia", icon: "🎬" },
    { id: "office", label: "Office", icon: "📄" },
    { id: "science", label: "Science & Engineering", icon: "🔬" },
    { id: "system", label: "System", icon: "⚙️" }
  ];
  var SOURCE_LABEL = { cyberdeck: "Cyberdeck", apt: "Debian / APT", flatpak: "Flatpak" };
  var PAGE = 60;
  S.browse = { key: "", items: [], total: 0, loading: false, status: "", source: "", appsOnly: true, seq: 0 };
  S.index = null;
  S.detailItem = null;
  var KIND_LABEL = { "flatpak-bundle": "Flatpak", "flatpak": "Flatpak", "deb": "Debian package", "tar-installer": "Linux archive", "apk": "Android APK", "coming-soon": "Coming soon", "extension": "Browser extension", "bot": "Bot", "link": "Release", "": "" };
  var TYPE_LABEL = { software: "Software", os: "Operating system", mobile: "Mobile / web app", extension: "Browser extension", bot: "Bot" };
  var TYPE_ORDER = ["software", "os", "mobile", "extension", "bot"];
  S.releaseType = "all";

  function typeBadge(a) {
    if (!a.suite || !a.release_type) return null;
    return el("span", { class: "badge type type-" + a.release_type, text: TYPE_LABEL[a.release_type] || "Release" });
  }

  function kindText(a) {
    if (a.kind === "link" && a.format !== "apk") return TYPE_LABEL[a.release_type] || "Release";
    if (a.kind === "bot" && (a.download_url || "").indexOf("https://github.com/") === 0) return "Bot · Flatpak";
    return KIND_LABEL[a.format] || KIND_LABEL[a.kind] || "";
  }

  function api(path, opts) {
    opts = opts || {};
    var h = { "X-Store-Token": TOKEN };
    if (opts.body) h["Content-Type"] = "application/json";
    return fetch(path, { method: opts.method || "GET", headers: h, body: opts.body ? JSON.stringify(opts.body) : undefined, credentials: "same-origin" })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok && !j.error) j.error = "Request fails"; return j; }); });
  }

  function el(tag, attrs, children) {
    var n = document.createElement(tag);
    attrs = attrs || {};
    Object.keys(attrs).forEach(function (k) {
      if (k === "class") n.className = attrs[k];
      else if (k === "text") n.textContent = attrs[k];
      else if (k.indexOf("on") === 0) n.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] !== null && attrs[k] !== undefined) n.setAttribute(k, attrs[k]);
    });
    (children || []).forEach(function (c) { if (c) n.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return n;
  }

  function human(n) {
    n = Number(n || 0);
    if (!n) return "—";
    var u = ["B", "KB", "MB", "GB"], i = 0;
    while (n >= 1024 && i < 3) { n /= 1024; i++; }
    return (i ? n.toFixed(1) : n.toFixed(0)) + " " + u[i];
  }

  var toastTimer = null;
  function toast(msg) {
    var t = document.getElementById("toast");
    t.textContent = msg;
    t.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.classList.add("hidden"); }, 7000);
  }

  // ------------------------------------------------------------ theme
  var mq = window.matchMedia("(prefers-color-scheme: dark)");
  function applyTheme(pref) {
    var dark = pref === "dark" || (pref === "system" && mq.matches);
    document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
    document.documentElement.setAttribute("data-theme-pref", pref);
    try { localStorage.setItem("cas-theme", pref); } catch (e) {}
    var btn = document.getElementById("theme-toggle");
    if (btn) {
      var lbl = dark ? "Light Mode" : "Dark Mode";
      btn.textContent = lbl;
      btn.setAttribute("aria-label", "Switch to " + lbl);
      btn.title = "Switch to " + lbl;
    }
  }
  mq.addEventListener("change", function () {
    if ((document.documentElement.getAttribute("data-theme-pref") || "system") === "system") applyTheme("system");
  });

  // ------------------------------------------------------------ nav
  function navButton(id, label, icon, current, onclick, count) {
    var b = el("button", { type: "button", onclick: onclick }, [el("span", { class: "ico", "aria-hidden": "true", text: icon }), el("span", { text: label })]);
    if (current) b.setAttribute("aria-current", "page");
    if (count !== undefined && count !== null) b.appendChild(el("span", { class: "count", text: String(count) }));
    b.dataset.nav = id;
    return b;
  }

  function renderNav() {
    var main = document.getElementById("nav-main");
    var cats = document.getElementById("nav-cats");
    main.textContent = "";
    cats.textContent = "";
    var v = S.view;
    main.appendChild(navButton("store", "Store", "🏬", v === "store" && !S.category, function () { go("store"); }));
    main.appendChild(navButton("installed", "On this device", "✅", v === "installed", function () { go("installed"); }, S.apps.filter(function (a) { return a.installed; }).length));
    var updCount = S.updates ? updateTotal(S.updates) : null;
    var ub = navButton("updates", "Updates", "🔄", v === "updates", function () { go("updates"); });
    if (updCount) {
      ub.appendChild(el("span", { class: "count badge-count", id: "updates-badge", text: String(updCount), "aria-label": updCount + (updCount === 1 ? " update" : " updates") }));
    } else if (S.updatesChecking && !S.updates) {
      ub.appendChild(el("span", { class: "count", text: "…", "aria-label": "Checking for updates" }));
    }
    main.appendChild(ub);
    main.appendChild(navButton("about", "About", "ℹ️", v === "about", function () { go("about"); }));
    cats.appendChild(el("div", { class: "nav-label", text: "Categories" }));
    CATS.forEach(function (c) {
      var n = S.index && S.index.app_counts ? S.index.app_counts[c.id] : (S.index && S.index.counts ? S.index.counts[c.id] : (c.id === "cyberdeck" ? S.apps.filter(function (a) { return a.suite; }).length : null));
      
      cats.appendChild(navButton("cat-" + c.id, c.label, c.icon, v === "category" && S.category === c.id, function () { go("category", c.id); }, n));
    });
  }

  function go(view, category, detail) {
    S.view = view; S.category = category || null; S.detail = detail || null;
    if (view !== "search") { /* keep query only for search */ }
    render();
    var c = document.getElementById("content");
    c.parentNode.scrollTop = 0;
    c.focus({ preventScroll: true });
    if (view === "updates" && !S.updates && !S.updatesChecking) loadUpdates(true);
  }

  // ------------------------------------------------------------ cards
  function statusBadge(a) {
    if (a.kind === "coming-soon") return el("span", { class: "badge", text: "Coming soon" });
    if (a.update) return el("span", { class: "badge upd", text: "⬆ Update ready" });
    if (a.installed) return el("span", { class: "badge ok", text: "✓ On this device" });
    return null;
  }

  function icon(a, lg) {
    var i = el("div", { class: "appicon" + (lg ? " lg" : ""), "aria-hidden": "true", text: a.icon });
    if (a.color && /^#[0-9a-fA-F]{6}$/.test(a.color)) i.classList.add("c-" + a.color.slice(1).toLowerCase());
    return i;
  }

  function card(a) {
    var foot = el("div", { class: "card-foot" }, [
      el("span", { class: "badge kind", text: kindText(a) }),
      kindText(a).indexOf(TYPE_LABEL[a.release_type] || "\u0000") === 0 ? null : typeBadge(a),
      statusBadge(a)
    ]);
    var c = el("button", { type: "button", class: "card", onclick: function () { go("detail", null, a.id); }, "aria-label": a.name + ". " + a.tagline }, [
      el("div", { class: "card-top" }, [icon(a), el("div", { class: "card-text" }, [el("div", { class: "card-name", text: a.name }), el("div", { class: "card-tag", text: a.tagline })])]),
      foot
    ]);
    c.dataset.app = a.id;
    return c;
  }

  function grid(list) {
    var g = el("div", { class: "grid" });
    list.forEach(function (a) { g.appendChild(card(a)); });
    return g;
  }

  function kindFilters() {
    var env = S.boot.env;
    var opts = [{ id: "all", label: "All types" }, { id: "apt", label: "Debian packages" }];
    if (env.flatpak) opts.push({ id: "flatpak", label: "Flatpak" });
    if (env.apk) opts.push({ id: "apk", label: "Android APK" });
    if (!opts.some(function (o) { return o.id === S.kind; })) S.kind = "all";
    var f = el("div", { class: "filters", role: "group", "aria-label": "Filter by type" });
    opts.forEach(function (o) {
      var b = el("button", { type: "button", class: "chip", text: o.label, "aria-pressed": S.kind === o.id ? "true" : "false", onclick: function () { S.kind = o.id; render(); } });
      b.dataset.kind = o.id;
      f.appendChild(b);
    });
    return f;
  }

  function byKind(list) {
    if (S.kind === "all") return list;
    return list.filter(function (a) { return a.kind === S.kind || (S.kind === "flatpak" && a.kind === "flatpak"); });
  }

  // ------------------------------------------------------------ repo browser (categories + unified search)
  function browseKey() {
    if (S.view === "search") return "search|" + S.query + "|" + S.browse.source;
    if (S.view === "category") return "cat|" + S.category + "|" + S.browse.source + "|" + (S.browse.appsOnly ? "1" : "0");
    return "";
  }

  function browseUrl(offset) {
    var u = "/api/browse?offset=" + offset + "&limit=" + PAGE;
    if (S.browse.source) u += "&source=" + encodeURIComponent(S.browse.source);
    if (S.view === "search") u += "&q=" + encodeURIComponent(S.query);
    else {
      u += "&category=" + encodeURIComponent(S.category);
      if (S.browse.appsOnly && S.category !== "cyberdeck") u += "&apps=1";
    }
    return u;
  }

  function loadBrowse(more) {
    var key = browseKey();
    var b = S.browse;
    if (!more) { b.key = key; b.items = []; b.total = 0; }
    b.loading = true;
    var seq = ++b.seq;
    api(browseUrl(more ? b.items.length : 0)).then(function (r) {
      if (seq !== b.seq) return;
      b.loading = false;
      b.status = r.status || "";
      b.total = r.total || 0;
      b.items = more ? b.items.concat(r.items || []) : (r.items || []);
      render();
      if ((r.status === "building" || r.status === "idle") ) setTimeout(function () { if (browseKey() === key) { loadIndex(); loadBrowse(false); } }, 1000);
    }).catch(function () { if (seq === b.seq) { b.loading = false; render(); } });
  }

  function loadIndex() {
    api("/api/index").then(function (st) {
      S.index = st;
      renderNav();
      if (st.status === "building" || st.status === "refreshing" || st.status === "idle") setTimeout(loadIndex, 1200);
      else if (S.view === "category" || S.view === "search") { if (S.browse.status !== "ready") loadBrowse(false); else render(); }
    }).catch(function () {});
  }

  function sourceBadge(src) {
    return el("span", { class: "badge src src-" + src, text: SOURCE_LABEL[src] || src });
  }

  function repoStatusBadge(a) {
    if (a.update) return el("span", { class: "badge upd", text: "⬆ Update ready" });
    if (a.installed) return el("span", { class: "badge ok", text: "✓ On this device" });
    return null;
  }

  function itemIcon(a) {
    if (a.source === "cyberdeck") return icon(a);
    var letter = (a.name || a.id || "?").trim().charAt(0).toUpperCase();
    var i = el("div", { class: "appicon letter", "aria-hidden": "true", text: letter });
    i.classList.add(a.source === "flatpak" ? "src-flatpak-icon" : "src-apt-icon");
    return i;
  }

  function openItem(a) {
    S.detailItem = a;
    if (a.source === "cyberdeck") go("detail", null, a.id);
    else go("repo-detail", null, a.key);
  }

  function browseCard(a) {
    if (a.source === "cyberdeck") {
      var cc = card(a);
      cc.querySelector(".card-foot").insertBefore(sourceBadge("cyberdeck"), cc.querySelector(".card-foot").firstChild);
      return cc;
    }
    var sub = a.name !== a.id ? a.id : "";
    var tag = a.summary || "";
    var foot = el("div", { class: "card-foot" }, [sourceBadge(a.source), repoStatusBadge(a)]);
    var c = el("button", { type: "button", class: "card", onclick: function () { openItem(a); }, "aria-label": a.name + ". " + tag }, [
      el("div", { class: "card-top" }, [itemIcon(a), el("div", { class: "card-text" }, [
        el("div", { class: "card-name", text: a.name }),
        el("div", { class: "card-tag", text: tag }),
        sub ? el("div", { class: "card-pkg mono", text: sub }) : null
      ])]),
      foot
    ]);
    c.dataset.key = a.key;
    c.dataset.source = a.source;
    return c;
  }

  function sourceFilters(includeCyberdeck) {
    var env = S.boot.env;
    var opts = [{ id: "", label: "All sources" }];
    if (includeCyberdeck) opts.push({ id: "cyberdeck", label: "Cyberdeck" });
    if (env.apt) opts.push({ id: "apt", label: "Debian / APT" });
    if (env.flatpak) opts.push({ id: "flatpak", label: "Flatpak" });
    var f = el("div", { class: "filters", role: "group", "aria-label": "Filter by source" });
    opts.forEach(function (o) {
      var b = el("button", { type: "button", class: "chip", text: o.label, "aria-pressed": S.browse.source === o.id ? "true" : "false", onclick: function () { S.browse.source = o.id; loadBrowse(false); render(); } });
      b.dataset.source = o.id || "all";
      f.appendChild(b);
    });
    if (S.view === "category" && S.category !== "cyberdeck" && env.apt) {
      var t = el("button", { type: "button", class: "chip", text: S.browse.appsOnly ? "Apps only" : "All packages", "aria-pressed": S.browse.appsOnly ? "false" : "true", onclick: function () { S.browse.appsOnly = !S.browse.appsOnly; loadBrowse(false); render(); } });
      t.dataset.action = "apps-toggle";
      t.title = "Switch between desktop apps and every package in this category";
      f.appendChild(t);
    }
    return f;
  }

  function releaseTypeFilters(items) {
    var f = el("div", { class: "filters", role: "group", "aria-label": "Filter Cyberdeck releases by type" });
    var opts = [{ id: "all", label: "All releases" }].concat(TYPE_ORDER.map(function (t) { return { id: t, label: TYPE_LABEL[t] }; }));
    opts.forEach(function (o) {
      var n = o.id === "all" ? items.length : items.filter(function (a) { return (a.release_type || "software") === o.id; }).length;
      if (o.id !== "all" && !n) return;
      var b = el("button", { type: "button", class: "chip", text: o.label + " (" + n + ")", "aria-pressed": S.releaseType === o.id ? "true" : "false", onclick: function () { S.releaseType = o.id; render(); } });
      b.dataset.rtype = o.id;
      f.appendChild(b);
    });
    return f;
  }

  function browseResults(c) {
    var b = S.browse;
    if (b.key !== browseKey() && !b.loading) { loadBrowse(false); }
    if (!b.items.length && (b.loading || b.status === "building" || b.status === "idle")) {
      c.appendChild(el("div", { class: "empty", text: "Loading apps from your repos…" }));
      return;
    }
    if (!b.items.length) {
      c.appendChild(el("div", { class: "empty", text: S.view === "search" ? "Nothing matches “" + S.query + "”. Try a shorter word or another source." : "Nothing shows in this category yet." }));
      return;
    }
    if (S.view === "category" && S.category === "cyberdeck") {
      c.appendChild(releaseTypeFilters(b.items));
      var shown = b.items.filter(function (a) { return S.releaseType === "all" || (a.release_type || "software") === S.releaseType; });
      TYPE_ORDER.forEach(function (t) {
        var group = shown.filter(function (a) { return (a.release_type || "software") === t; });
        if (!group.length) return;
        var g = el("div", { class: "grid" });
        group.forEach(function (a) { g.appendChild(browseCard(a)); });
        c.appendChild(el("section", { class: "section release-group", "aria-labelledby": "rg-" + t }, [
          el("div", { class: "section-head" }, [el("h2", { id: "rg-" + t, text: TYPE_LABEL[t] }), el("span", { class: "muted", text: group.length + (group.length === 1 ? " release" : " releases") })]),
          g
        ]));
      });
      c.appendChild(el("p", { class: "muted mt32", text: "Showing " + shown.length + " of " + b.total + " Cyberdeck releases from the signed Unified Release System feed." }));
      return;
    }
    var g = el("div", { class: "grid" });
    b.items.forEach(function (a) { g.appendChild(browseCard(a)); });
    c.appendChild(g);
    var more = el("div", { class: "toolbar loadmore" }, [
      el("span", { class: "muted", text: "Showing " + b.items.length + " of " + b.total })
    ]);
    if (b.items.length < b.total) {
      more.appendChild(el("button", { type: "button", class: "btn", text: b.loading ? "Loading…" : "Load more", "data-action": "load-more", disabled: b.loading ? "" : null, onclick: function () { loadBrowse(true); } }));
    }
    c.appendChild(more);
  }

  function indexNotice() {
    if (S.index && S.index.status === "error") return el("div", { class: "notice", role: "alert", text: "⚠ The repo index cannot load right now. The Cyberdeck catalog still works." });
    return null;
  }

  // ------------------------------------------------------------ views
  function catalogNotice() {
    if (S.boot.catalog_ok) return null;
    return el("div", { class: "notice", role: "alert", text: "⚠ " + (S.boot.catalog_error || "The catalog is not available.") });
  }

  function viewStore(c) {
    c.appendChild(el("h1", { text: "Store" }));
    c.appendChild(el("p", { class: "lead", text: "Apps and updates for " + S.boot.env.edition_label + ", all in one place." }));
    var n = catalogNotice(); if (n) c.appendChild(n);
    var suite = S.apps.filter(function (a) { return a.suite; });
    var hero = el("section", { class: "hero", "aria-labelledby": "hero-title" }, [
      el("div", {}, [
        el("h2", { id: "hero-title", text: "VeteranPrepper / Cyberdeck Suite" }),
        el("p", { text: "AIME, CyberShield, CyberNAS, CyberVault, The Neighborhood, RootVault and LinMuse.ai come from the same workshop as Cyberdeck OS. Every download passes a SHA-256 check before it installs." }),
        el("button", { type: "button", class: "btn primary", text: "See the Suite", onclick: function () { go("category", "cyberdeck"); } })
      ]),
      el("div", { class: "hero-icons", "aria-hidden": "true" }, suite.map(function (a) { return icon(a, true); }))
    ]);
    c.appendChild(hero);
    if (suite.length) {
      var s = el("section", { class: "section" }, [el("div", { class: "section-head" }, [el("h2", { text: "Featured: Cyberdeck" })]), grid(suite)]);
      c.appendChild(s);
    }
    var tiles = el("section", { class: "section" }, [el("div", { class: "section-head" }, [el("h2", { text: "Categories" })])]);
    var tg = el("div", { class: "cat-tiles" });
    CATS.forEach(function (c) {
      var n = S.index && S.index.app_counts ? S.index.app_counts[c.id] : null;
      var b = el("button", { type: "button", class: "cat-tile", onclick: function () { go("category", c.id); } }, [
        el("span", { "aria-hidden": "true", text: c.icon }), el("span", { text: c.label }),
        n === null ? null : el("span", { class: "count", text: String(n) })
      ]);
      b.dataset.cat = c.id;
      tg.appendChild(b);
    });
    tiles.appendChild(tg);
    c.appendChild(tiles);
    var rest = S.apps.filter(function (a) { return !a.suite; });
    var sec = el("section", { class: "section" }, [el("div", { class: "section-head" }, [el("h2", { text: "More apps" })]), kindFilters()]);
    var shown = byKind(rest);
    if (shown.length) sec.appendChild(grid(shown));
    else sec.appendChild(el("div", { class: "empty", text: "No apps of this type show here. Choose another type." }));
    c.appendChild(sec);
    c.appendChild(whySentence());
  }

  function viewCategory(c) {
    var cat = CATS.filter(function (x) { return x.id === S.category; })[0] || { label: "Apps" };
    c.appendChild(el("h1", { text: cat.label }));
    var b = S.browse;
    var countText = b.key === browseKey() && !(b.loading && !b.items.length) ? (b.total + (b.total === 1 ? " item" : " items")) : "";
    c.appendChild(el("p", { class: "lead", text: S.category === "cyberdeck" ? "Apps from the VeteranPrepper / Cyberdeck workshop. " + countText : countText }));
    var n = indexNotice(); if (n) c.appendChild(n);
    if (S.category !== "cyberdeck") c.appendChild(sourceFilters(false));
    browseResults(c);
  }

  function viewSearch(c) {
    c.appendChild(el("h1", { text: "Search" }));
    var b = S.browse;
    var countText = b.key === browseKey() ? (b.total + (b.total === 1 ? " result" : " results") + " for “" + S.query + "” across all repos") : "Searching all repos…";
    c.appendChild(el("p", { class: "lead", text: countText }));
    var n = indexNotice(); if (n) c.appendChild(n);
    c.appendChild(sourceFilters(true));
    browseResults(c);
  }

  function repoActionButtons(a) {
    var wrap = el("div", { class: "detail-actions" });
    var busy = !!S.job;
    function run(act) { startJob("/api/repo-action", { key: a.key, action: act }, a.key); }
    if (a.update) wrap.appendChild(el("button", { type: "button", class: "btn primary", text: "Update", "data-action": "update", disabled: busy ? "" : null, onclick: function () { run("update"); } }));
    else if (!a.installed) wrap.appendChild(el("button", { type: "button", class: "btn primary", text: "Install", "data-action": "install", disabled: busy ? "" : null, onclick: function () { run("install"); } }));
    else wrap.appendChild(el("button", { type: "button", class: "btn", text: "✓ On this device", disabled: "" }));
    if (a.installed) wrap.appendChild(el("button", { type: "button", class: "btn danger", text: "Remove", "data-action": "remove", disabled: busy ? "" : null, onclick: function () {
      if (window.confirm("Remove " + a.name + " from this device?")) run("remove");
    } }));
    return wrap;
  }

  function viewRepoDetail(c) {
    var a = S.detailItem;
    c.appendChild(el("button", { type: "button", class: "btn detail-back", text: "← Back", onclick: function () { if (S.query) { S.view = "search"; render(); } else go("store"); } }));
    if (!a) { c.appendChild(el("div", { class: "empty", text: "This item is not available." })); return; }
    // refresh state from the latest browse results if present
    var fresh = S.browse.items.filter(function (x) { return x.key === a.key; })[0];
    if (fresh) a = S.detailItem = fresh;
    c.appendChild(el("div", { class: "detail-head" }, [
      itemIcon(a),
      el("div", { class: "detail-title" }, [el("h1", { text: a.name }), el("div", { class: "muted", text: a.summary || "" }),
        el("div", { class: "badge-row" }, [sourceBadge(a.source), repoStatusBadge(a)])]),
      repoActionButtons(a)
    ]));
    if (S.job && S.job.appId === a.key) c.appendChild(jobPanel());
    var dl = el("dl", { class: "meta" });
    function meta(k, v, mono) { if (!v) return; dl.appendChild(el("div", {}, [el("dt", { text: k }), el("dd", { class: mono ? "mono" : "", text: v })])); }
    meta("Source", SOURCE_LABEL[a.source]);
    meta(a.source === "apt" ? "Package" : "Flatpak id", a.id, true);
    meta("Version", a.version);
    meta("Version on this device", a.installed ? (a.installed_version || "On this device") : "Not on this device");
    var catLabel = (CATS.filter(function (x) { return x.id === a.category; })[0] || {}).label;
    meta("Category", catLabel);
    if (a.source === "apt") meta("Debian section", a.section);
    if (a.source === "flatpak") meta("Remote", a.remote);
    meta("Verification", a.source === "apt" ? "apt checks the signed archive metadata and the package SHA-256" : "Flatpak checks the signed remote summary and content checksums");
    c.appendChild(dl);
  }

  function viewInstalled(c) {
    var list = S.apps.filter(function (a) { return a.installed; });
    c.appendChild(el("h1", { text: "On this device" }));
    c.appendChild(el("p", { class: "lead", text: "Apps from the store catalog that this device already has." }));
    if (list.length) c.appendChild(grid(list));
    else c.appendChild(el("div", { class: "empty", text: "No catalog apps are on this device yet. Open the Store to find one." }));
  }

  function actionButton(a) {
    var wrap = el("div", { class: "detail-actions" });
    if (a.kind === "coming-soon") {
      wrap.appendChild(el("button", { type: "button", class: "btn", text: "Coming soon", disabled: "" }));
      return wrap;
    }
    if (a.kind === "extension" || a.kind === "bot" || a.kind === "link") {
      var dl = a.kind === "bot" && !(a.download_url || "").startsWith("https://github.com/") ? "Open bot" : (a.kind === "extension" ? "Get extension" : "Get download");
      wrap.appendChild(el("button", { type: "button", class: "btn primary", text: dl, "data-action": "open-download", onclick: function () { api("/api/open-download", { method: "POST", body: { id: a.id } }); } }));
      if (a.homepage) wrap.appendChild(el("button", { type: "button", class: "btn", text: "Website", onclick: function () { api("/api/open-homepage", { method: "POST", body: { id: a.id } }); } }));
      return wrap;
    }
    var busy = !!S.job;
    if (a.feed_newer && a.update) {
      wrap.appendChild(el("button", { type: "button", class: "btn primary", text: "Get update", "data-action": "open-download", onclick: function () { api("/api/open-download", { method: "POST", body: { id: a.id } }); } }));
      if (a.homepage) wrap.appendChild(el("button", { type: "button", class: "btn", text: "Website", onclick: function () { api("/api/open-homepage", { method: "POST", body: { id: a.id } }); } }));
      return wrap;
    }
    if (a.update) {
      wrap.appendChild(el("button", { type: "button", class: "btn primary", text: "Update", "data-action": "update", disabled: busy ? "" : null, onclick: function () { startJob("/api/update-app", { id: a.id }); } }));
    } else if (!a.installed) {
      var label = a.kind === "apk" ? "Download and install APK" : "Install";
      wrap.appendChild(el("button", { type: "button", class: "btn primary", text: label, "data-action": "install", disabled: busy ? "" : null, onclick: function () { startJob("/api/install", { id: a.id }); } }));
    } else {
      wrap.appendChild(el("button", { type: "button", class: "btn", text: "✓ On this device", disabled: "" }));
      if (a.kind === "flatpak" || a.kind === "apt") {
        wrap.appendChild(el("button", { type: "button", class: "btn danger", text: "Remove", "data-action": "remove", disabled: busy ? "" : null, onclick: function () {
          if (window.confirm("Remove " + a.name + " from this device?")) startJob("/api/remove", { id: a.id });
        } }));
      }
    }
    if (a.homepage) wrap.appendChild(el("button", { type: "button", class: "btn", text: "Website", onclick: function () { api("/api/open-homepage", { method: "POST", body: { id: a.id } }); } }));
    return wrap;
  }

  function viewDetail(c) {
    var a = S.apps.filter(function (x) { return x.id === S.detail; })[0];
    c.appendChild(el("button", { type: "button", class: "btn detail-back", text: "← Back", onclick: function () { if (S.query) go("search"); else go("store"); } }));
    if (!a) { c.appendChild(el("div", { class: "empty", text: "This app is not available on this system." })); return; }
    var sub = [a.developer, a.version ? "Version " + a.version : ""].filter(Boolean).join(" · ");
    c.appendChild(el("div", { class: "detail-head" }, [
      icon(a, true),
      el("div", { class: "detail-title" }, [el("h1", { text: a.name }), el("div", { class: "muted", text: a.tagline }), el("div", { class: "muted", text: sub }), el("div", { class: "badge-row" }, [typeBadge(a), statusBadge(a)])]),
      actionButton(a)
    ]));
    if (S.job && S.job.appId === a.id) c.appendChild(jobPanel());
    var about = el("section", { class: "section prose" }, [el("h2", { text: "About this app" }), el("p", { class: "mt8", text: a.summary })]);
    c.appendChild(about);
    var dl = el("dl", { class: "meta" });
    function meta(k, v, mono) { if (!v) return; dl.appendChild(el("div", {}, [el("dt", { text: k }), el("dd", { class: mono ? "mono" : "", text: v })])); }
    meta("Type", kindText(a));
    if (a.install_method) meta("How to install", a.install_method);
    meta("Source", a.source);
    meta("Latest version", a.version);
    meta("Version on this device", a.installed ? (a.installed_version || "On this device") : "Not on this device");
    meta("Download size", a.size ? human(a.size) : "");
    meta("License", a.license);
    meta("File", a.filename, true);
    meta("SHA-256", a.sha256, true);
    if (!a.sha256 && a.kind === "apt") meta("Verification", "apt checks the Debian archive signature and the package SHA-256");
    if (!a.sha256 && a.kind === "flatpak") meta("Verification", "Flatpak checks the signed Flathub summary and content checksums");
    c.appendChild(dl);
  }

  function jobPanel() {
    var j = S.job;
    var p = el("div", { class: "panel", role: "status", "aria-live": "polite" }, [el("h2", { text: j.state === "error" ? "⚠ Not finished" : (j.state === "done" ? "✓ Finished" : "Working…") }), el("p", { class: "muted", text: j.message || "" })]);
    if (j.state === "running") {
      var bar = el("progress", { class: "progress", max: "100", value: String(j.progress || 0) });
      p.appendChild(bar);
    }
    if (j.state === "running" && j.log) p.appendChild(el("pre", { class: "job-log mono", text: j.log }));
    return p;
  }

  function startJob(path, body, appId) {
    api(path, { method: "POST", body: body || {} }).then(function (r) {
      if (!r.job) { toast(r.error || "The action cannot start."); return; }
      S.job = { id: r.job, state: "running", progress: 0, message: "Starting", appId: appId || (body && body.id) || null };
      render();
      pollJob();
    }).catch(function () { toast("The action cannot start. The store cannot reach its own service."); });
  }

  function pollJob() {
    if (!S.job) return;
    api("/api/job?id=" + encodeURIComponent(S.job.id)).then(function (j) {
      if (!S.job || j.id !== S.job.id) return;
      S.job.state = j.state; S.job.progress = j.progress; S.job.message = j.message; S.job.log = j.log || ""; S.job.misses = 0;
      if (j.state === "running") { render(); setTimeout(pollJob, 700); return; }
      toast(j.message || "");
      refreshApps().then(function () { if (S.view === "category" || S.view === "search" || S.view === "repo-detail") loadBrowse(false); render(); });
      loadUpdates(true);
      setTimeout(function () { if (S.job && S.job.state !== "running") { S.job = null; render(); } }, 8000);
    }).catch(function () {
      // A missed poll (service busy or restarting) must not freeze the progress panel: keep polling.
      if (!S.job || S.job.state !== "running") return;
      S.job.misses = (S.job.misses || 0) + 1;
      if (S.job.misses >= 5) S.job.message = "Reconnecting to the store service…";
      render();
      setTimeout(pollJob, 1500);
    });
  }

  function updateTotal(u) {
    return ((u.system || []).length + (u.flatpak_apps || []).length + (u.apps || []).length);
  }

  function applyStatus(st) {
    S.updatesChecking = !!st.checking;
    if (typeof st.background_checks === "boolean") S.bgChecks = st.background_checks;
    if (st.cached) {
      S.updates = { system: st.system || [], apps: st.apps || [], flatpak_apps: st.flatpak_apps || [], notes: st.notes || [], releases: st.releases || [],
        checked_at: st.checked_at || "", checked_iso: st.checked_iso || "", source: st.source || "" };
    }
  }

  // The server starts a check when the app opens. Poll until it finishes so the badge fills in on any view.
  function watchStatus() {
    api("/api/updates-status").then(function (st) {
      applyStatus(st);
      render();
      if (st.checking) setTimeout(watchStatus, 800);
    }).catch(function () {});
  }

  function loadUpdates(force) {
    if (force) {
      S.updatesLoading = true;
      render();
      api("/api/updates?refresh=1").then(function (st) {
        S.updatesLoading = false;
        if (st.error) { S.updates = { system: [], apps: [], flatpak_apps: [], notes: [st.error] }; }
        else applyStatus(st);
        render();
      }).catch(function () { S.updatesLoading = false; S.updates = { system: [], apps: [], flatpak_apps: [], notes: ["The update check cannot run."] }; render(); });
      return;
    }
    watchStatus();
  }

  function updateRows(list, withAction) {
    var ul = el("ul", { class: "rows" });
    list.forEach(function (u) {
      var li = el("li", {}, [el("div", { class: "grow" }, [el("div", { text: u.name }), el("div", { class: "muted", text: (u.old ? u.old + " → " : "") + (u.new || "") }) ]), el("span", { class: "badge", text: u.source })]);
      if (withAction && u.id) li.appendChild(el("button", { type: "button", class: "btn small", text: "Update", disabled: S.job ? "" : null, onclick: function () { startJob("/api/update-app", { id: u.id }, u.id); } }));
      ul.appendChild(li);
    });
    return ul;
  }

  function viewUpdates(c) {
    c.appendChild(el("h1", { text: "Updates" }));
    c.appendChild(el("p", { class: "lead", text: "App updates and system updates in one view. Nothing installs until you choose an update button, and admin actions ask for your password then." }));
    var bar = el("div", { class: "toolbar" }, [
      el("button", { type: "button", class: "btn", text: "Check again", "data-action": "check-updates", disabled: (S.updatesLoading || S.updatesChecking) ? "" : null, onclick: function () { loadUpdates(true); } }),
      el("button", { type: "button", class: "btn", text: "Refresh package lists", "data-action": "refresh", disabled: S.job ? "" : null, onclick: function () { startJob("/api/refresh", {}); } })
    ]);
    c.appendChild(bar);
    if (S.job && !S.job.appId) c.appendChild(jobPanel());
    c.appendChild(backgroundToggle());
    if ((S.updatesLoading || S.updatesChecking) && !S.updates) { c.appendChild(el("div", { class: "panel muted", text: "Checking for updates…" })); return; }
    if (!S.updates) { c.appendChild(el("div", { class: "panel muted", text: "No update check results yet. Choose Check again." })); return; }
    if (S.updatesLoading || S.updatesChecking) c.appendChild(el("p", { class: "muted", text: "Checking for updates…" }));
    var u = S.updates;
    (u.notes || []).forEach(function (n) { c.appendChild(el("div", { class: "notice", text: "⚠ " + n })); });
    var total = u.system.length + u.flatpak_apps.length + u.apps.length;
    var suite = el("section", { class: "panel" }, [el("h2", { text: "Cyberdeck Suite updates" })]);
    if (u.apps.length) suite.appendChild(updateRows(u.apps, true)); else suite.appendChild(el("p", { class: "muted", text: "✓ Cyberdeck Suite apps are up to date." }));
    c.appendChild(suite);
    var rel = el("section", { class: "panel" }, [el("h2", { text: "All VeteranPrepper releases" })]);
    rel.appendChild(el("p", { class: "muted", text: "Every release from the signed Unified Release System feed: software, Cyberdeck OS, mobile apps, browser extensions and bots. The store downloads the newest signed feed when it checks for updates." }));
    var rows = u.releases || [];
    if (!rows.length) rel.appendChild(el("p", { class: "muted", text: "The release feed is not loaded." }));
    var relList = null;
    rows.forEach(function (r) {
      var st = r.status === "update" ? "⬆ Update ready: " + r.installed + " → " + r.latest
        : r.status === "current" ? "✓ Up to date" + (r.installed ? " (" + r.installed + ")" : "")
        : r.status === "hosted" ? "Updates on its host"
        : (r.latest ? "Latest " + r.latest : "Latest release");
      if (!relList) { relList = el("ul", { class: "rows release-rows" }); rel.appendChild(relList); }
      var label = r.status === "update" ? (r.action === "update" ? "Update" : "Get update") : (r.type === "bot" && (r.url || "").indexOf("https://github.com/") !== 0 ? "Open bot" : "Open");
      var btn = el("button", { type: "button", class: "btn small" + (r.status === "update" ? " primary" : ""), text: label, "aria-label": label + " " + r.name, onclick: function () {
        if (r.status === "update" && r.action === "update") startJob("/api/update-app", { id: r.id }, r.id);
        else api("/api/open-download", { method: "POST", body: { id: r.id } }).then(function (res) { if (res && res.error) toast("The download page cannot open."); });
      } });
      if (r.status === "update" && r.action === "update" && S.job) btn.disabled = true;
      relList.appendChild(el("li", {}, [
        el("div", { class: "grow" }, [
          el("div", { class: "row-name", text: r.name }),
          el("div", { class: "muted", text: r.type_label + ((r.platforms || []).length ? " · " + r.platforms.join(", ") : "") + (r.installed && r.status !== "update" ? " · on this device: " + r.installed : "") })
        ]),
        el("span", { class: "badge status" + (r.status === "update" ? " upd" : (r.status === "current" ? " ok" : "")), text: st }),
        btn
      ]));
    });
    if (rows.length) {
      var src = u.feed_source === "downloaded" ? "latest downloaded copy" : "copy bundled with this store";
      rel.appendChild(el("p", { class: "muted mt8", text: rows.length + " releases · signed feed checked (Ed25519) · " + src + (u.feed_generated_at ? " from " + u.feed_generated_at.replace("T", " ").slice(0, 16) : "") }));
    }
    c.appendChild(rel);
    var sys = el("section", { class: "panel" }, [el("h2", { text: "System updates (Debian packages)" })]);
    if (!S.boot.env.apt) sys.appendChild(el("p", { class: "muted", text: "This system does not use apt." }));
    else if (u.system.length) sys.appendChild(updateRows(u.system, false)); else sys.appendChild(el("p", { class: "muted", text: "✓ No Debian package updates show in the current package lists." }));
    c.appendChild(sys);
    if (S.boot.env.flatpak) {
      var fp = el("section", { class: "panel" }, [el("h2", { text: "Flatpak app updates" })]);
      if (u.flatpak_apps.length) fp.appendChild(updateRows(u.flatpak_apps, false)); else fp.appendChild(el("p", { class: "muted", text: "✓ Flatpak apps are up to date." }));
      c.appendChild(fp);
    }
    var all = el("div", { class: "toolbar" }, [
      el("button", { type: "button", class: "btn primary", text: total ? "Update all (" + total + ")" : "Update all", "data-action": "update-all", disabled: (S.job || !total) ? "" : null, onclick: function () { startJob("/api/update-system", {}); } }),
      el("span", { class: "muted", text: u.checked_at ? "Last check at " + u.checked_at : "" })
    ]);
    c.appendChild(all);
  }

  function backgroundToggle() {
    var input = el("input", { type: "checkbox", id: "bg-toggle", "data-action": "bg-toggle" });
    input.checked = !!S.bgChecks;
    input.addEventListener("change", function () {
      var on = input.checked;
      api("/api/settings", { method: "POST", body: { background_checks: on } }).then(function (st) {
        S.bgChecks = !!st.background_checks;
        if (S.boot && S.boot.settings) S.boot.settings.background_checks = S.bgChecks;
        toast(S.bgChecks ? "Background update checks are on." : "Background update checks are off.");
        render();
      });
    });
    return el("div", { class: "panel toggle-panel" }, [
      el("label", { class: "toggle", for: "bg-toggle" }, [input, el("span", { class: "toggle-text" }, [
        el("span", { class: "toggle-title", text: "Background update checks" }),
        el("span", { class: "muted", text: "Checks for app and system updates about 5 minutes after login and every 6 hours, and sends a notification when updates are ready." })
      ])]),
      el("span", { class: "badge " + (S.bgChecks ? "ok" : ""), text: S.bgChecks ? "✓ On" : "Off" })
    ]);
  }

  function whySentence() {
    var p = el("p", { class: "muted mt32" });
    p.appendChild(document.createTextNode("Cyberdeck App Store is free. "));
    var b = el("button", { type: "button", class: "btn small", text: "See why it's free", onclick: openWhy });
    b.classList.add("ml4");
    p.appendChild(b);
    p.appendChild(document.createTextNode("."));
    return p;
  }

  function viewAbout(c) {
    var v = S.boot.version;
    c.appendChild(el("h1", { text: "About Cyberdeck App Store" }));
    c.appendChild(el("p", { class: "lead", text: "Version " + v }));
    var box = el("div", { class: "prose" });
    box.appendChild(el("p", { text: "Cyberdeck App Store brings apps, app updates and system updates for Cyberdeck OS into one place. It works on Cyberdeck OS PCs and, where the edition supports it, on Cyberdeck OS Phone Edition." }));
    box.appendChild(el("p", { text: "The store lists Debian packages, Flatpak apps where Flatpak is on the system, and Android APKs where the edition supports Android apps. It hides what a system cannot use, so Lite and Raspberry Pi systems see only what fits them." }));
    box.appendChild(el("p", { text: "The Cyberdeck category comes first and lists every VeteranPrepper release from the signed Unified Release System feed: software, Cyberdeck OS, mobile and web apps, browser extensions and bots." }));
    box.appendChild(el("p", { text: "The catalog and the Unified Release System feed each carry an Ed25519 signature, and the store checks them every time it loads. The Updates view compares the version on this device with the latest version in the signed feed. Every direct download passes a SHA-256 check before anything installs, and a file that fails the check never installs." }));
    box.appendChild(el("p", { text: "Admin actions, such as installing a Debian package or updating the system, ask for your password only when you choose that action." }));
    box.appendChild(el("p", { text: "Discover stays on your system next to this store." }));
    box.appendChild(el("p", { text: "Richard, a disabled Navy vet, makes Cyberdeck OS and the Cyberdeck Suite." }));
    c.appendChild(box);
    var dl = el("dl", { class: "meta" });
    function meta(k, val) { dl.appendChild(el("div", {}, [el("dt", { text: k }), el("dd", { text: val })])); }
    meta("Version", v);
    meta("System", S.boot.env.edition_label + " (" + S.boot.env.arch + ")");
    meta("Flatpak", S.boot.env.flatpak ? "Available" : "Not on this system");
    meta("Android APKs", S.boot.env.apk ? "Supported" : "Not supported on this system");
    meta("Catalog", S.boot.catalog_ok ? "Signature verified · " + S.boot.catalog_version : "Signature check fails");
    c.appendChild(dl);
    c.appendChild(whySentence());
    if (S.boot.start_view === "about") {
      c.appendChild(el("div", { class: "toolbar" }, [el("button", { type: "button", class: "btn primary", text: "Open the Store", onclick: function () { go("store"); } })]));
    }
  }

  function openWhy() { api("/api/open-why-free", { method: "POST", body: {} }); }

  // ------------------------------------------------------------ render
  function render() {
    renderNav();
    var c = document.getElementById("content");
    c.textContent = "";
    if (!S.boot) { c.appendChild(el("p", { class: "muted", text: "Loading…" })); return; }
    if (S.view === "store") viewStore(c);
    else if (S.view === "category") viewCategory(c);
    else if (S.view === "search") viewSearch(c);
    else if (S.view === "installed") viewInstalled(c);
    else if (S.view === "updates") viewUpdates(c);
    else if (S.view === "about") viewAbout(c);
    else if (S.view === "detail") viewDetail(c);
    else if (S.view === "repo-detail") viewRepoDetail(c);
    document.title = "Cyberdeck App Store";
  }

  function refreshApps() {
    return api("/api/apps").then(function (r) { if (r.apps) S.apps = r.apps; });
  }

  function boot() {
    api("/api/bootstrap").then(function (b) {
      S.boot = b;
      S.apps = b.apps || [];
      document.getElementById("brand-version").textContent = "Version " + b.version;
      var env = b.env;
      var bits = [env.edition_label, env.arch];
      if (env.flatpak) bits.push("Flatpak");
      if (env.apk) bits.push("APK");
      document.getElementById("env-chip").textContent = bits.join(" · ");
      applyTheme(b.settings && b.settings.theme ? b.settings.theme : "system");
      S.view = b.start_view === "about" ? "about" : "store";
      if (b.settings && typeof b.settings.background_checks === "boolean") S.bgChecks = b.settings.background_checks;
      render();
      watchStatus();
      loadIndex();
    }).catch(function () {
      document.getElementById("content").textContent = "The store cannot reach its own service. Close the window and open Cyberdeck App Store again.";
    });
  }

  document.getElementById("theme-toggle").addEventListener("click", function () {
    var next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    applyTheme(next);
    api("/api/settings", { method: "POST", body: { theme: next } });
  });
  document.getElementById("whyfree").addEventListener("click", openWhy);
  var searchTimer = null;
  document.getElementById("search").addEventListener("input", function (e) {
    var q = e.target.value.trim();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () {
      S.query = q;
      if (q) { S.view = "search"; S.category = null; S.detail = null; render(); }
      else if (S.view === "search") { go("store"); }
    }, 120);
  });
  document.getElementById("search").addEventListener("keydown", function (e) {
    if (e.key === "Escape") { e.target.value = ""; S.query = ""; go("store"); }
  });

  boot();
})();
