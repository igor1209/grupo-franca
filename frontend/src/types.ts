export interface Lead {
  id: number;
  name: string;
  company: string;
  contact: string;
  origin: string;
  target: string;
  phase: string;
  need: string;
  notes: string;
  followup: string;
  paused: number;
  blocked: number;
  created: string;
  updated: string;
}
export interface Meeting {
  id: number;
  lead_id: number;
  start: string;
  end: string;
  name: string;
  company: string;
}
export interface Message {
  id: number;
  lead_id: number;
  role: string;
  text: string;
  created: string;
  provider: string;
  name?: string;
  company?: string;
  contact?: string;
}
export interface Step {
  kind: "task" | "message" | "wait";
  text: string;
  hours: number;
}
export interface Cadence {
  id: number;
  name: string;
  steps: string;
  created: string;
}
export interface Run {
  id: number;
  lead_id: number;
  cadence_id: number;
  step: number;
  due: string;
  status: string;
}
export interface Config {
  provider: string;
  openai_model: string;
  local_model: string;
  local_url: string;
  daily_limit: number;
  start: number;
  end: number;
  outbound: string;
  inbound: string;
  question: string;
  invite: string;
  knowledge: string;
  company: string;
  owner: string;
}
export interface LuizaStats {
  conversations: number;
  over_30s: number;
  seconds_total: number;
  seconds_avg: number;
  contacts: number;
  qualified: number;
  temperatures: { frio: number; morno: number; quente: number };
}
export interface LuizaConversation {
  cid: string;
  created: string;
  seconds: number;
  lead_id: number | null;
  name: string;
  company: string;
  known: number;
  temperature: string;
}
export interface Proposal {
  id: number;
  lead_id: number;
  name: string;
  company: string;
  agent: string;
  tipo: string;
  valor_proposto: string;
  valor_base: string;
  valor_anterior: string | null;
  fatos_contados: number;
  justificativa: string;
  evidencias: { campo: string; trecho: string }[];
  status: "pendente" | "aprovada" | "rejeitada" | "obsoleta";
  created: string;
  decided_at: string | null;
  motivo: string;
}
export interface State {
  telephony_hold?: boolean;
  proposals?: Proposal[];
  secret_vault?: { salt: string; check: string } | null;
  secret_notes?: Record<string, string>;
  security_alerts?: { hours: number; total: number; last: string; counts: Record<string, number> } | null;
  user?: User;
  lead_temperature?: Record<number, string>;
  luiza_info?: Record<number, { facts: { field: string; value: string; created: string }[]; notes: { text: string; created: string }[] }>;
  luiza?: Record<number, LuizaStats> | null;
  luiza_recent?: LuizaConversation[];
  team?: Team;
  leads: Lead[];
  meetings: Meeting[];
  phases: Record<string, string>;
  config: Config;
  now: string;
  key_ready: boolean;
  workspace: {
    meta: Record<string, { tags: string; owner: string }>;
    history: Message[];
    cadences: Cadence[];
    runs: Run[];
    usage: {
      id: number;
      created: string;
      provider: string;
      tokens: number;
      status: string;
    }[];
  };
}
export interface Detail {
  lead: Lead;
  messages: Message[];
  summary: string;
  meeting: Meeting | null;
}
export type Page =
  | "dashboard"
  | "growth"
  | "contacts"
  | "inbox"
  | "pipeline"
  | "agenda"
  | "history"
  | "cadences"
  | "integrations"
  | "settings"
  | "blocked"
  | "ai"
  | "team"
  | "mail";
export type Action = (
  data: Record<string, unknown>,
  /** Mensagem de sucesso mostrada ao concluir (sem ela, só erros aparecem). */
  ok?: string,
) => Promise<Record<string, unknown> | null>;

export interface User {
  id: number;
  name: string;
  username: string;
  role: "manager" | "seller";
  permissions: string[];
  active: number;
  target: number;
  must_change: number;
  created: string;
}
export interface SiteResponse {
  total: number;
  responded: number;
  waiting: number;
  waiting_over_1h: number;
  median_minutes: number | null;
}
export interface Team {
  site_response?: SiteResponse;
  users: User[];
  assignments: Record<string, number>;
  stages: Record<string, string>;
  stage_labels: Record<string, string>;
  permission_labels: Record<string, string>;
}
export interface Session {
  token: string;
  setup_required: boolean;
  user: User | null;
  mfa_enabled?: boolean;
  mfa_pending?: boolean;
  mfa_setup?: boolean;
}
export function can(state: State, permission: string) {
  return (
    !state.user ||
    state.user.role === "manager" ||
    state.user.permissions.includes(permission)
  );
}

export const COMMERCIAL_STAGES: Record<string,string> = {
  new:'Novos', contacted:'Contatados', qualified:'Qualificados', meeting:'Reunião',
  proposal:'Proposta', won:'Ganho', lost:'Perdido',
};
export function commercialStage(state:State,lead:Lead){
  return state.team?.stages[String(lead.id)] || 'new';
}

/** Origem do contato: o valor gravado continua Inbound/Outbound; a tela mostra em português. */
export const ORIGIN: Record<string, string> = { Outbound: "Prospecção ativa", Inbound: "Contato recebido" };

/** Situação do retorno, com a mesma regra do backend (vencido = antes de agora). */
export function followupStatus(lead: Lead, now: string): "none" | "overdue" | "today" | "upcoming" {
  if (!lead.followup || lead.blocked) return "none";
  if (lead.followup < now) return "overdue";
  return lead.followup.slice(0, 10) === now.slice(0, 10) ? "today" : "upcoming";
}
/** Dias inteiros desde o retorno vencido. */
export function overdueDays(lead: Lead, now: string) {
  return Math.max(0, Math.floor((Date.parse(now) - Date.parse(lead.followup)) / 86400000));
}
/** Filtro por retorno: "", overdue (vencido), today (hoje), week (próximos 7 dias) ou none (sem retorno). */
export const FOLLOWUP_FILTERS: Record<string, string> = { overdue: "Vencido", today: "Hoje", week: "Próximos 7 dias", none: "Sem retorno" };
export function matchFollowup(lead: Lead, now: string, filter: string) {
  if (!filter) return true;
  if (filter === "none") return !lead.followup;
  if (!lead.followup || lead.blocked) return false;
  const day = lead.followup.slice(0, 10), today = now.slice(0, 10);
  if (filter === "overdue") return lead.followup < now;
  if (filter === "today") return day === today;
  const limit = new Date(Date.parse(today + "T00:00:00Z") + 7 * 86400000).toISOString().slice(0, 10);
  return lead.followup >= now && day <= limit;
}
