import assert from "node:assert/strict";
import test from "node:test";
import { priceKey, summarizePrices } from "../lib/storefront-pricing.ts";

test("uniform variant prices and their comparison price appear once", () => {
  const offer = { price: 80, original_price: 100 };
  assert.deepEqual(summarizePrices([offer, offer, offer]), {
    price: 80,
    original: 100,
    from: false,
    sharedKey: priceKey(offer),
  });
});

test("a strict majority is the headline and each exception stays identifiable", () => {
  const common = { price: 100 };
  const cheaper = { price: 80 };
  const oldPrice = { price: 100, original_price: 120 };
  const quote = { price: null };
  const choices = [common, cheaper, common, oldPrice, common, quote, common];
  const summary = summarizePrices(choices);
  assert.equal(summary.price, 100);
  assert.equal(summary.from, false);
  assert.deepEqual(
    choices.filter((choice) => priceKey(choice) !== summary.sharedKey),
    [cheaper, oldPrice, quote],
  );
});

test("a tie keeps per-option prices and a single filtered option uses its exact price", () => {
  const a = { price: 130 };
  const b = { price: 99, original_price: 120 };
  assert.deepEqual(summarizePrices([a, b]), {
    price: 99,
    original: 120,
    from: true,
    sharedKey: null,
  });
  assert.equal(summarizePrices([b]).sharedKey, priceKey(b));
  assert.equal(summarizePrices([{ price: null }]).sharedKey, priceKey({ price: null }));
});
