import { useEffect, useState, type FormEvent } from "react";
import {IconArrowUpRight as ArrowUpRight,IconChartBar as BarChart3,IconCalendarCheck as CalendarCheck,IconGripVertical as GripVertical,IconPlus as Plus,IconTarget as Target,IconUsers as Users} from '@tabler/icons-react';
import { api, csv, date, plural } from "./api";
import { LuizaFunnel } from "./LuizaFunnel";
import { Avatar, Button, Donut, Empty, Header, LostReason, Modal, NewButton, Temperature, useConfirm } from "./components";
const DONUT_COLORS = ["var(--tag-gray)", "var(--tag-sky)", "var(--tag-purple)", "var(--tag-turquoise)", "var(--tag-yellow)", "var(--tag-green)", "var(--tag-red)"];
import { can, commercialStage, FOLLOWUP_FILTERS, followupStatus, matchFollowup, type Action, type State, type User } from "./types";

type Props = { state: State; act: Action; busy: boolean };
export const stages: Record<string, string> = {
  new: "Novos",
  contacted: "Contatados",
  qualified: "Em conversa",
  meeting: "Demonstração",
  proposal: "Proposta",
  won: "Ganho",
  lost: "Perdido",
};
const tones = ["blue", "amber", "violet", "cyan", "violet", "green", "red"];
export const stageOf = commercialStage;

const ALERT_LABELS: Record<string, [string, string]> = {
  login: ["senha errada", "senhas erradas"],
  mfa: ["código do autenticador errado", "códigos do autenticador errados"],
  rate_limit: ["bloqueio por excesso de tentativas", "bloqueios por excesso de tentativas"],
  origin: ["acesso de origem não permitida", "acessos de origem não permitida"],
  payload: ["envio grande demais bloqueado", "envios grandes demais bloqueados"],
};

function SecurityAlert({ alerts }: { alerts: NonNullable<State["security_alerts"]> }) {
  const parts = Object.entries(alerts.counts).map(([key, n]) => {
    const [one, many] = ALERT_LABELS[key] ?? [key, key];
    return `${n} ${n === 1 ? one : many}`;
  });
  return (
    <div role="alert" className="calendar-notice error">
      Segurança: {alerts.total === 1 ? "1 tentativa de acesso falhou" : `${alerts.total} tentativas de acesso falharam`} nas
      últimas {alerts.hours} h ({parts.join(", ")}). Última em {new Date(alerts.last).toLocaleString("pt-BR")}. Se não
      reconhece, troque as senhas e encerre sessões em Sessões ativas.
    </div>
  );
}

const minutes = (m: number | null) => (m === null ? "—" : m < 60 ? `${m} min` : `${Math.floor(m / 60)}h ${m % 60}m`);

/** Contatos do formulário do site: quantos foram respondidos e em quanto tempo (1ª ação no CRM). */
function SiteResponseCard({ site }: { site: import("./types").SiteResponse }) {
  const cards = [
    ["Recebidos", site.total, "contatos do formulário do site"],
    ["Respondidos", Math.round((100 * site.responded) / site.total) + "%", "mudaram de etapa ou receberam mensagem"],
    ["Tempo até responder", minutes(site.median_minutes), "mediana, da chegada à 1ª ação"],
    ["Esperando há +1 h", site.waiting_over_1h, "sem nenhuma ação ainda"],
  ] as const;
  return (
    <section className="card work-pad" aria-label="Contatos do site">
      <div className="work-title">
        <h2>Contatos do site</h2>
      </div>
      <div className="work-stats">
        {cards.map(([label, value, hint]) => (
          <article className="card" key={label} title={hint}>
            <span>{label}</span>
            <b>{value}</b>
          </article>
        ))}
      </div>
    </section>
  );
}

export function Overview({
  state,
  open,
  navigate,
  newContact,
}: {
  state: State;
  open: (id: number) => void;
  navigate: (page: import("./types").Page) => void;
  newContact: () => void;
}) {
  const won = state.leads.filter((l) => stageOf(state, l) === "won").length;
  const due = state.leads
    .filter((l) => l.followup && l.followup <= state.now && !l.blocked)
    .sort((a, b) => a.followup.localeCompare(b.followup));
  const upcoming = state.meetings
    .filter((m) => m.start >= state.now)
    .sort((a, b) => a.start.localeCompare(b.start));
  const cards = [
    ["Contatos", state.leads.length, Users],
    [
      "Em andamento",
      state.leads.filter((l) =>
        ["qualified", "meeting", "proposal"].includes(stageOf(state, l)),
      ).length,
      Target,
    ],
    ["Reuniões futuras", upcoming.length, CalendarCheck],
    ["Vendas registradas", won, BarChart3],
  ] as const;
  return (
    <>
      <Header
        title="Visão geral"
        description={
          state.user?.role === "manager"
            ? "Sua operação comercial."
            : "Sua carteira de clientes."
        }
      >
        {can(state, "create") && <NewButton onClick={newContact} />}
      </Header>
      {state.security_alerts && <SecurityAlert alerts={state.security_alerts} />}
      <div className="work-stats">
        {cards.map(([label, value, Icon]) => (
          <article className="card" key={label}>
            <Icon size={18} />
            <span>{label}</span>
            <b>{value}</b>
          </article>
        ))}
      </div>
      {!!state.team?.site_response?.total && <SiteResponseCard site={state.team.site_response} />}
      {state.luiza && <LuizaFunnel stats={state.luiza} />}
      <div className="work-home-grid">
        <section className="card work-pad">
          <div className="work-title">
            <h2>Funil comercial</h2>
            <Button variant="text" onClick={() => navigate("pipeline")}>
              Abrir funil <ArrowUpRight size={15} />
            </Button>
          </div>
          <Donut label="Contatos por etapa" parts={Object.entries(stages).map(([key, label], i) => ({
            label,
            value: state.leads.filter((l) => stageOf(state, l) === key).length,
            color: DONUT_COLORS[i] || "var(--tag-gray)",
          }))} />
        </section>
        <section className="card work-pad">
          <div className="work-title">
            <h2>Retornos pendentes</h2>
            <span className="count-badge">{due.length}</span>
          </div>
          {due.length ? (
            due.slice(0, 5).map((l) => (
              <button
                className="work-list-row"
                key={l.id}
                onClick={() => open(l.id)}
              >
                <Avatar name={l.name || l.company} />
                <span>
                  <b>{l.name || l.company}</b>
                  <small>{date(l.followup)}</small>
                </span>
                <ArrowUpRight size={15} />
              </button>
            ))
          ) : (
            <Empty
              title="Tudo em dia"
              description="Seus retornos aparecerão aqui."
            />
          )}
        </section>
      </div>
      <section className="card work-pad">
        <div className="work-title">
          <h2>Próximas reuniões</h2>
          <Button variant="text" onClick={() => navigate("agenda")}>
            Ver agenda <ArrowUpRight size={15} />
          </Button>
        </div>
        {upcoming.length ? (
          upcoming.slice(0, 4).map((m) => (
            <button
              className="work-list-row"
              key={m.id}
              onClick={() => open(m.lead_id)}
            >
              <CalendarCheck size={20} />
              <span>
                <b>{m.name || m.company}</b>
                <small>{date(m.start)}</small>
              </span>
              <ArrowUpRight size={15} />
            </button>
          ))
        ) : (
          <p>Nenhuma reunião agendada.</p>
        )}
      </section>
    </>
  );
}

export function SalesPipeline({
  state,
  act,
  busy,
  open,
  newContact,
}: Props & { open: (id: number) => void; newContact: () => void }) {
  const [drag, setDrag] = useState<number | null>(null),
    [over, setOver] = useState(""),
    [q, setQ] = useState(""),
    [owner, setOwner] = useState(""),
    [followup, setFollowup] = useState(""),
    [losing, setLosing] = useState<number | null>(null);
  const labels = state.team?.stage_labels || stages;
  const rows = state.leads.filter(
    (l) =>
      (l.name + " " + l.company + " " + l.contact)
        .toLowerCase()
        .includes(q.toLowerCase()) &&
      (!owner || state.team?.assignments[l.id] === Number(owner)) &&
      matchFollowup(l, state.now, followup),
  );
  async function move(id: number, key: string) {
    // Perdido exige motivo: abre o modal em vez de mover direto.
    if (key === "lost" && !busy && can(state, "move")) setLosing(id);
    else if (!busy && can(state, "move"))
      await act({ action: "team_move", id, stage: key });
    setDrag(null);
    setOver("");
  }
  return (
    <>
      <Header
        title="Funil comercial"
        description="Arraste os contatos entre as etapas."
      >
        {can(state, "create") && <NewButton onClick={newContact} />}
      </Header>
      <div className="toolbar work-filter">
        <input
          aria-label="Buscar no funil"
          placeholder="Buscar contato…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <select aria-label="Filtrar por retorno" value={followup} onChange={(e) => setFollowup(e.target.value)}>
          <option value="">Retorno: todos</option>
          {Object.entries(FOLLOWUP_FILTERS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        {state.user?.role === "manager" && (
          <select
            aria-label="Filtrar responsável"
            value={owner}
            onChange={(e) => setOwner(e.target.value)}
          >
            <option value="">Todos os responsáveis</option>
            {state.team?.users.map((u) => (
              <option key={u.id} value={u.id}>
                {u.name}
              </option>
            ))}
          </select>
        )}
      </div>
      {losing !== null && (
        <LostReason
          name={(() => { const l = state.leads.find((x) => x.id === losing); return l ? l.name || l.company : ""; })()}
          busy={busy}
          save={(reason) => act({ action: "team_move", id: losing, stage: "lost", reason })}
          close={() => setLosing(null)}
        />
      )}
      <p className="board-hint">Deslize para ver todas as etapas. Arraste o cartão ou use “Mover” para trocar de etapa.</p>
      <div className="sales-board">
        {Object.entries(labels).map(([key, label], index) => {
          const leads = rows.filter((l) => stageOf(state, l) === key);
          return (
            <section
              key={key}
              className={
                "sales-column " +
                tones[index] +
                " " +
                (over === key ? "drop-target" : "")
              }
              onDragOver={(e) => {
                if (drag !== null && !busy) {
                  e.preventDefault();
                  e.dataTransfer.dropEffect = "move";
                  setOver(key);
                }
              }}
              onDrop={(e) => {
                e.preventDefault();
                if (drag !== null) void move(drag, key);
              }}
            >
              <header>
                <span className="stage-tag" data-tone={key}>
                  {label}
                </span>
                <b>{leads.length}</b>
              </header>
              <div className="sales-cards">
                {leads.map((l) => (
                  <article
                    className={
                      "sales-lead " + (drag === l.id ? "dragging" : "")
                    }
                    key={l.id}
                    draggable={!busy && can(state, "move") && !l.blocked}
                    onDragStart={(e) => {
                      setDrag(l.id);
                      e.dataTransfer.setData("text/plain", String(l.id));
                      e.dataTransfer.effectAllowed = "move";
                    }}
                    onDragEnd={() => {
                      setDrag(null);
                      setOver("");
                    }}
                  >
                    <div className="sales-lead-title">
                      <button onClick={() => open(l.id)}>
                        <b>{l.name || l.company}</b>
                      </button>
                      <GripVertical size={15} />
                    </div>
                    <small>{l.company || "Sem empresa"}</small>
                    <small>{l.contact || "Sem contato"}</small>
                    {Boolean(l.blocked || l.paused) && (
                      <span
                        className={"status " + (l.blocked ? "red" : "amber")}
                      >
                        {l.blocked ? "Não contatar" : "IA pausada"}
                      </span>
                    )}
                    {followupStatus(l, state.now) === "overdue" && (
                      <span className="status red overdue">Retorno vencido</span>
                    )}
                    <Temperature value={state.lead_temperature?.[l.id] ?? ""} />
                    <footer>
                      <span>
                        {state.workspace.meta[l.id]?.owner || state.user?.name}
                      </span>
                      <Button
                        variant="icon"
                        title="Abrir contato"
                        onClick={() => open(l.id)}
                      >
                        <ArrowUpRight size={15} />
                      </Button>
                    </footer>
                    <select
                      aria-label={"Mover " + (l.name || l.company)}
                      value={key}
                      disabled={
                        busy || !can(state, "move") || Boolean(l.blocked)
                      }
                      onChange={(e) => void move(l.id, e.target.value)}
                    >
                      {Object.entries(labels).map(([v, t]) => (
                        <option key={v} value={v}>
                          {t}
                        </option>
                      ))}
                    </select>
                  </article>
                ))}
                {!leads.length && <p className="sales-empty">Nenhum contato</p>}
              </div>
              {key === "new" && can(state, "create") && (
                <button type="button" className="column-add" onClick={newContact}>
                  <Plus size={14} /> Novo
                </button>
              )}
            </section>
          );
        })}
      </div>
    </>
  );
}

type Performance = {
  user: User;
  leads: number;
  wins: number;
  activities: number;
  moves: number;
  contacts_worked: number;
  overdue: number;
  meetings: number;
  last_activity: string;
  conversion: number;
};
type Report = {
  rows: Performance[];
  audit: {
    id: number;
    created: string;
    action: string;
    lead_id: number | null;
    actor: string;
    contact: string | null;
    detail: string;
  }[];
  start: string;
  end: string;
};
const auditLabels: Record<string, string> = {
  wa_send: "Enviou mensagem pelo WhatsApp",
  wa_test: "Testou mensagem de WhatsApp",
  wa_connect: "Iniciou conexão de WhatsApp",
  wa_disconnect: "Desconectou WhatsApp",
  wa_connection_create: "Cadastrou conexão de WhatsApp",
  wa_connection_assign: "Alterou responsável pelo WhatsApp",
  team_move: "Mudou etapa",
  team_assign: "Distribuiu contato",
  gf_profile: "Salvou contato",
  create: "Cadastrou contato",
  notes: "Salvou acompanhamento",
  gf_mail_send: "Envio de e-mail",
  gf_mail_draft: "Preparou e-mail",
  send: "Simulação de conversa",
  retry: "Simulação de resposta",
  gf_book: "Reservou reunião",
  cancel: "Cancelou reunião",
  block: "Bloqueou contato",
  team_user_create: "Cadastrou funcionário",
  team_user_update: "Alterou acesso",
  team_user_password: "Redefiniu senha",
  team_user_mfa_reset: "Zerou autenticador",
  config: "Ajustou agente",
  gf_import_commit: "Importou contatos",
  pause: "Pausou / retomou IA",
  gf_lead_export: "Exportou dados do contato (LGPD)",
  gf_lead_delete: "Excluiu contato (LGPD)",
  gf_automation: "Ligou / desligou automação",
  gf_secret_reset: "Apagou as notas confidenciais",
};
export function Management({ state, act: run, busy }: Props) {
  const [ask, confirmDialog] = useConfirm();
  const [tab, setTab] = useState("performance"),
    [report, setReport] = useState<Report | null>(null),
    [failure, setFailure] = useState(""),
    [revision, setRevision] = useState(0),
    [adding, setAdding] = useState(false),
    [editing, setEditing] = useState<User | null>(null),
    [reset, setReset] = useState<User | null>(null),
    [assignments, setAssignments] = useState<Record<string, string>>({}),
    [query, setQuery] = useState(""),
    [selectedIds,setSelectedIds]=useState<number[]>([]),
    [batchOwner,setBatchOwner]=useState(""),
    [loading,setLoading]=useState(false),
    [who,setWho]=useState("");
  // O relatório recarrega só com período ou ação daqui (revision), não a cada atualização de 15 s da tela.
  const act: Action = async (data) => {
    const result = await run(data);
    if (result) setRevision((v) => v + 1);
    return result;
  };
  const today = state.now.slice(0, 10),
    [start, setStart] = useState(today.slice(0, 8) + "01"),
    [end, setEnd] = useState(today);
  useEffect(() => {
    let active = true;
    setFailure("");
    setLoading(true);
    setReport(null);
    api<Report>("/api/action", { action: "team_management", start, end })
      .then((r) => {
        if (active) {setReport(r);setLoading(false);}
      })
      .catch((e) => {
        if (active) {setFailure(e.message);setLoading(false);}
      });
    return () => {
      active = false;
    };
  }, [start, end, revision]);
  const auditRows = (report?.audit || []).filter((a) => !who || a.actor === who);
  const distributionRows=state.leads.filter(l=>(l.name+' '+l.company).toLowerCase().includes(query.toLowerCase()));
  const selectedVisible=selectedIds.filter(id=>state.leads.some(l=>l.id===id));
  const selectable=distributionRows.slice(0,500).map(l=>l.id);
  const allSelected=selectable.length>0&&selectable.every(id=>selectedVisible.includes(id));
  async function submitUser(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const result = await act(
      editing
        ? {
            action: "team_user_update",
            user_id: editing.id,
            permissions: f.getAll("permissions"),
            active: f.get("active") === "on",
            target: Number(f.get("target")),
          }
        : {
            action: "team_user_create",
            name: f.get("name"),
            username: f.get("username"),
            password: f.get("password"),
            permissions: f.getAll("permissions"),
          },
    );
    if (result) {
      setAdding(false);
      setEditing(null);
    }
  }
  return (
    <>
      {confirmDialog}
      <Header title="Equipe" description="Gestão comercial e acessos." />
      <div className="work-tabs">
        {[
          ["performance", "Desempenho"],
          ["users", "Usuários"],
          ["assign", "Distribuição"],
          ["audit", "Atividades"],
        ].map(([key, label]) => (
          <button
            key={key}
            className={tab === key ? "active" : ""}
            onClick={() => setTab(key)}
          >
            {label}
          </button>
        ))}
      </div>
      {failure&&<p role="alert" className="gf-error">{failure}</p>}
      {loading&&['performance','audit'].includes(tab)&&<p role="status">Atualizando indicadores…</p>}
      {tab === "performance" && (
        <>
          <div className="toolbar work-filter">
            <label>
              De
              <input
                type="date"
                value={start}
                onChange={(e) => setStart(e.target.value)}
              />
            </label>
            <label>
              Até
              <input
                type="date"
                value={end}
                onChange={(e) => setEnd(e.target.value)}
              />
            </label>
            <Button
              disabled={!report||loading||Boolean(failure)}
              onClick={() =>
                report &&
                csv(
                  "equipe-grupo-franca.csv",
                  [
                    "Pessoa",
                    "Carteira atual",
                    "Contatos trabalhados",
                    "Reuniões reais",
                    "Vendas registradas",
                    "Retornos vencidos",
                  ],
                  report.rows.map((r) => [
                    r.user.name,
                    r.leads,
                    r.contacts_worked,
                    r.meetings,
                    r.wins,
                    r.overdue,
                  ]),
                )
              }
            >
              Exportar
            </Button>
          </div>

          {report&&<><div className="work-stats">
            {[
              [
                "Vendas registradas",
                report?.rows.reduce((n, r) => n + r.wins, 0) || 0,
              ],
              [
                "Contatos trabalhados",
                report?.rows.reduce((n, r) => n + r.contacts_worked, 0) || 0,
              ],
              [
                "Reuniões reais",
                report?.rows.reduce((n, r) => n + r.meetings, 0) || 0,
              ],
              [
                "Retornos vencidos",
                report?.rows.reduce((n, r) => n + r.overdue, 0) || 0,
              ],
            ].map(([label, value]) => (
              <article className="card" key={label}>
                <span>{label}</span>
                <b>{value}</b>
              </article>
            ))}
          </div>
          <section className="card work-pad">
            <h2>Resultados por pessoa</h2>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Posição</th>
                    <th>Pessoa</th>
                    <th>Carteira atual</th>
                    <th>Trabalhados</th>
                    <th>Reuniões reais</th>
                    <th>Vendas</th>
                    <th>Retornos vencidos</th>
                    <th>Meta mensal</th>
                  </tr>
                </thead>
                <tbody>
                  {report?.rows.map((r, i) => (
                    <tr key={r.user.id}>
                      <td>{i + 1}</td>
                      <td>
                        <b>{r.user.name}</b>
                        <small className="owner">
                          {r.user.active ? "Ativo" : "Inativo"}
                        </small>
                      </td>
                      <td>{r.leads}</td>
                      <td>{r.contacts_worked}</td>
                      <td>{r.meetings}</td>
                      <td>
                        <b>{r.wins}</b>
                      </td>
                      <td>{r.overdue}</td>
                      <td>{r.user.target || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <details className="work-explanation">
              <summary>Como os números são calculados</summary>
              <p>
                Ranking por vendas registradas e contatos trabalhados no
                período. Vendas são ganhos manuais ainda ativos, na carteira
                atual da pessoa que os registrou; reaberturas são excluídas.
                Reuniões usam reservas reais da carteira atual. Simulações não
                contam como vendas ou reuniões reais. A meta é mensal; compare
                com o mês completo. Retornos e carteira refletem a situação
                atual. Esses registros não medem tempo de trabalho nem
                produtividade fora da plataforma.
              </p>
            </details>
          </section></>}
        </>
      )}
      {tab === "users" && (
        <section className="card work-pad">
          <div className="work-title">
            <h2>Usuários</h2>
            <Button variant="primary" onClick={() => setAdding(true)}>
              <Plus size={16} />
              Novo funcionário
            </Button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Nome</th>
                  <th>Usuário</th>
                  <th>Função</th>
                  <th>Status</th>
                  <th>Ações</th>
                </tr>
              </thead>
              <tbody>
                {state.team?.users.map((u) => (
                  <tr key={u.id}>
                    <td>
                      <b>{u.name}</b>
                    </td>
                    <td>{u.username}</td>
                    <td>{u.role === "manager" ? "Gerente" : "Vendedor"}</td>
                    <td>{u.active ? "Ativo" : "Inativo"}</td>
                    <td>
                      {u.role === "seller" && (
                        <div className="row-actions">
                          <Button disabled={busy} onClick={() => setEditing(u)}>
                            Acesso e meta
                          </Button>
                          <Button disabled={busy} onClick={() => setReset(u)}>
                            Nova senha
                          </Button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {tab === "assign" && (
        <section className="card work-pad">
          <div className="work-title">
            <h2>Distribuir contatos</h2>
            <input
              aria-label="Buscar para distribuir"
              placeholder="Buscar contato…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          <div className="toolbar work-filter">
            <span>{plural(selectedVisible.length, "contato selecionado", "contatos selecionados")}</span>
            <select aria-label="Responsável do lote" value={batchOwner} disabled={busy} onChange={e=>setBatchOwner(e.target.value)}>
              <option value="">Escolha o responsável</option>
              {state.team?.users.filter(u=>u.active).map(u=><option key={u.id} value={u.id}>{u.name}</option>)}
            </select>
            <Button variant="primary" disabled={busy||!selectedVisible.length||!batchOwner} onClick={async()=>{
              if(await act({action:'team_assign_many',ids:selectedVisible,user_id:Number(batchOwner)})){setSelectedIds([]);setAssignments({});}
            }}>Atribuir selecionados</Button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th><input type="checkbox" aria-label="Selecionar contatos filtrados" disabled={busy||!selectable.length} checked={allSelected} onChange={e=>setSelectedIds(e.target.checked?[...new Set([...selectedVisible,...selectable])].slice(0,500):selectedVisible.filter(id=>!selectable.includes(id)))}/></th>
                  <th>Contato</th>
                  <th>Responsável atual</th>
                  <th>Atribuir a</th>
                  <th><span className="sr-only">Ações</span></th>
                </tr>
              </thead>
              <tbody>
                {distributionRows.slice(0, 200).map((l) => (
                    <tr key={l.id}>
                      <td><input type="checkbox" aria-label={'Selecionar '+(l.name||l.company)} checked={selectedVisible.includes(l.id)} disabled={busy||(!selectedVisible.includes(l.id)&&selectedVisible.length>=500)} onChange={e=>setSelectedIds(e.target.checked?[...selectedVisible,l.id]:selectedVisible.filter(id=>id!==l.id))}/></td>
                      <td>
                        <b>{l.name || l.company}</b>
                        <small className="owner">{l.company}</small>
                      </td>
                      <td>
                        {state.workspace.meta[l.id]?.owner || "Não atribuído"}
                      </td>
                      <td>
                        <select
                          aria-label={
                            "Responsável por " + (l.name || l.company)
                          }
                          value={
                            assignments[l.id] ??
                            String(state.team?.assignments[l.id] || "")
                          }
                          onChange={(e) =>
                            setAssignments((v) => ({
                              ...v,
                              [l.id]: e.target.value,
                            }))
                          }
                        >
                          {state.team?.users
                            .filter((u) => u.active)
                            .map((u) => (
                              <option key={u.id} value={u.id}>
                                {u.name}
                              </option>
                            ))}
                        </select>
                      </td>
                      <td>
                        <Button
                          disabled={
                            busy ||
                            !assignments[l.id] ||
                            Number(assignments[l.id]) ===
                              state.team?.assignments[l.id]
                          }
                          onClick={async () => {
                            if (
                              await act({
                                action: "team_assign",
                                id: l.id,
                                user_id: Number(assignments[l.id]),
                              })
                            )
                              setAssignments((v) => {
                                const n = { ...v };
                                delete n[l.id];
                                return n;
                              });
                          }}
                        >
                          Salvar
                        </Button>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
          {/* Só 200 linhas na tela: cada uma tem um select, e milhares travam o navegador. */}
          {distributionRows.length > 200 && <p>Mostrando 200 de {distributionRows.length}. Refine a busca.</p>}
          <small>Selecione até 500 contatos por lote. Atribuições alteram a carteira de acesso do vendedor.</small>
          {!state.leads.length ? (
            <Empty
              title="Nenhum contato"
              description="Cadastre ou importe os primeiros contatos."
            />
          ) : !distributionRows.length && (
            <Empty title="Nenhum contato encontrado" description="Mude a busca para ver outros contatos." />
          )}
        </section>
      )}
      {tab === "audit" && (
        <section className="card work-pad">
          <h2>Atividades no período selecionado</h2>
          <div className="toolbar work-filter">
            <label>
              De
              <input
                type="date"
                value={start}
                onChange={(e) => setStart(e.target.value)}
              />
            </label>
            <label>
              Até
              <input
                type="date"
                value={end}
                onChange={(e) => setEnd(e.target.value)}
              />
            </label>
            <label>
              Pessoa
              <select value={who} onChange={(e) => setWho(e.target.value)}>
                <option value="">Todas</option>
                {[...new Set(report?.audit.map((a) => a.actor))].map((name) => <option key={name}>{name}</option>)}
              </select>
            </label>
            <Button
              disabled={!report || loading}
              onClick={() =>
                report &&
                csv(
                  "atividades-grupo-franca.csv",
                  ["Data", "Pessoa", "Atividade", "Contato"],
                  auditRows.map((a) => [a.created, a.actor, auditLabels[a.action] || a.action, a.contact || ""]),
                )
              }
            >
              Exportar atividades CSV
            </Button>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Data</th>
                  <th>Pessoa</th>
                  <th>Atividade</th>
                  <th>Contato</th>
                </tr>
              </thead>
              <tbody>
                {auditRows.map((a) => (
                  <tr key={a.id}>
                    <td>{date(a.created)}</td>
                    <td>{a.actor}</td>
                    <td>
                      {auditLabels[a.action] || "Operação interna"}
                      {a.action === "team_move" && (
                        <small className="owner">
                          {stages[JSON.parse(a.detail).from]} →{" "}
                          {stages[JSON.parse(a.detail).to]}
                        </small>
                      )}
                    </td>
                    <td>{a.contact || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <small>Até 500 atividades recentes no período.</small>
        </section>
      )}
      {(adding || editing) && (
        <Modal
          title={editing ? "Acesso e meta" : "Novo funcionário"}
          close={() => {
            setAdding(false);
            setEditing(null);
          }}
          busy={busy}
        >
          <form onSubmit={submitUser}>
            {!editing && (
              <div className="form-grid">
                <label>
                  Nome
                  <input name="name" required maxLength={100} />
                </label>
                <label>
                  Usuário
                  <input
                    name="username"
                    required
                    minLength={3}
                    maxLength={60}
                    autoComplete="off"
                  />
                </label>
                <label className="full">
                  Senha temporária
                  <input
                    name="password"
                    type="password"
                    required
                    minLength={10}
                    maxLength={128}
                    autoComplete="new-password"
                  />
                </label>
                <p className="full">
                  O funcionário definirá uma nova senha no primeiro acesso.
                </p>
              </div>
            )}
            {editing && (
              <div className="form-grid">
                <label>
                  Meta mensal de vendas
                  <input
                    name="target"
                    type="number"
                    min={0}
                    max={100000}
                    defaultValue={editing.target}
                  />
                </label>
                <label className="work-check">
                  <input
                    name="active"
                    type="checkbox"
                    defaultChecked={Boolean(editing.active)}
                  />
                  Acesso ativo
                </label>
                <small>
                  {Object.values(state.team?.assignments || {}).filter((id) => id === editing.id).length} contatos na carteira.
                  Ao desativar, redistribua na aba Distribuição.
                </small>
              </div>
            )}
            <fieldset className="work-permissions">
              <legend>Permissões</legend>
              {/* Cadências ficam só com o gerente (a tela Fluxo de cadência é dele): a opção não faria nada ao vendedor. */}
              {Object.entries(state.team?.permission_labels || {}).filter(([key]) => key !== "cadence").map(
                ([key, label]) => (
                  <label key={key}>
                    <input
                      name="permissions"
                      type="checkbox"
                      value={key}
                      defaultChecked={
                        editing
                          ? editing.permissions.includes(key)
                          : !["import", "cadence"].includes(key)
                      }
                    />
                    {label}
                  </label>
                ),
              )}
            </fieldset>
            <div className="modal-actions">
              <Button
                onClick={() => {
                  setAdding(false);
                  setEditing(null);
                }}
                disabled={busy}
              >
                Cancelar
              </Button>
              <Button type="submit" variant="primary" disabled={busy}>
                Salvar
              </Button>
            </div>
          </form>
        </Modal>
      )}
      {reset && (
        <Modal
          title={"Nova senha · " + reset.name}
          close={() => setReset(null)}
          busy={busy}
        >
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              if (
                await act({
                  action: "team_user_password",
                  user_id: reset.id,
                  password: f.get("password"),
                })
              )
                setReset(null);
            }}
          >
            <label>
              Senha temporária
              <input
                name="password"
                type="password"
                minLength={10}
                maxLength={128}
                required
                autoComplete="new-password"
              />
            </label>
            <p>
              O usuário será desconectado e precisará trocar a senha ao entrar.
            </p>
            <div className="modal-actions">
              <Button type="submit" variant="primary" disabled={busy}>
                Redefinir senha
              </Button>
            </div>
          </form>
          <section>
            <h3>Autenticador perdido</h3>
            <p>
              Sem o celular e sem os códigos de recuperação? Zere o autenticador:
              no próximo acesso a pessoa cadastra um novo. Fica registrado nas atividades.
            </p>
            <Button
              variant="danger-text"
              disabled={busy}
              onClick={async () => {
                if (!(await ask(`Zerar o autenticador de ${reset.name}? No próximo acesso a pessoa precisa cadastrar um novo.`, "Zerar autenticador"))) return;
                if (await act({ action: "team_user_mfa_reset", user_id: reset.id })) setReset(null);
              }}
            >
              Zerar autenticador
            </Button>
          </section>
        </Modal>
      )}
    </>
  );
}
