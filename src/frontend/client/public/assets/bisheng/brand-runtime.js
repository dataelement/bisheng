(function () {
  var SCRIPT_MARKER = "/assets/bisheng/brand-runtime.js";
  var RUNTIME_CONFIG_PATH = "/api/v1/brand/runtime-config";
  var ABSOLUTE_URL_PATTERN = /^(?:https?:|data:|blob:|\/\/)/i;

  function mergeObject(base, next) {
    var result = {};
    Object.keys(base || {}).forEach(function (key) {
      result[key] = base[key];
    });
    Object.keys(next || {}).forEach(function (key) {
      result[key] = next[key];
    });
    return result;
  }

  function getRuntimeBaseUrl() {
    var currentScript = (document.currentScript && document.currentScript.src) || "";
    var markerIndex = currentScript.indexOf(SCRIPT_MARKER);
    if (markerIndex === -1) return "";

    var path = currentScript.slice(0, markerIndex);
    try {
      path = new URL(path).pathname;
    } catch (error) {
      path = "";
    }
    return path.replace(/\/$/, "");
  }

  var runtimeBaseUrl = getRuntimeBaseUrl();

  function withRuntimeBaseUrl(url) {
    if (!url || ABSOLUTE_URL_PATTERN.test(url)) return url || "";
    if (runtimeBaseUrl && (url === runtimeBaseUrl || url.indexOf(runtimeBaseUrl + "/") === 0)) {
      return url;
    }
    return url.charAt(0) === "/" ? runtimeBaseUrl + url : runtimeBaseUrl + "/" + url;
  }

  function normalizeAsset(asset) {
    if (asset && asset.url) {
      asset.url = withRuntimeBaseUrl(asset.url);
    }
    return asset;
  }

  function normalizeAssetUrls(assets) {
    Object.keys(assets || {}).forEach(function (key) {
      normalizeAsset(assets[key]);
    });
  }

  function normalizeLoading(loading) {
    if (!loading) return loading;
    normalizeAsset(loading.icon);
    (loading.iconOptions || []).forEach(normalizeAsset);
    return loading;
  }

  function getBrandLanguage() {
    var savedLanguage = "";
    try {
      savedLanguage = (window.localStorage && window.localStorage.getItem("i18nextLng")) || "";
    } catch (error) {
      savedLanguage = "";
    }
    var normalized = savedLanguage === "zh" ? "zh-Hans" : savedLanguage === "en" ? "en-US" : savedLanguage;
    var language = normalized || navigator.language || "en";
    return language.toLowerCase().indexOf("zh") === 0 ? "zh" : "en";
  }

  function getBrandTitle(brandName) {
    var language = getBrandLanguage();
    return language === "zh"
      ? ((brandName && (brandName.zh || brandName.en)) || "")
      : ((brandName && (brandName.en || brandName.zh)) || "");
  }

  // Apply the admin-configured workbench accent theme (blue | green) by toggling
  // the `theme-green` class on <html>. Runs in both the synchronous cached pass
  // and the async fetch pass, i.e. before first paint — so the loading spinner
  // (which follows --primary via currentColor) is already the right color.
  function applyWorkbenchTheme(theme) {
    try {
      var root = document.documentElement;
      if (root) root.classList.toggle("theme-green", theme === "green");
    } catch (error) {
      // documentElement always exists at runtime; guard purely defensively.
    }
  }

  function applyDocumentBrand(config, applyTitle) {
    // Only set the document title from the async runtime-config (applyTitle=true).
    // The synchronous static config.js pass must NOT touch the title, otherwise
    // its hardcoded default brand name flashes in the tab before the real brand
    // arrives from /api/v1/brand/runtime-config.
    if (applyTitle) {
      var title = getBrandTitle(config && config.brandName);
      if (title) {
        document.title = title;
      }
    }

    var favicon = config && config.assets && config.assets.favicon && config.assets.favicon.url;
    if (favicon) {
      var link = document.querySelector("link[rel*='icon']") || document.createElement("link");
      link.rel = "icon";
      link.href = favicon;
      document.head.appendChild(link);
    }
  }

  function applyBrandConfig(incoming, applyTitle) {
    var previous = window.BRAND_CONFIG || {};
    var next = mergeObject(previous, incoming);
    next.brandName = mergeObject(previous.brandName, incoming && incoming.brandName);

    if (previous.linsightAgentName || (incoming && incoming.linsightAgentName)) {
      next.linsightAgentName = mergeObject(previous.linsightAgentName, incoming && incoming.linsightAgentName);
    }

    next.assets = mergeObject(previous.assets, incoming && incoming.assets);
    normalizeAssetUrls(next.assets);

    // A fresh response owns the entire loading state, including explicit resets.
    next.loading = normalizeLoading((incoming && incoming.loading) || {});
    var loadingIcon = withRuntimeBaseUrl(
      (incoming && incoming.URLLoadingIcon)
      || (next.loading.icon && next.loading.icon.url)
      || ""
    );
    next.URLLoadingIcon = loadingIcon;
    next.loadingIcon = loadingIcon;
    next.loadingAnimation = next.loading.animation || "";

    next.workbenchTheme = (incoming && incoming.workbenchTheme) || previous.workbenchTheme || "blue";

    window.BRAND_CONFIG = next;
    applyDocumentBrand(next, applyTitle);
    applyWorkbenchTheme(next.workbenchTheme);
    return next;
  }

  function readRuntimeConfig(response) {
    if (!response.ok) {
      throw new Error("Failed to load brand runtime config");
    }
    return response.json().then(function (body) {
      return body && Object.prototype.hasOwnProperty.call(body, "data") ? body.data : body;
    });
  }

  var BRAND_CACHE_KEY = "bs_brand_runtime_config";

  function readCachedBrandConfig() {
    try {
      var raw = window.localStorage && window.localStorage.getItem(BRAND_CACHE_KEY);
      if (!raw) return null;
      var parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" ? parsed : null;
    } catch (error) {
      return null;
    }
  }

  function writeCachedBrandConfig(config) {
    try {
      if (window.localStorage && config && typeof config === "object" && Object.keys(config).length) {
        window.localStorage.setItem(BRAND_CACHE_KEY, JSON.stringify(config));
      }
    } catch (error) {
      // localStorage may be unavailable (private mode) or over quota — ignore.
    }
  }

  function applyStartupMotion(image, url, animation) {
    image.dataset.motion = animation;
    if (url !== withRuntimeBaseUrl("/assets/bisheng/loading.svg")
        && !/\.gif(?:[?#]|$)|^data:image\/gif/i.test(url)
        && /^(animate-spin|animate-pulse|animate-bounce)$/.test(animation)) {
      image.classList.add(animation);
    }
  }

  function paintStartup() {
    var fallback = document.getElementById("brand-startup");
    if (!fallback) return;
    var config = window.BRAND_CONFIG || {};
    var url = config.URLLoadingIcon;
    var previous = document.getElementById("brand-startup-image");
    if (previous && previous.getAttribute("src") === url) {
      if (previous.dataset.motion !== config.loadingAnimation) {
        previous.className = "bs-brand-image";
        applyStartupMotion(previous, url, config.loadingAnimation);
      }
      return;
    }
    if (previous) previous.remove();
    fallback.style.display = "";
    if (!url) return;
    var image = document.createElement("img");
    image.id = "brand-startup-image";
    image.width = image.height = 80;
    image.alt = "";
    image.className = "bs-brand-image";
    applyStartupMotion(image, url, config.loadingAnimation);
    // Keep the fallback visible while a remote image is downloading.
    image.style.display = "none";
    image.onload = function () {
      if (!image.isConnected) return;
      fallback.style.display = "none";
      image.style.display = "";
    };
    image.onerror = function () {
      if (!image.isConnected) return;
      image.remove();
      fallback.style.display = "";
    };
    fallback.after(image);
    image.src = url;
  }

  // Synchronous pass. A returning visitor has the last fetched brand cached in
  // localStorage, so paint it immediately (favicon + title + loading icon) for
  // an instant correct first frame. The cache only ever holds real fetched
  // results, so applying the title here can never flash a generic default.
  // First visit (empty cache): seed favicon/assets from the static config.js
  // defaults but NOT the title, so the default brand name never flashes in the
  // tab before the async fetch lands.
  var cachedBrandConfig = readCachedBrandConfig();
  if (cachedBrandConfig) {
    applyBrandConfig(cachedBrandConfig, true);
  } else {
    applyBrandConfig(window.BRAND_CONFIG || {});
  }

  // The runtime runs in <head>, before the startup placeholder is parsed.
  if (cachedBrandConfig) {
    document.addEventListener("readystatechange", paintStartup, { once: true });
  }

  window.__BRAND_CONFIG_READY__ = (window.fetch
    ? fetch(withRuntimeBaseUrl(RUNTIME_CONFIG_PATH), { cache: "no-store" }).then(readRuntimeConfig)
    : Promise.resolve(null)
  )
    .then(function (config) {
      // Fresh brand arrived — apply it (title + favicon) and cache it so the
      // next visit paints instantly from the synchronous pass above.
      if (config && typeof config === "object") {
        writeCachedBrandConfig(config);
        return applyBrandConfig(config, true);
      }
      return window.BRAND_CONFIG || {};
    })
    .catch(function () {
      // Fetch failed — keep whatever the synchronous pass already applied
      // (cached brand, or the static config.js favicon). Never write a title
      // here, so a failed fetch can't flash the generic default brand name.
      return window.BRAND_CONFIG || {};
    })
    .then(function (config) {
      if (document.readyState === "loading") {
        if (!cachedBrandConfig) document.addEventListener("readystatechange", paintStartup, { once: true });
      } else {
        paintStartup();
      }
      return config;
    });
})();
