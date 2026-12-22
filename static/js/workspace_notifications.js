(() => {
    const inbox = document.querySelector("[data-notifications]");
    if (!inbox) return;

    const toggle = inbox.querySelector("#workspaceNotificationsToggle");
    const badge = inbox.querySelector("[data-unread-count]");
    const status = inbox.querySelector("[data-inbox-status]");
    const list = inbox.querySelector("[data-inbox-list]");
    const markAll = inbox.querySelector("[data-mark-all]");
    const pager = inbox.querySelector("[data-inbox-pager]");
    const latestPage = inbox.querySelector("[data-inbox-latest]");
    const olderPage = inbox.querySelector("[data-inbox-older]");
    const reminderFeedback = inbox.querySelector("[data-reminder-feedback]");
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
    let beforeId = null;
    let nextBefore = null;
    let reminderTimer = null;
    let checkingReminders = false;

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
        const headingEnd = notice.message.indexOf("\n");
        if (headingEnd !== -1) {
            message.className = "workspace-notice-message";
            const title = document.createElement("strong");
            title.textContent = notice.message.slice(0, headingEnd);
            const details = document.createElement("span");
            details.className = "workspace-notice-details";
            details.textContent = notice.message.slice(headingEnd + 1);
            message.append(title, details);
        } else {
            message.textContent = notice.message;
        }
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
                const destinationClient = destination.searchParams.get("client_id");
                const currentClient = new URL(window.location.href).searchParams.get("client_id");
                const samePeriod = notice.event !== "record_reminder" || !destinationClient || (
                    destinationClient === currentClient
                    && destination.searchParams.get("month") === document.getElementById("periodSelector")?.value
                    && destination.searchParams.get("year") === document.getElementById("financialYearSelector")?.value
                );
                if (destination.pathname === window.location.pathname && samePeriod) {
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
        const snapshot = JSON.stringify([unreadCount, notices.map(({ id, unread, message, url }) => [id, unread, message, url])]);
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
        const hiddenUnread = [...pendingDeletes.values()].filter(entry => {
            const confirmed = confirmedNotices.find(notice => notice.id === entry.notice.id);
            return (confirmed || entry.notice).unread;
        }).length;
        renderInbox(
            confirmedNotices.filter(notice => !pendingDeletes.has(notice.id)),
            Math.max(0, confirmedUnreadCount - hiddenUnread),
        );
    }

    function dismissUndo(entry) {
        entry.cancelToast?.();
    }

    function scheduleDelete(notice, focusUndo) {
        if (sessionEnded || pendingDeletes.has(notice.id)) return;
        const toast = undoTemplate.content.firstElementChild.cloneNode(true);
        const undo = toast.querySelector("button");
        const entry = { notice, submitted: false, cancelToast: null };
        undo.addEventListener("click", (event) => {
            event.stopPropagation();
            if (entry.submitted || sessionEnded) return;
            dismissUndo(entry);
            pendingDeletes.delete(notice.id);
            renderVisibleInbox();
        });
        pendingDeletes.set(notice.id, entry);
        renderVisibleInbox();
        entry.cancelToast = window.SafeBooksShared.queueToast(toastContainer, toast, {
            delay: undoDelay,
            onExpire: () => commitDelete(entry),
            onHide: () => {
                if (toast.contains(document.activeElement)) toggle.focus();
            },
        });
        if (focusUndo && toast.isConnected) undo.focus({ preventScroll: true });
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
            if ((deleted || entry.notice).unread) confirmedUnreadCount = Math.max(0, confirmedUnreadCount - 1);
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
        const requestedBefore = beforeId;
        try {
            const url = new URL(inbox.dataset.inboxUrl, window.location.href);
            if (requestedBefore) url.searchParams.set("before", requestedBefore);
            const result = await request(requestedBefore ? url.pathname + url.search : inbox.dataset.inboxUrl);
            const { notices, unread_count: unreadCount } = result;
            if (sessionEnded) return false;
            if (version !== deleteVersion || requestedBefore !== beforeId) {
                refreshQueued = true;
                return true;
            }
            confirmedNotices = notices;
            confirmedUnreadCount = unreadCount;
            nextBefore = result.next_before ?? null;
            if (pager) {
                latestPage.hidden = beforeId === null;
                olderPage.hidden = nextBefore === null;
                pager.hidden = latestPage.hidden && olderPage.hidden;
            }
            renderVisibleInbox();
            const currentNoticeId = result.latest_id ?? notices[0]?.id ?? null;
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
        window.clearTimeout(reminderTimer);
        reminderTimer = null;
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

    async function checkRecordReminders() {
        if (!inbox.dataset.reminderCheckUrl || sessionEnded || document.hidden || checkingReminders) return;
        window.clearTimeout(reminderTimer);
        reminderTimer = null;
        checkingReminders = true;
        try {
            const result = await request(inbox.dataset.reminderCheckUrl, {
                method: "POST",
                headers: { "X-CSRFToken": csrfToken() },
            });
            if (reminderFeedback) reminderFeedback.hidden = true;
            if (result.created > 0) refreshInbox();
        } catch {
            if (!sessionEnded && reminderFeedback) {
                reminderFeedback.textContent = "Record reminder check unavailable. It will retry automatically.";
                reminderFeedback.hidden = false;
            }
        } finally {
            checkingReminders = false;
            if (!sessionEnded && !document.hidden) {
                // The server reserves actual calculation at five-minute intervals.
                reminderTimer = window.setTimeout(checkRecordReminders, 60000);
            }
        }
    }

    function startDelivery() {
        if (reminderTimer === null) checkRecordReminders();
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
    latestPage?.addEventListener("click", () => {
        beforeId = null;
        refreshInbox();
    });
    olderPage?.addEventListener("click", () => {
        if (nextBefore !== null) {
            beforeId = nextBefore;
            refreshInbox();
        }
    });
    document.addEventListener("safebooks:record-reminder-preference-changed", checkRecordReminders);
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
