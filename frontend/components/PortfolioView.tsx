"use client";

import { useMemo, useState } from "react";

import { AllocationItem, Flag, Holding, PortfolioSummary } from "@/lib/api";
import { formatMoney, formatPct, formatShare, signedMoney } from "@/lib/format";

const SECTOR_THRESHOLD = 35;
// Colour follows the asset class, not its rank, so classes look the same in every portfolio.
const CLASS_COLOR: Record<string, string> = {
  Equity: "var(--series-1)",
  "Fixed Income": "var(--series-3)",
  Cash: "var(--series-2)",
};

// Labels the sector check does not measure, and why. Any other counted_as value is a recognized sector.
const NOT_MEASURED: Record<string, string> = {
  "Not broken down": "Spans many sectors, so not measured",
  "Outside this check": "Not a stock sector, so not measured",
  Unclassified: "Not a sector this review recognizes",
};

export default function PortfolioView({ summary, flags }: { summary: PortfolioSummary; flags: Flag[] }) {
  // The engine decided which sectors are above the limit. Rounded percentages cannot settle that again here.
  const raised = new Map(
    flags
      .filter((f) => f.rule_id === "concentration_sector")
      .flatMap((f) => ((f.evidence.sector_labels ?? [f.evidence.sector]) as unknown[]).map((label) => [label, f.evidence.above_by] as const)),
  );
  const older = summary.sector_allocation.some((s) => !s.counted_as);
  const sectorLimit = summary.rule_checks?.find((c) => c.rule_id === "concentration_sector");
  return (
    <div className="space-y-6">
      <div className="grid gap-6 lg:grid-cols-2">
        <section className="panel" aria-label="Asset allocation">
          <h2 className="panel-title">Asset allocation</h2>
          <AssetBar items={summary.asset_allocation} />
          <h3 className="mt-7 text-sm font-semibold">By account type</h3>
          <Bars items={summary.account_type_allocation} />
        </section>
        <section className="panel" aria-label="Sector allocation">
          <h2 className="panel-title">Sector allocation</h2>
          <Bars
            items={summary.sector_allocation}
            limit={sectorLimit && "threshold_pct" in sectorLimit ? sectorLimit.threshold_pct : SECTOR_THRESHOLD}
            raised={raised}
          />
          <p className="mt-4 text-xs text-muted">
            Sectors are the labels in the file. Funds are not looked through to their underlying holdings, and the threshold{" "}
            {older ? "does not apply to cash" : "applies to recognized sectors only"}.
          </p>
        </section>
      </div>
      <Holdings holdings={summary.holdings} />
    </div>
  );
}

function AssetBar({ items }: { items: AllocationItem[] }) {
  const color = (name: string) => CLASS_COLOR[name] ?? "var(--series-other)";
  return (
    <>
      <div
        role="img"
        aria-label={items.map((i) => `${i.name} ${formatPct(i.weight_pct)}`).join(", ")}
        className="mt-4 flex h-7 gap-0.5"
      >
        {items.filter((i) => i.market_value > 0).map((i) => (
          <div key={i.name} title={`${i.name}: ${formatPct(i.weight_pct)}, ${formatMoney(i.market_value)}`} className="min-w-[3px] rounded-[4px]" style={{ flex: `${i.weight_pct} 1 0`, background: color(i.name) }} />
        ))}
      </div>
      <dl className="mt-3 divide-y divide-line text-sm">
        {items.map((i) => (
          <div key={i.name} className="flex items-center gap-3 py-2">
            <dt className="flex min-w-0 flex-1 items-center gap-2">
              <span aria-hidden="true" className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ background: color(i.name) }} />
              <span className="min-w-0">
                {i.name}
                {i.counted_as && i.counted_as !== i.name && (
                  <span className="block text-xs text-muted">
                    {i.counted_as === "Unclassified" ? "Not settled by this label: confirm what it holds" : `Counted as ${i.counted_as.toLowerCase()} in the checks`}
                  </span>
                )}
              </span>
            </dt>
            <dd className="text-muted tabular-nums">{formatMoney(i.market_value)}</dd>
            <dd className="w-14 text-right font-medium tabular-nums">{formatPct(i.weight_pct)}</dd>
          </div>
        ))}
      </dl>
    </>
  );
}

/** What the checks make of a sector label, when that is not obvious from the label. */
function sectorNote(item: AllocationItem, items: AllocationItem[]): string | undefined {
  if (!item.counted_as) return undefined;
  const together = items.filter((i) => i.counted_as === item.counted_as);
  if (NOT_MEASURED[item.counted_as] || together.length === 1) return NOT_MEASURED[item.counted_as];
  return `Counted in ${item.counted_as}, ${formatPct(together.reduce((sum, i) => sum + i.weight_pct, 0))} in all`;
}

function Bars({ items, limit, raised }: { items: AllocationItem[]; limit?: number; raised?: Map<unknown, unknown> }) {
  // With a threshold line the scale must reach it; otherwise the largest bar fills the row.
  const scale = Math.max(limit ? limit * 1.15 : 0, ...items.map((i) => i.weight_pct), 1);
  return (
    <div className="relative mt-3">
      <ul className="space-y-3 text-sm">
        {items.map((i) => {
          const over = raised?.has(i.name) ?? false;
          const aboveBy = raised?.get(i.name);
          const note = limit === undefined ? undefined : sectorNote(i, items);
          const measured = limit !== undefined && !NOT_MEASURED[i.counted_as ?? ""];
          return (
            <li key={i.name} title={`${i.name}: ${formatPct(i.weight_pct)}, ${formatMoney(i.market_value)}`}>
              <div className="flex justify-between gap-3">
                <span className="min-w-0">{i.name}{over && <span className="ml-2 text-xs font-medium text-high">Above threshold{typeof aboveBy === "number" && ` by ${formatMoney(aboveBy, true)}`}</span>}</span>
                <span className="shrink-0 tabular-nums"><span className="text-muted">{formatMoney(i.market_value)}</span><span className="ml-3 inline-block min-w-12 text-right font-medium">{limit === undefined ? formatPct(i.weight_pct) : formatShare(i.weight_pct, limit)}</span></span>
              </div>
              {note && <p className="text-xs text-muted">{note}</p>}
              <div className="relative mt-1 h-2">
                <div
                  className="h-2 rounded-r-[4px]"
                  style={{ width: `${(i.weight_pct / scale) * 100}%`, background: over ? "var(--over)" : measured || limit === undefined ? "var(--accent)" : "var(--series-other)" }}
                />
                {measured && <span aria-hidden="true" className="absolute -inset-y-0.5 border-l-2 border-ink" style={{ left: `${(limit / scale) * 100}%` }} />}
              </div>
            </li>
          );
        })}
      </ul>
      {limit !== undefined && (
        <p className="mt-3 flex items-center gap-2 text-xs text-muted">
          <span aria-hidden="true" className="inline-block h-3 border-l-2 border-ink" />
          {formatPct(limit, 0)} sector review threshold
        </p>
      )}
    </div>
  );
}

type SortKey = "ticker" | "asset_class" | "account_type" | "market_value" | "unrealized_gain_loss";

/** Same security held in several accounts, combined the way the concentration rule sees it. */
function consolidate(rows: Holding[]): Holding[] {
  const positions = new Map<string, Holding>();
  for (const row of rows) {
    const seen = positions.get(row.ticker);
    if (!seen) positions.set(row.ticker, { ...row });
    else {
      seen.market_value += row.market_value;
      seen.cost_basis += row.cost_basis;
      seen.unrealized_gain_loss += row.unrealized_gain_loss;
      seen.weight_pct += row.weight_pct;
      if (!seen.account_type.split(", ").includes(row.account_type)) seen.account_type += `, ${row.account_type}`;
    }
  }
  return [...positions.values()];
}

function Holdings({ holdings }: { holdings: Holding[] }) {
  const [search, setSearch] = useState("");
  const [account, setAccount] = useState("");
  const [combine, setCombine] = useState(true);
  const [sort, setSort] = useState<{ key: SortKey; ascending: boolean }>({ key: "market_value", ascending: false });
  const accounts = useMemo(() => [...new Set(holdings.map((h) => h.account_type))].sort(), [holdings]);
  const repeated = useMemo(() => new Set(holdings.map((h) => h.ticker)).size < holdings.length, [holdings]);

  const rows = useMemo(() => {
    const words = search.toLowerCase().split(/\s+/).filter(Boolean);
    const matching = holdings.filter(
      (h) =>
        (!account || h.account_type === account) &&
        words.every((w) => `${h.ticker} ${h.security_name} ${h.sector} ${h.asset_class}`.toLowerCase().includes(w)),
    );
    const list = combine ? consolidate(matching) : matching;
    return [...list].sort((a, b) => {
      const x = a[sort.key];
      const y = b[sort.key];
      const order = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
      return sort.ascending ? order : -order;
    });
  }, [holdings, search, account, combine, sort]);

  const total = rows.reduce((sum, h) => sum + h.market_value, 0);
  const gain = rows.reduce((sum, h) => sum + h.unrealized_gain_loss, 0);
  const weight = rows.reduce((sum, h) => sum + h.weight_pct, 0);
  const largest = Math.max(...rows.map((h) => h.weight_pct), 1);

  function header(key: SortKey, label: string, numeric = false, secondary = false) {
    const active = sort.key === key;
    return (
      <th aria-sort={active ? (sort.ascending ? "ascending" : "descending") : "none"} className={`py-2 pr-3 font-medium md:pr-4 ${numeric ? "text-right" : ""} ${secondary ? "hidden md:table-cell" : ""}`}>
        <button type="button" className="rounded hover:text-ink" onClick={() => setSort({ key, ascending: active ? !sort.ascending : !numeric })}>
          {label}
          <span aria-hidden="true" className={active ? "ml-1 text-accent-text" : "ml-1 opacity-0"}>{sort.ascending ? "↑" : "↓"}</span>
        </button>
      </th>
    );
  }

  return (
    <section className="panel" aria-label="Holdings">
      <div className="flex flex-wrap items-end gap-3">
        <h2 className="panel-title mr-auto self-center">Holdings</h2>
        {repeated && (
          <label className="flex min-h-9 items-center gap-2 text-sm">
            <input type="checkbox" checked={combine} onChange={(e) => setCombine(e.target.checked)} />
            Combine across accounts
          </label>
        )}
        <div className="w-44">
          <label htmlFor="holdings-account" className="sr-only">Account type</label>
          <select id="holdings-account" className="field" value={account} onChange={(e) => setAccount(e.target.value)}>
            <option value="">All account types</option>
            {accounts.map((a) => <option key={a}>{a}</option>)}
          </select>
        </div>
        <div className="w-full sm:w-56">
          <label htmlFor="holdings-search" className="sr-only">Search holdings</label>
          <input id="holdings-search" type="search" className="field" placeholder="Search holdings" value={search} onChange={(e) => setSearch(e.target.value)} />
        </div>
      </div>
      <div className="relative mt-3 overflow-x-auto">
        <table className="w-full text-sm md:min-w-[46rem]">
          <thead>
            <tr className="border-b text-left text-xs text-muted">
              {header("ticker", "Holding")}
              {header("asset_class", "Class and sector", false, true)}
              {header("account_type", "Account", false, true)}
              {header("market_value", "Value", true)}
              <th className="py-2 pr-3 font-medium md:w-40 md:pr-4">Weight</th>
              {header("unrealized_gain_loss", "Gain/loss", true)}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map((h, index) => (
              <tr key={`${h.ticker}-${h.account_type}-${index}`}>
                <td className="py-2.5 pr-4">
                  <span className="font-medium">{h.ticker}</span>
                  <span className="block text-muted">{h.security_name}</span>
                  {h.security_type && (
                    <span className="block text-xs text-muted">
                      {h.security_type}
                      {h.type_source === "name" ? ", from its name" : h.type_source === "assumed" ? ", assumed" : ""}
                    </span>
                  )}
                </td>
                <td className="hidden py-2.5 pr-4 md:table-cell">{h.asset_class}<span className="block text-muted">{h.sector}</span></td>
                <td className="hidden py-2.5 pr-4 text-muted md:table-cell">{h.account_type}</td>
                <td className="py-2.5 pr-3 text-right tabular-nums md:pr-4">{formatMoney(h.market_value)}</td>
                <td className="py-2.5 pr-4">
                  <span className="flex items-center gap-2 tabular-nums">
                    <span className="w-11 text-right">{formatPct(h.weight_pct)}</span>
                    <span aria-hidden="true" className="hidden h-1.5 flex-1 md:block"><span className="block h-1.5 rounded-r-full bg-accent" style={{ width: `${(h.weight_pct / largest) * 100}%` }} /></span>
                  </span>
                </td>
                <td className="py-2.5 pr-3 text-right tabular-nums md:pr-4">
                  <span className={h.unrealized_gain_loss < 0 ? "text-loss" : h.unrealized_gain_loss > 0 ? "text-gain" : "text-muted"}>{signedMoney(h.unrealized_gain_loss)}</span>
                  {h.cost_basis > 0 && <span className="block text-muted">{h.unrealized_gain_loss > 0 ? "+" : ""}{formatPct((h.unrealized_gain_loss / h.cost_basis) * 100)}</span>}
                </td>
              </tr>
            ))}
          </tbody>
          {rows.length > 0 && (
            <tfoot>
              <tr className="border-t border-line-strong font-medium tabular-nums">
                <td className="py-2.5 pr-3 md:pr-4">{rows.length} {combine ? "position" : "row"}{rows.length === 1 ? "" : "s"} shown</td>
                <td className="hidden md:table-cell" colSpan={2} />
                <td className="py-2.5 pr-4 text-right">{formatMoney(total)}</td>
                <td className="py-2.5 pr-4"><span className="inline-block w-11 text-right">{formatPct(weight)}</span></td>
                <td className="py-2.5 pr-4 text-right">{signedMoney(gain)}</td>
              </tr>
            </tfoot>
          )}
        </table>
        {rows.length === 0 && <p className="py-6 text-sm text-muted">No holding matches. Clear the search or choose another account type.</p>}
      </div>
      {holdings.some((h) => h.type_source === "name" || h.type_source === "assumed") && (
        <p className="mt-3 text-xs text-muted">
          Where the file gives no security_type, a name with ETF or Fund in it is read as a fund and anything else as one company. To correct a
          holding, add that column (Company or Fund) and analyze the file again.
        </p>
      )}
    </section>
  );
}
