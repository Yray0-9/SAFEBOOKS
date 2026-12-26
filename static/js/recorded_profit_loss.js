(function (global) {
    "use strict";

    // The server supplies two-decimal strings. Preserve cents even for large totals.
    const money = (value) => {
        const match = typeof value === "string" && /^(-?)(\d+)\.(\d{2})$/.exec(value);
        if (!match) return "—";
        return `${match[1]}₱${match[2].replace(/\B(?=(\d{3})+(?!\d))/g, ",")}.${match[3]}`;
    };

    const outcomes = { profit: "Profit", loss: "Loss", break_even: "Break-even" };

    const describe = (result) => {
        const amount = money(result?.amount);
        const outcome = result?.outcome;
        const valid = result?.status === "calculated" && amount !== "—" && Object.hasOwn(outcomes, outcome);
        const coverage = result?.coverage_label || "";
        if (valid) {
            return { amount, label: outcomes[outcome], tone: `is-${outcome}`, detail: coverage };
        }
        const labels = {
            incomplete: "Incomplete records",
            covered: "See ending month",
            no_sales_or_expenses: "No Sales or Expenses",
        };
        const label = labels[result?.status] || "Unavailable";
        const reason = result?.status === "no_sales_or_expenses" || result?.status === "covered" ? "" : result?.reason || "";
        return { amount: "—", label, tone: "is-unavailable", detail: [coverage, reason].filter(Boolean).join(" · ") };
    };

    const cell = (result, escape) => {
        const display = describe(result);
        return `<div class="recorded-result-cell"><strong class="recorded-result-value ${display.tone}">${escape(display.amount)}</strong>` +
            `<small class="recorded-result-label ${display.tone}">${escape(display.label)}</small>` +
            (display.detail ? `<small class="recorded-result-detail">${escape(display.detail)}</small>` : "") + "</div>";
    };

    global.SafeBooksRecordedProfitLoss = { money, describe, cell };
})(window);
