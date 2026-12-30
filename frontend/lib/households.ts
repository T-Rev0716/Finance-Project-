import { apiFetch } from './api';
import { formatDateTime } from './format';

/** The list in backend/app/account_types.py, which uploaded files use too. A test keeps the two in step. */
export const ACCOUNT_TYPES = ['Unknown', 'Taxable', 'Individual', 'Joint', 'Savings', 'Traditional IRA', 'Rollover IRA', 'Roth IRA', '401(k)', '403(b)', 'Other'] as const;
export const CASH_FLOW_KINDS = {
  income: 'Income',
  withdrawal: 'Withdrawal from savings or investments',
  essential: 'Essential spending',
  discretionary: 'Discretionary spending',
  irregular: 'Irregular spending',
} as const;

export type Evidence = 'estimated' | 'confirmed';
export interface Member { id: string; name: string; retirement_date: string | null }
export interface Goal { id: string; name: string; priority: 'essential' | 'important' | 'aspirational'; target_date: string | null; amount: string | null }
export interface Account { id: string; name: string; owner_ids: string[]; account_type: (typeof ACCOUNT_TYPES)[number]; balance: string | null; as_of: string | null; evidence: Evidence }
export interface CashFlow { id: string; name: string; kind: keyof typeof CASH_FLOW_KINDS; amount: string | null; frequency: 'monthly' | 'annual'; evidence: Evidence }
export interface Profile {
  name: string; as_of: string; members: Member[]; goals: Goal[]; accounts: Account[]; cash_flows: CashFlow[];
  cash_flow_complete: boolean; priorities: string; risk_tolerance: 'unknown' | 'conservative' | 'moderate' | 'aggressive'; risk_capacity_notes: string;
}
export interface Household {
  id: number; version: number; updated_at: string; profile: Profile;
  summary: { known_account_total: string | null; account_total_complete: boolean; valuation_dates: string[]; mixed_valuation_dates: boolean;
    annual_known: Record<CashFlow['kind'], string>; annual_known_expenses: string; monthly_net: string | null; annual_net: string | null;
    /** Null until the inventory is complete, and while no withdrawal is entered. */
    monthly_withdrawals: string | null; monthly_after_withdrawals: string | null; annual_after_withdrawals: string | null;
    cash_flow_complete: boolean; estimated_items: number; missing_information: string[] };
}
export interface HouseholdListItem { id: number; name: string; version: number }
export interface HouseholdVersion { version: number; created_at: string; profile: Profile }
/** The version an analysis keeps, and the latest one the profile has since. */
export interface AttachedVersion { version: number; latest_version: number; latest_saved_at: string }
export interface HouseholdContext extends AttachedVersion { household_id: number; linked_at: string; profile: Profile }
/** Empty while the attached version is the latest. */
export function newerVersion({ version, latest_version, latest_saved_at }: AttachedVersion): string {
  if (!(latest_version > version)) return '';
  return `Version ${latest_version} of this profile was saved on ${formatDateTime(latest_saved_at)}. This analysis keeps version ${version}. `
    + 'To use the newer one, analyze the file again and attach it there.';
}
export class HouseholdError extends Error { constructor(message: string, public status: number) { super(message); } }
export async function householdRequest<T>(path: string, method = 'GET', payload?: unknown): Promise<T> {
  const response = await apiFetch(path, { method,
    headers: { 'Content-Type': 'application/json' }, body: payload === undefined ? undefined : JSON.stringify(payload) });
  const data = await response.json();
  if (!response.ok) {
    const detail = data.detail;
    const message = typeof detail === 'string' ? detail : Array.isArray(detail)
      ? detail.map((d: { loc: (string | number)[]; msg: string }) => `${d.loc.filter(x => x !== 'body').join(' → ')}: ${d.msg}`).join('; ')
      : 'Unable to save household. Please try again.';
    throw new HouseholdError(message, response.status);
  }
  return data;
}
export function emptyProfile(): Profile {
  return { name: '', as_of: new Date().toLocaleDateString('en-CA'), members: [], goals: [], accounts: [], cash_flows: [],
    cash_flow_complete: false, priorities: '', risk_tolerance: 'unknown', risk_capacity_notes: '' };
}
export function demoProfile(): Profile {
  const today = new Date().toLocaleDateString('en-CA');
  return { name: 'Morgan & Avery · fictional household', as_of: today,
    priorities: 'Retire together, spend time with family, and keep room in the budget for travel and home repairs.',
    risk_tolerance: 'moderate', risk_capacity_notes: 'Discuss how an early market decline would affect planned withdrawals. Capacity for loss has not yet been established.',
    members: [{ id: 'morgan', name: 'Morgan', retirement_date: '2030-06-01' }, { id: 'avery', name: 'Avery', retirement_date: '2030-06-01' }],
    goals: [{ id: 'retirement', name: 'Retirement spending per year', priority: 'essential', target_date: '2030-06-01', amount: '72000' },
      { id: 'travel', name: 'Family trip', priority: 'aspirational', target_date: '2031-07-01', amount: null }],
    accounts: [{ id: 'ira', name: 'Morgan retirement account', owner_ids: ['morgan'], account_type: 'Traditional IRA', balance: '520000', as_of: today, evidence: 'estimated' },
      { id: 'reserve', name: 'Joint savings', owner_ids: ['morgan','avery'], account_type: 'Savings', balance: '40000', as_of: today, evidence: 'estimated' }],
    cash_flows: [{ id: 'pay', name: 'Take-home pay', kind: 'income', amount: '9000', frequency: 'monthly', evidence: 'estimated' },
      { id: 'essential', name: 'Housing, food and core bills', kind: 'essential', amount: '4200', frequency: 'monthly', evidence: 'estimated' },
      { id: 'fun', name: 'Travel and discretionary spending', kind: 'discretionary', amount: '1200', frequency: 'monthly', evidence: 'estimated' },
      { id: 'repairs', name: 'Home and vehicle reserve', kind: 'irregular', amount: '12000', frequency: 'annual', evidence: 'estimated' }],
    cash_flow_complete: true };
}
