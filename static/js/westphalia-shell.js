/* ==========================================================================
   WESTPHALIA — Theme & Responsive Global Shell Controller (UI-A2)
   Supports: 'light' | 'dark' | 'system' persisted in localStorage('westphalia_theme')
   ========================================================================== */
(function () {
    "use strict";

    var STORAGE_KEY = "westphalia_theme";
    var VALID_MODES = { light: true, dark: true, system: true };

    function getStoredPreference() {
        try {
            var val = window.localStorage.getItem(STORAGE_KEY);
            return val && VALID_MODES[val] ? val : "system";
        } catch (e) {
            return "system";
        }
    }

    function getSystemTheme() {
        try {
            if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
                return "dark";
            }
        } catch (e) {
            /* fallback to light */
        }
        return "light";
    }

    function resolveEffectiveTheme(mode) {
        if (mode === "light" || mode === "dark") return mode;
        return getSystemTheme();
    }

    function applyTheme(mode, persist) {
        var normalized = VALID_MODES[mode] ? mode : "system";
        if (persist) {
            try {
                window.localStorage.setItem(STORAGE_KEY, normalized);
            } catch (e) {
                /* ignore storage quota/privacy error */
            }
        }
        var effective = resolveEffectiveTheme(normalized);
        var root = document.documentElement;
        root.setAttribute("data-theme", effective);
        root.setAttribute("data-theme-preference", normalized);

        var buttons = document.querySelectorAll("[data-wp-theme-mode]");
        for (var i = 0; i < buttons.length; i++) {
            var btn = buttons[i];
            var isSelected = btn.getAttribute("data-wp-theme-mode") === normalized;
            btn.setAttribute("aria-pressed", isSelected ? "true" : "false");
        }

        try {
            window.dispatchEvent(
                new CustomEvent("westphalia:themechange", {
                    detail: { preference: normalized, effective: effective },
                })
            );
        } catch (e) {
            /* older test envs */
        }
        return { preference: normalized, effective: effective };
    }

    function initMobileMenu() {
        var toggle = document.getElementById("wp-menu-toggle");
        var drawer = document.getElementById("wp-mobile-menu");
        if (!toggle || !drawer) return;

        function closeMenu() {
            drawer.hidden = true;
            toggle.setAttribute("aria-expanded", "false");
        }

        toggle.addEventListener("click", function () {
            var willOpen = drawer.hidden;
            drawer.hidden = !willOpen;
            toggle.setAttribute("aria-expanded", willOpen ? "true" : "false");
        });

        document.addEventListener("keydown", function (ev) {
            if (ev.key === "Escape" && !drawer.hidden) {
                closeMenu();
                toggle.focus();
            }
        });

        window.addEventListener("resize", function () {
            if (window.innerWidth > 920 && !drawer.hidden) {
                closeMenu();
            }
        });

        // Sync mobile globe/dossier tab buttons on /explore/ with desktop buttons
        var proxyBtns = drawer.querySelectorAll("[data-wp-proxy-target]");
        function syncProxyActiveState() {
            for (var j = 0; j < proxyBtns.length; j++) {
                var tid = proxyBtns[j].getAttribute("data-wp-proxy-target");
                var dBtn = tid ? document.getElementById(tid) : null;
                if (dBtn) {
                    proxyBtns[j].classList.toggle("active", dBtn.classList.contains("active"));
                }
            }
        }
        for (var i = 0; i < proxyBtns.length; i++) {
            proxyBtns[i].addEventListener("click", function (ev) {
                var targetId = ev.currentTarget.getAttribute("data-wp-proxy-target");
                var desktopBtn = targetId ? document.getElementById(targetId) : null;
                if (desktopBtn) desktopBtn.click();
                syncProxyActiveState();
                closeMenu();
            });
        }
        toggle.addEventListener("click", syncProxyActiveState);
    }

    function initShell() {
        var initialMode = getStoredPreference();
        applyTheme(initialMode, false);

        var buttons = document.querySelectorAll("[data-wp-theme-mode]");
        for (var i = 0; i < buttons.length; i++) {
            buttons[i].addEventListener("click", function (ev) {
                var chosen = ev.currentTarget.getAttribute("data-wp-theme-mode");
                applyTheme(chosen, true);
            });
        }

        if (window.matchMedia) {
            var mq = window.matchMedia("(prefers-color-scheme: dark)");
            var onSystemChange = function () {
                if (getStoredPreference() === "system") {
                    applyTheme("system", false);
                }
            };
            if (typeof mq.addEventListener === "function") {
                mq.addEventListener("change", onSystemChange);
            } else if (typeof mq.addListener === "function") {
                mq.addListener(onSystemChange);
            }
        }

        initMobileMenu();
    }

    // Expose small read/control API for page controllers and automated tests
    window.WestphaliaTheme = {
        STORAGE_KEY: STORAGE_KEY,
        getPreference: getStoredPreference,
        getEffectiveTheme: function () {
            return resolveEffectiveTheme(getStoredPreference());
        },
        setPreference: function (mode) {
            return applyTheme(mode, true);
        },
        init: initShell,
    };

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initShell);
    } else {
        initShell();
    }
})();
