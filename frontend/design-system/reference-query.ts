/** Queries only the bounded masked workbench artifact. Product screens query the authorized BFF. */
export type OrderFact = {
  day: string;
  amount: number;
  seller: string;
  customer: string | null;
};
export function queryReferencePeriod(
  facts: OrderFact[],
  first: Record<string, string>,
  start: string,
  end: string,
) {
  const selected = facts.filter((row) => row.day >= start && row.day <= end);
  const sellers = new Map<
    string,
    { label: string; revenue: number; transactions: number }
  >();
  const customers = new Map<
    string,
    {
      name: string;
      visits: number;
      revenue: number;
      lastPurchase: string;
      cohort: string;
    }
  >();
  const days = new Map<string, number>();
  const firstReturns = new Map<string, string>();
  let revenue = 0;
  for (const row of selected) {
    revenue += row.amount;
    days.set(row.day, (days.get(row.day) ?? 0) + row.amount);
    const seller = sellers.get(row.seller) ?? {
      label: row.seller,
      revenue: 0,
      transactions: 0,
    };
    seller.revenue += row.amount;
    seller.transactions++;
    sellers.set(row.seller, seller);
    if (row.customer && first[row.customer]) {
      const firstReturn = firstReturns.get(row.customer);
      if (
        first[row.customer] < start &&
        (!firstReturn || row.day < firstReturn)
      )
        firstReturns.set(row.customer, row.day);
      const customer = customers.get(row.customer) ?? {
        name: `Cliente ${row.customer}`,
        visits: 0,
        revenue: 0,
        lastPurchase: row.day,
        cohort: first[row.customer].slice(0, 7),
      };
      customer.visits++;
      customer.revenue += row.amount;
      if (row.day > customer.lastPurchase) customer.lastPurchase = row.day;
      customers.set(row.customer, customer);
    }
  }
  const cohort = Object.values(first).filter((day) => day < start).length;
  const returnsByDay = new Map<string, number>();
  for (const day of firstReturns.values())
    returnsByDay.set(day, (returnsByDay.get(day) ?? 0) + 1);
  const daily: {
    date: string;
    revenue: number;
    cumulative: number;
    retention: number | null;
  }[] = [];
  let cumulative = 0;
  let runningReturns = 0;
  const current = new Date(`${start}T12:00:00Z`);
  const last = new Date(`${end}T12:00:00Z`);
  for (
    let count = 0;
    current <= last && count < 4000;
    count++, current.setUTCDate(current.getUTCDate() + 1)
  ) {
    const day = current.toISOString().slice(0, 10);
    const amount = days.get(day) ?? 0;
    cumulative += amount;
    runningReturns += returnsByDay.get(day) ?? 0;
    daily.push({
      date: day,
      revenue: amount,
      cumulative,
      retention: cohort ? (runningReturns / cohort) * 100 : null,
    });
  }
  return {
    start,
    end,
    revenue,
    transactions: selected.length,
    ticket: selected.length ? revenue / selected.length : 0,
    daily,
    sellers: [...sellers.values()].sort((a, b) => b.revenue - a.revenue),
    cohort,
    returned: firstReturns.size,
    newCustomers: [...customers.keys()].filter((id) => first[id] >= start)
      .length,
    retention: cohort ? (firstReturns.size / cohort) * 100 : null,
    customers: [...customers.values()]
      .sort((a, b) => b.revenue - a.revenue)
      .slice(0, 40),
  };
}
