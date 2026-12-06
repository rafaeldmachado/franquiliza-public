type ProductPrice = {
  price: number | null;
  original_price?: number | null;
};

export function originalPrice(item: ProductPrice) {
  return item.original_price != null &&
    item.price != null &&
    item.original_price > item.price
    ? item.original_price
    : null;
}

export function priceKey(item: ProductPrice) {
  return JSON.stringify([item.price, originalPrice(item)]);
}

export function lowestPrice(items: readonly ProductPrice[]) {
  let price: number | null = null;
  for (const item of items) {
    if (item.price !== null && (price === null || item.price < price)) {
      price = item.price;
    }
  }
  return price;
}

export function summarizePrices(choices: readonly ProductPrice[]) {
  const counts = new Map<string, number>();
  for (const item of choices) {
    const key = priceKey(item);
    const count = (counts.get(key) ?? 0) + 1;
    counts.set(key, count);
    if (count > choices.length / 2) {
      return {
        price: item.price,
        original: originalPrice(item),
        from: false,
        sharedKey: key,
      };
    }
  }

  const price = lowestPrice(choices);
  const lowest = choices.filter((item) => item.price === price);
  const firstOriginal = lowest[0] ? originalPrice(lowest[0]) : null;
  return {
    price,
    original: lowest.every((item) => originalPrice(item) === firstOriginal)
      ? firstOriginal
      : null,
    from: price !== null && lowest.length < choices.length,
    sharedKey: null,
  };
}
