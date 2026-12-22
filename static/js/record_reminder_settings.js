(() => {
    const globalForm = document.querySelector("[data-reminder-preferences]");
    if (!globalForm) return;

    function feedback(element, message, error = false) {
        element.textContent = message;
        element.hidden = !message;
        element.classList.toggle("text-danger", error);
    }

    async function request(url, form, payload) {
        const options = { credentials: "same-origin", cache: "no-store" };
        if (payload !== undefined) {
            options.method = "POST";
            options.headers = {
                "Content-Type": "application/json",
                "X-CSRFToken": form.querySelector("[name=csrfmiddlewaretoken]").value,
            };
            options.body = JSON.stringify(payload);
        }
        const response = await fetch(url, options);
        const result = await response.json().catch(() => null);
        if (!response.ok || !result?.ok) {
            throw new Error(result?.message || "Could not confirm reminder settings. Reload and check before retrying.");
        }
        return result;
    }

    function notifyChanged() {
        document.dispatchEvent(new Event("safebooks:record-reminder-preference-changed"));
    }

    const enabled = globalForm.elements.enabled;
    const lead = globalForm.elements.lead_days;
    const status = globalForm.querySelector("[data-feedback]");
    const save = globalForm.querySelector("[type=submit]");
    globalForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (save.disabled) return;
        const payload = { enabled: enabled.checked, lead_days: Number(lead.value) };
        save.disabled = enabled.disabled = lead.disabled = true;
        feedback(status, "Saving reminder settings…");
        try {
            const result = await request(globalForm.dataset.url, globalForm, payload);
            enabled.checked = result.enabled;
            lead.value = String(result.lead_days);
            feedback(status, "Reminder settings saved.");
            notifyChanged();
        } catch (error) {
            feedback(status, error.message, true);
        } finally {
            save.disabled = enabled.disabled = lead.disabled = false;
        }
    });
})();
