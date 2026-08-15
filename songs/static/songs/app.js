/* Matesův zpěvník — progressive enhancement for the screen UI.
 *
 * Nothing here is load-bearing: every page works with JavaScript off (the search
 * box has a submit button, checkboxes post with the form, the theme follows the
 * OS). What this adds is the behaviour a library of hundreds of songs needs —
 * a selection that survives paging and filtering, and search-as-you-type.
 */
(() => {
    "use strict";

    const $ = (sel, root = document) => root.querySelector(sel);
    const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

    const csrfToken = () =>
        document.cookie.split("; ").find((c) => c.startsWith("csrftoken="))?.slice(10) ||
        $("input[name=csrfmiddlewaretoken]")?.value ||
        "";

    /* ---------------------------------------------------------- theme -- */
    /* Three states: unset (follow the OS), "light", "dark". The choice is stored
       in a cookie so the server renders the right theme on the very first paint
       and the page never flashes the wrong one. */
    const applyTheme = (value) => {
        document.documentElement.dataset.theme = value || "";
        document.cookie = `theme=${value}; path=/; max-age=31536000; samesite=lax`;
    };

    $("[data-theme-toggle]")?.addEventListener("click", () => {
        const prefersDark = matchMedia("(prefers-color-scheme: dark)").matches;
        const current = document.documentElement.dataset.theme || (prefersDark ? "dark" : "light");
        applyTheme(current === "dark" ? "light" : "dark");
    });

    /* -------------------------------------------------------- messages -- */
    $$(".messages .note").forEach((note) => {
        setTimeout(() => {
            note.style.transition = "opacity .3s ease";
            note.style.opacity = "0";
            setTimeout(() => note.remove(), 320);
        }, 4500);
    });

    /* ------------------------------------------------ song list search -- */
    /* Submit the filter form a beat after typing stops, so results follow the
       query without a round trip per keystroke. */
    const filterForm = $("[data-filter-form]");
    if (filterForm) {
        const input = $("input[name=q]", filterForm);
        let timer;
        input?.addEventListener("input", () => {
            clearTimeout(timer);
            timer = setTimeout(() => {
                // A new query starts at page 1.
                $("input[name=page]", filterForm)?.remove();
                filterForm.requestSubmit();
            }, 320);
        });
        $("[data-clear-search]", filterForm)?.addEventListener("click", () => {
            input.value = "";
            filterForm.requestSubmit();
        });
        // "/" focuses search, the way every list UI does.
        document.addEventListener("keydown", (event) => {
            if (event.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
                event.preventDefault();
                input?.focus();
                input?.select();
            }
        });
        $("select[name=sort]", filterForm)?.addEventListener("change", () => filterForm.requestSubmit());
    }

    /* ----------------------------------------------- selection basket -- */
    /* The set of picked songs lives in the session, not in the DOM, so it holds
       across pagination, a different search, or a reload — which is the whole
       point when the list is hundreds of songs long and the ones you want are
       scattered through it. Each checkbox change patches the server-side set. */
    const tray = $("[data-tray]");
    if (tray) {
        const endpoint = tray.dataset.endpoint;
        const countEl = $("[data-selection-count]", tray);
        const trayForms = $$("form", tray);

        const render = (count) => {
            if (countEl) countEl.textContent = count;
            tray.classList.toggle("is-open", count > 0);
            trayForms.forEach((form) => {
                $$("button[type=submit]", form).forEach((b) => (b.disabled = count === 0));
            });
            $$("[data-selection-count-inline]").forEach((el) => (el.textContent = count));
        };

        const post = async (payload) => {
            const response = await fetch(endpoint, {
                method: "POST",
                headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
                body: JSON.stringify(payload),
            });
            if (!response.ok) return null;
            const data = await response.json();
            render(data.count);
            return data;
        };

        $$("input[name=songs]").forEach((box) => {
            box.addEventListener("change", () => {
                box.closest(".song-row")?.classList.toggle("is-selected", box.checked);
                post({ op: box.checked ? "add" : "remove", ids: [Number(box.value)] });
            });
        });

        // Bulk actions carry the current filter so "select all results" means all
        // matches, not just the page you can see.
        $$("[data-selection-op]").forEach((button) => {
            button.addEventListener("click", async (event) => {
                event.preventDefault();
                const op = button.dataset.selectionOp;
                const payload = { op };
                if (op === "add_query" || op === "remove_query") {
                    payload.q = new URLSearchParams(location.search).get("q") || "";
                    payload.letter = new URLSearchParams(location.search).get("letter") || "";
                } else if (op === "add_page" || op === "remove_page") {
                    payload.op = op === "add_page" ? "add" : "remove";
                    payload.ids = $$("input[name=songs]").map((b) => Number(b.value));
                }
                const data = await post(payload);
                if (!data) return;
                const on = payload.op !== "remove" && op !== "clear";
                $$("input[name=songs]").forEach((box) => {
                    box.checked = on;
                    box.closest(".song-row")?.classList.toggle("is-selected", on);
                });
            });
        });

        render(Number(tray.dataset.count || 0));
    }

    /* ------------------------------------------------- form niceties -- */
    // Ctrl/Cmd+Enter saves the song being edited, without reaching for the mouse.
    $$("[data-submit-shortcut]").forEach((form) => {
        form.addEventListener("keydown", (event) => {
            if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
                event.preventDefault();
                $("[data-primary-submit]", form)?.click();
            }
        });
    });

    // Confirm destructive actions that have no undo.
    $$("[data-confirm]").forEach((el) => {
        el.addEventListener("click", (event) => {
            if (!confirm(el.dataset.confirm)) event.preventDefault();
        });
    });
})();
