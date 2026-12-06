import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { createHash } from "node:crypto";
const data = JSON.parse(
  readFileSync(
    new URL("../design-system/reference-data.json", import.meta.url),
  ),
);

test("design reference reconciles to the independently verified Grafana window", () => {
  assert.equal(data.periods.detail_window.transactions, 777);
  assert.equal(data.periods.detail_window.revenue, 305616.96);
  assert.equal(data.periods.this_month.revenue, 94670.84);
  assert.equal(data.intraday.at(-1).value, 2462.32);
  assert.deepEqual(data.missing, [
    "bank_reported_available_balance",
    "sales_target",
  ]);
  const source = new URL(
    "../../backend/fixtures/grafana/retail-masked.json.gz",
    import.meta.url,
  );
  // The frontend Docker context intentionally excludes backend files.
  if (existsSync(source))
    assert.equal(
      createHash("sha256").update(readFileSync(source)).digest("hex"),
      data.sha256,
    );
});

test("each period uses a frozen known-customer cohort and reconciled daily values", () => {
  for (const period of Object.values(data.periods)) {
    assert.equal(
      Math.round(period.daily.reduce((sum, day) => sum + day.revenue, 0) * 100),
      Math.round(period.revenue * 100),
    );
    assert.equal(period.daily.at(-1).cumulative, period.revenue);
    assert.ok(period.returned <= period.cohort);
    assert.equal(
      period.retention,
      period.cohort
        ? Math.round((period.returned / period.cohort) * 10000) / 100
        : null,
    );
  }
});

test("bank and inventory evidence stay observed or explicitly reconstructed", () => {
  assert.equal(data.finance.booked_balance, 30982.07);
  assert.equal(data.finance.available_balance, null);
  assert.equal(data.finance.transactions, 5143);
  assert.equal(data.inventory.current.positions, 15530);
  assert.equal(data.inventory.current.negative_positions, 103);
  assert.equal(data.inventory.current.health, 33.23);
  assert.equal(data.inventory.current.positive_value, 461988.63);
  assert.equal(
    data.inventory.coverage.history_statistic,
    "daily_max_positive_physical",
  );
  for (const [name, hash] of Object.entries(data.evidence_sha256)) {
    const file = new URL(
      `../../backend/fixtures/grafana/${name}-masked.json.gz`,
      import.meta.url,
    );
    if (existsSync(file))
      assert.equal(
        createHash("sha256").update(readFileSync(file)).digest("hex"),
        hash,
      );
  }
});
