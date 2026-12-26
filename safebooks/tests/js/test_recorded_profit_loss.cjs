const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const window = {};
vm.runInNewContext(fs.readFileSync("static/js/recorded_profit_loss.js", "utf8"), { window });
const ui = window.SafeBooksRecordedProfitLoss;
const escapeHtml = value => String(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
assert.equal(ui.money("9007199254740993.12"), "₱9,007,199,254,740,993.12");
assert.equal(ui.money("-0.01"), "-₱0.01");
assert.equal(ui.money("0.00"), "₱0.00");
assert.equal(ui.money(null), "—");
assert.equal(ui.money("bogus"), "—");

const profit = { amount: "97000.00", status: "calculated", outcome: "profit", coverage_label: "Jan–Mar 2026",
    sales_basis: "387500.00", expenses_basis: "290500.00" };
assert.equal(ui.describe(profit).label, "Profit");
assert.equal(ui.describe({ ...profit, amount: "-10.00", outcome: "loss" }).tone, "is-loss");
assert.equal(ui.describe({ ...profit, amount: "0.00", outcome: "break_even" }).amount, "₱0.00");
const covered = { ...profit, amount: null, outcome: null, status: "covered", sales_basis: null, expenses_basis: null };
assert.equal(ui.describe(covered).label, "See ending month");
assert.equal(ui.describe(covered).amount, "—");
assert.equal(ui.describe({ status: "no_sales_or_expenses" }).amount, "—");
assert.equal(ui.describe(undefined).label, "Unavailable");
assert.ok(ui.cell({ status: "incomplete", reason: "<unsafe>" }, escapeHtml).includes("&lt;unsafe&gt;"));
assert.ok(ui.cell(profit, escapeHtml).includes("₱97,000.00"));

const financial = fs.readFileSync("templates/base/financial_records_client.html", "utf8");
const dashboard = fs.readFileSync("templates/base/dashboard.html", "utf8");
assert.ok(financial.includes('<th>Entry Profit / Loss</th>'));
assert.ok(dashboard.includes('<th>Entry Profit / Loss</th>'));
assert.ok(financial.includes('data-label="Entry Profit / Loss">${window.SafeBooksRecordedProfitLoss.cell(entry.recorded_profit_loss, escapeHtml)}'));
assert.ok(dashboard.includes('data-label="Entry Profit / Loss">${window.SafeBooksRecordedProfitLoss.cell(entry.recordedProfitLoss, escapeHtml)}'));
assert.ok(!financial.includes("getEntryTotal(entry)"));
assert.ok(!dashboard.includes("Total Amount</th>"));

const element = () => ({ textContent: "", className: "", innerHTML: "", children: [], hidden: false,
    appendChild(child) { this.children.push(child); } });
const page = {
    window: { ...window, SafeBooksTransactionCodeLabel: code => code },
    document: { createElement: element },
    activeRecords: [{}], activeSummary: { line_item_count: 1, recorded_profit_loss: profit,
        total_amount: "999999.99", breakdown: [{ type_code: "2551Q", total_amount: "5000.00" }] },
    getEntryLineItems: () => [], buildBreakdownByType: () => [], formatCurrency: String,
    getActivePeriodLabel: () => "March 2026", escapeHtml,
};
for (const name of ["summaryTotalAmount", "summaryProfitLossStatus", "summaryProfitLossDetail", "summarySalesBasis",
    "summaryExpensesBasis", "summaryBreakdownHeading", "summaryEntriesHint", "summaryTypeBreakdown", "summaryBreakdownEmpty"]) {
    page[name] = element();
}
const summaryStart = financial.indexOf("const renderSummary = () => {");
const summaryEnd = financial.indexOf("const renderEntryDetailsTable", summaryStart);
const renderSummary = () => vm.runInNewContext(`(() => { ${financial.slice(summaryStart, summaryEnd)} renderSummary(); })()`, page);
renderSummary();
assert.equal(page.summaryTotalAmount.textContent, "₱97,000.00");
assert.equal(page.summarySalesBasis.textContent, "₱387,500.00");
assert.equal(page.summaryExpensesBasis.textContent, "₱290,500.00");
assert.equal(page.summaryProfitLossDetail.textContent, "Jan–Mar 2026");
assert.ok(page.summaryTypeBreakdown.children[0].innerHTML.includes("₱5,000.00"));

page.activeSummary = { recorded_profit_loss: covered, breakdown: [], line_item_count: 0 };
page.getActivePeriodLabel = () => "January 2026";
renderSummary();
assert.equal(page.summaryTotalAmount.textContent, "—");
assert.equal(page.summarySalesBasis.textContent, "—");
assert.equal(page.summaryProfitLossStatus.textContent, "See ending month");
assert.equal(page.summaryBreakdownEmpty.hidden, false);
page.activeSummary = { total_amount: "1234.00", breakdown: [] };
renderSummary();
assert.equal(page.summaryTotalAmount.textContent, "—", "An old response cannot supply a mixed-amount profit fallback");
assert.equal(page.summaryProfitLossStatus.textContent, "Unavailable");

console.log("Profit/loss display passed: exact cents, gains/losses, zero, missing results, coverage, tax breakdown and stale result clearing.");
