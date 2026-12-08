/* ==========================================================================
   WESTPHALIA — UI-A3.1 Documentary Hero Player & Smooth Scroll Controller
   ========================================================================== */
(function () {
    "use strict";

    function prefersReducedMotion() {
        try {
            return Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
        } catch (e) {
            return false;
        }
    }

    function isMeteredMobileConnection() {
        try {
            var conn = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
            var isNarrowMobile = window.innerWidth <= 640;
            if (!conn) return false;
            if (conn.saveData) return true;
            if (isNarrowMobile && (conn.effectiveType === "2g" || conn.effectiveType === "slow-2g")) {
                return true;
            }
        } catch (e) {
            /* ignore unsupported Network Information API */
        }
        return false;
    }

    function initHeroVideo() {
        var video = document.getElementById("wp-hero-video");
        var posterFallback = document.getElementById("wp-hero-poster-fallback");
        var toggleBtn = document.getElementById("wp-video-toggle");

        if (!video || !toggleBtn) return;

        var pauseIcon = toggleBtn.querySelector(".wp-icon-pause");
        var playIcon = toggleBtn.querySelector(".wp-icon-play");
        var userPaused = false;
        var failed = false;

        function setButtonState(isPlaying) {
            toggleBtn.setAttribute("aria-pressed", isPlaying ? "false" : "true");
            var label = isPlaying ? "Pause video" : "Play video";
            toggleBtn.setAttribute("aria-label", label);
            toggleBtn.setAttribute("title", label);
            if (pauseIcon) pauseIcon.hidden = !isPlaying;
            if (playIcon) playIcon.hidden = isPlaying;
        }

        function activatePosterFallback() {
            failed = true;
            try {
                video.pause();
            } catch (e) {}
            video.hidden = true;
            if (posterFallback) posterFallback.hidden = false;
            toggleBtn.hidden = true;
        }

        function tryPlay() {
            if (failed) return;
            video.muted = true;
            var p = video.play();
            if (p && typeof p.then === "function") {
                p.then(function () {
                    setButtonState(true);
                }).catch(function () {
                    setButtonState(false);
                });
            } else {
                setButtonState(!video.paused);
            }
        }

        if (prefersReducedMotion()) {
            userPaused = true;
            try {
                video.pause();
            } catch (e) {}
            setButtonState(false);
        } else if (isMeteredMobileConnection()) {
            userPaused = true;
            video.setAttribute("preload", "none");
            try {
                video.pause();
            } catch (e) {}
            setButtonState(false);
        } else {
            tryPlay();
        }

        toggleBtn.addEventListener("click", function () {
            if (failed) return;
            if (video.paused) {
                userPaused = false;
                if (video.getAttribute("preload") === "none") {
                    video.setAttribute("preload", "metadata");
                    video.load();
                }
                tryPlay();
            } else {
                userPaused = true;
                video.pause();
                setButtonState(false);
            }
        });

        video.addEventListener("error", activatePosterFallback);

        var sourceEl = video.querySelector("source");
        if (sourceEl) {
            sourceEl.addEventListener("error", activatePosterFallback);
        }

        document.addEventListener("visibilitychange", function () {
            if (failed) return;
            if (document.hidden) {
                try {
                    video.pause();
                } catch (e) {}
            } else if (!userPaused && !prefersReducedMotion()) {
                tryPlay();
            }
        });
    }

    function initSmoothScroll() {
        var trigger = document.getElementById("wp-discover-btn");
        if (!trigger) return;
        trigger.addEventListener("click", function (ev) {
            var target = document.getElementById("platform-overview");
            if (!target) return;
            ev.preventDefault();
            target.scrollIntoView({
                behavior: prefersReducedMotion() ? "auto" : "smooth",
                block: "start",
            });
            if (window.history && typeof window.history.replaceState === "function") {
                window.history.replaceState(null, "", "#platform-overview");
            }
        });
    }

    function initLanding() {
        initHeroVideo();
        initSmoothScroll();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initLanding);
    } else {
        initLanding();
    }
})();
