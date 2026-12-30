// Friendly names for the bundled fictional portfolios. A file without an entry still
// works: its name is derived from the filename.
const DETAILS: Record<string, { title: string; summary: string }> = {
  "margaret_retiree_tech_heavy.csv": {
    title: "Margaret, retired at 62",
    summary: "Conservative profile with 40% in technology",
  },
  "growth_concentrated.csv": {
    title: "Concentrated growth",
    summary: "Moderate profile led by one large holding",
  },
  "conservative_mismatch.csv": {
    title: "Conservative, equity-heavy",
    summary: "70% equity against a low stated tolerance",
  },
  "retiree_cash_drag.csv": {
    title: "Retiree with elevated cash",
    summary: "Income goal with 18% held in cash",
  },
};

export function sampleDetails(file: string): { title: string; summary: string } {
  const words = file.replace(/\.csv$/i, "").replaceAll("_", " ");
  return DETAILS[file] ?? { title: words.charAt(0).toUpperCase() + words.slice(1), summary: "Sample portfolio" };
}

/** Samples get their friendly name; an uploaded file keeps the name the advisor knows. */
export function portfolioTitle(file: string): string {
  return DETAILS[file]?.title ?? file;
}

const COLUMNS =
  "ticker,security_name,asset_class,sector,shares,market_value,cost_basis,account_type,risk_tolerance,client_goal,security_type,issuer";
const EXAMPLE = [
  "VTI,Vanguard Total Stock Market ETF,Equity,Diversified,100,30000.00,24000.00,Taxable,Moderate,Growth,Fund,",
  "BND,Vanguard Total Bond Market ETF,Fixed Income,Bond,250,18000.00,18500.00,Traditional IRA,Moderate,Growth,Fund,",
  "GOOGL,Alphabet Inc Class A,Equity,Communication Services,25,4500.00,3600.00,Taxable,Moderate,Growth,Company,Alphabet",
  "GOOG,Alphabet Inc Class C,Equity,Communication Services,20,3600.00,3000.00,Taxable,Moderate,Growth,Company,Alphabet",
];
export const TEMPLATE_URL = `data:text/csv;charset=utf-8,${encodeURIComponent([COLUMNS, ...EXAMPLE, ""].join("\n"))}`;
