(() => {
    const inbox = document.querySelector("[data-notifications]");
    if (!inbox) return;

    const toggle = inbox.querySelector("#workspaceNotificationsToggle");
    const badge = inbox.querySelector("[data-unread-count]");
    const status = inbox.querySelector("[data-inbox-status]");
    const list = inbox.querySelector("[data-inbox-list]");
    const markAll = inbox.querySelector("[data-mark-all]");
    const signoutDialog = document.getElementById("workspaceSignoutDialog");
    const undoTemplate = document.getElementById("workspaceNotificationUndoToast");
    const toastContainer = document.getElementById("uiToastContainer");
    const undoDelay = 8000;
    const pendingDeletes = new Map();
    const timeFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
    let inboxLoad = null;
    let mutationPending = false;
    let refreshQueued = false;
    let sessionEnded = false;
    let stream = null;
    let fallbackTimer = null;
    let renderedSnapshot = "";
    let latestNoticeId = null;
    let confirmedNotices = [];
    let confirmedUnreadCount = 0;
    let deleteVersion = 0;

    function setStatus(message) {
        status.textContent = message;
        status.hidden = !message;
    }

    function addActionLabel(button, iconClass, label) {
        const icon = document.createElement("i");
        icon.className = `bi ${iconClass}`;
        icon.setAttribute("aria-hidden", "true");
        const text = document.createElement("span");
        text.textContent = label;
        button.append(icon, text);
    }

    function renderNotice(notice) {
        const item = document.createElement("li");
        const destination = new URL(notice.url, window.location.href);
        const opener = document.createElement(notice.unread ? "button" : "a");
        opener.className = "dropdown-item workspace-notifications-item";
        const message = document.createElement("span");
        message.textContent = notice.message;
        const metadata = document.createElement("span");
        metadata.className = "workspace-notifications-meta";
        const time = document.createElement("time");
        time.dateTime = notice.created_at;
        time.textContent = timeFormat.format(new Date(notice.created_at));
        metadata.append(time);
        opener.append(message, metadata);
        const actions = document.createElement("div");
        actions.className = "workspace-notifications-actions";

        if (notice.unread) {
            const form = document.createElement("form");
            form.method = "post";
            form.action = notice.open_url;
            const csrf = document.createElement("input");
            csrf.type = "hidden";
            csrf.name = "csrfmiddlewaretoken";
            csrf.value = csrfToken();
            opener.type = "submit";
            form.append(csrf, opener);
            form.addEventListener("submit", (event) => {
                // Preserve form drafts when the notification points to this page.
                if (destination.pathname === window.location.pathname) {
                    event.preventDefault();
                    markRead(notice.read_url);
                }
            });
            item.append(form);
            const unread = document.createElement("strong");
            unread.textContent = "Unread";
            metadata.append(unread);
            const button = document.createElement("button");
            button.type = "button";
            button.className = "btn btn-sm workspace-notifications-mark-one";
            addActionLabel(button, "bi-check2", "Mark as read");
            button.setAttribute("aria-label", `Mark as read: ${notice.message}`);
            button.addEventListener("click", () => markRead(notice.read_url));
            actions.append(button);
        } else {
            opener.href = destination.href;
            item.append(opener);
        }
        const deleteButton = document.createElement("button");
        deleteButton.type = "button";
        deleteButton.className = "btn btn-sm workspace-notifications-delete";
        addActionLabel(deleteButton, "bi-trash", "Delete");
        deleteButton.setAttribute("aria-label", `Delete notification: ${notice.message}`);
        deleteButton.addEventListener("click", () => scheduleDelete(notice, document.activeElement === deleteButton));
        actions.append(deleteButton);
        item.append(actions);
        return item;
    }

    function csrfToken() {
        return window.SafeBooksShared?.getCookieValue("csrftoken") || inbox.dataset.csrfToken || "";
    }

    async function request(url, options) {
        const response = await fetch(url, {
            credentials: "same-origin",
            cache: "no-store",
            ...options,
        });
        const result = await response.json().catch(() => null);
        if (response.status === 401 || response.status === 403) {
            endSession(result?.session_end_reason);
        }
        if (!response.ok || result?.ok !== true) {
            throw new Error("Notification request failed.");
        }
        return result;
    }

    function renderInbox(notices, unreadCount) {
        setStatus(notices.length ? "" : "No notifications yet.");
        const snapshot = JSON.stringify([unreadCount, notices.map(({ id, unread }) => [id, unread])]);
        if (snapshot === renderedSnapshot) return;
        renderedSnapshot = snapshot;
        const returnFocus = list.contains(document.activeElement) || document.activeElement === markAll;
        const rows = notices.map(renderNotice);
        list.replaceChildren(...rows);
        badge.hidden = unreadCount === 0;
        badge.textContent = unreadCount > 99 ? "99+" : String(unreadCount);
        toggle.setAttribute("aria-label", unreadCount ? `Notifications, ${unreadCount} unread` : "Notifications");
        markAll.disabled = unreadCount === 0;
        if (returnFocus && toggle.getAttribute("aria-expanded") === "true") toggle.focus();
    }

    function renderVisibleInbox() {
        const hiddenUnread = confirmedNotices.filter(notice => notice.unread && pendingDeletes.has(notice.id)).length;
        renderInbox(
            confirmedNotices.filter(notice => !pendingDeletes.has(notice.id)),
            Math.max(0, confirmedUnreadCount - hiddenUnread),
        );
    }

    function dismissUndo(entry) {
        window.clearTimeout(entry.timer);
        if (entry.toast.contains(document.activeElement)) toggle.focus();
        entry.toast.remove();
    }

    function scheduleDelete(notice, focusUndo) {
        if (sessionEnded || pendingDeletes.has(notice.id)) return;
        const toast = undoTemplate.content.firstElementChild.cloneNode(true);
        const undo = toast.querySelector("button");
        toast.style.setProperty("--safebooks-toast-duration", `${undoDelay}ms`);
        const entry = { notice, toast, timer: null, submitted: false };
        undo.addEventListener("click", (event) => {
            event.stopPropagation();
            if (entry.submitted || sessionEnded) return;
            dismissUndo(entry);
            pendingDeletes.delete(notice.id);
            renderVisibleInbox();
        });
        entry.timer = window.setTimeout(() => commitDelete(entry), undoDelay);
        pendingDeletes.set(notice.id, entry);
        renderVisibleInbox();
        toastContainer.appendChild(toast);
        if (focusUndo) undo.focus({ preventScroll: true });
    }

    async function commitDelete(entry, keepalive = false) {
        if (entry.submitted || sessionEnded) return;
        entry.submitted = true;
        dismissUndo(entry);
        const { id, delete_url: url } = entry.notice;
        try {
            await request(url, {
                method: "POST",
                headers: { "X-CSRFToken": csrfToken() },
                keepalive,
            });
            if (sessionEnded) return;
            deleteVersion += 1;
            const deleted = confirmedNotices.find(notice => notice.id === id);
            if (deleted?.unread) confirmedUnreadCount = Math.max(0, confirmedUnreadCount - 1);
            confirmedNotices = confirmedNotices.filter(notice => notice.id !== id);
        } catch {
            if (!sessionEnded && !keepalive) {
                window.SafeBooksShared?.showToast(toastContainer, "Could not confirm deletion. Checking notifications.", "warning");
            }
        } finally {
            pendingDeletes.delete(id);
            if (!sessionEnded && !keepalive) {
                renderVisibleInbox();
                refreshInbox();
            }
        }
    }

    async function loadInbox() {
        const version = deleteVersion;
        try {
            const { notices, unread_count: unreadCount } = await request(inbox.dataset.inboxUrl);
            if (sessionEnded) return false;
            if (version !== deleteVersion) {
                refreshQueued = true;
                return true;
            }
            confirmedNotices = notices;
            confirmedUnreadCount = unreadCount;
            renderVisibleInbox();
            const currentNoticeId = notices[0]?.id ?? null;
            if (currentNoticeId !== latestNoticeId) {
                latestNoticeId = currentNoticeId;
                document.dispatchEvent(new Event("safebooks:notification-inbox-changed"));
            }
            return true;
        } catch {
            if (!sessionEnded) setStatus("Notifications are unavailable right now.");
            return false;
        }
    }

    function refreshInbox() {
        if (sessionEnded) return false;
        if (inboxLoad || mutationPending) {
            refreshQueued = true;
            return true;
        }
        inboxLoad = loadInbox().finally(() => {
            inboxLoad = null;
            flushQueuedRefresh();
        });
        return inboxLoad;
    }

    function flushQueuedRefresh() {
        if (!refreshQueued || mutationPending) return;
        refreshQueued = false;
        refreshInbox();
    }

    function markRead(readUrl) {
        return updateInbox(readUrl, "Could not confirm the read status. Try again.");
    }

    async function updateInbox(url, errorMessage) {
        if (sessionEnded || mutationPending) return;
        mutationPending = true;
        try {
            await inboxLoad;
            if (sessionEnded) return;
            await request(url, {
                method: "POST",
                headers: { "X-CSRFToken": csrfToken() },
            });
            if (sessionEnded) return;
            refreshQueued = false;
            await loadInbox();
        } catch {
            refreshQueued = false;
            if (!sessionEnded) setStatus(errorMessage);
        } finally {
            mutationPending = false;
            flushQueuedRefresh();
        }
    }

    function stopDelivery() {
        stream?.close();
        stream = null;
        window.clearTimeout(fallbackTimer);
        fallbackTimer = null;
    }

    function endSession(reason) {
        if (sessionEnded) return;
        sessionEnded = true;
        stopDelivery();
        pendingDeletes.forEach(dismissUndo);
        pendingDeletes.clear();
        renderInbox([], 0);
        setStatus("Sign in again to view notifications.");
        if (reason !== "deactivation_approved") return;

        if (typeof signoutDialog?.showModal !== "function") {
            window.location.replace(inbox.dataset.loginUrl);
            return;
        }
        const redirectTimer = window.setTimeout(goToLogin, 6000);
        function goToLogin() {
            window.clearTimeout(redirectTimer);
            window.location.replace(inbox.dataset.loginUrl);
        }
        signoutDialog.querySelector("[data-signout-continue]").addEventListener("click", goToLogin, { once: true });
        signoutDialog.addEventListener("cancel", (event) => {
            event.preventDefault();
            goToLogin();
        }, { once: true });
        signoutDialog.showModal();
    }

    function scheduleFallback(delay = 6000) {
        if (sessionEnded || document.hidden || fallbackTimer !== null) return;
        fallbackTimer = window.setTimeout(async () => {
            fallbackTimer = null;
            const refreshed = await refreshInbox();
            if (!stream || stream.readyState !== window.EventSource.OPEN) {
                scheduleFallback(refreshed ? 6000 : 30000);
            }
        }, delay);
    }

    function startDelivery() {
        if (sessionEnded || document.hidden || stream || fallbackTimer !== null) return;
        refreshInbox();
        if (!inbox.dataset.streamUrl || !window.EventSource) {
            scheduleFallback();
            return;
        }
        stream = new window.EventSource(inbox.dataset.streamUrl);
        stream.addEventListener("inbox-changed", () => {
            window.clearTimeout(fallbackTimer);
            fallbackTimer = null;
            refreshInbox();
        });
        stream.addEventListener("session-ended", (event) => endSession(JSON.parse(event.data).reason));
        stream.addEventListener("error", () => scheduleFallback());
    }

    toggle.addEventListener("show.bs.dropdown", () => refreshInbox());
    markAll.addEventListener("click", () => markRead(inbox.dataset.readAllUrl));
    document.addEventListener("visibilitychange", () => {
        if (document.hidden) stopDelivery();
        else startDelivery();
    });
    window.addEventListener("pagehide", () => {
        stopDelivery();
        pendingDeletes.forEach(entry => commitDelete(entry, true));
    });
    window.addEventListener("pageshow", startDelivery);
    startDelivery();
})();
