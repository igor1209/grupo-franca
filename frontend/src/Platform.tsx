import { useEffect, useRef, useState, type FormEvent } from "react";
import {IconArrowUpRight as ArrowUpRight,IconBrain as BrainCircuit,IconCheck as Check,IconDownload as Download,IconFileUpload as FileUp,IconMail as Mail,IconPencil as Pencil,IconRefresh as RefreshCw,IconDeviceFloppy as Save,IconSend as Send,IconTrash as Trash2} from '@tabler/icons-react';
export {VisualAgenda as Agenda} from './VisualAgenda';
import {can,commercialStage,COMMERCIAL_STAGES,FOLLOWUP_FILTERS,matchFollowup,ORIGIN} from "./types";
import type { Action, Lead, State } from "./types";
import {
  Avatar,
  Button,
  Empty,
  Header,
  Modal,
  NewButton,
  SearchBox,
  Temperature,
  useConfirm,
} from "./components";
import { csv, date, json, plural } from "./api";
import "./platform.css";
import {VoiceSelection} from "./Voice";

type Profile = {
  email: string;
  segment: string;
  source: string;
  goal: string;
  timing: string;
  qualified: number;
  outcome: string;
  reason: string;
};
type Letter = {
  id: string;
  lead_id: number;
  direction: string;
  recipient: string;
  subject: string;
  body: string;
  mode: string;
  status: string;
  error: string;
  created: string;
};
type CalendarLink = {
  meeting_id: number;
  status: string;
  operation: string;
  attendee: string;
  error: string;
  link: string;
};
type Extra = {
  profiles: Record<string, Profile>;
  mail: Letter[];
  calendar: CalendarLink[];
  knowledge: { id: number; question: string; answer: string }[];
  examples: { id: number; text: string; label: string }[];
  model: { id: number; created: string; evaluation: string } | null;
  connections: {
    values: Record<string, string>;
    configured: Record<string, boolean>;
    checked: Record<string, string>;
    automation?: {
      enabled: boolean;
      limit: number;
      calendar: boolean;
      last_run: string;
      last_error: string;
    };
  };
};
type Props = {
  state: State;
  act: Action;
  busy: boolean;
  notify?: (text: string, error?: boolean) => void;
};
const blank: Extra = {
  profiles: {},
  mail: [],
  calendar: [],
  knowledge: [],
  examples: [],
  model: null,
  connections: { values: {}, configured: {}, checked: {} },
};
function extra(state: State): Extra {
  return (state as State & { commercial?: Extra }).commercial || blank;
}
function profile(state: State, id: number): Partial<Profile> {
  return extra(state).profiles[id] || {};
}
const outcomes: Record<string, string> = {
  open: "Em aberto",
  won: "Convertido",
  lost: "Perdido",
};
const statuses: Record<string, string> = {
  draft: "Rascunho",
  sending: "Enviando",
  sent: "Aceito pelo SMTP",
  failed: "Falhou",
  unknown: "Envio incerto",
  received: "Recebido",
  cancelled: "Cancelado",
  cancelled_test: "Teste cancelado",
  pending: "Sincronização pendente",
  synced: "Sincronizado",
  error: "Erro na sincronização",
  local_test: "Reserva de teste",
  remote_cancelled: "Cancelado no Google",
};
const labels: Record<string, string> = {
  name: "Nome",
  company: "Empresa",
  contact: "Telefone / contato",
  email: "E-mail",
  segment: "Segmento",
  source: "Fonte",
  origin: "Origem",
  target: "Público",
  owner: "Responsável",
  tags: "Tags",
  notes: "Notas",
};

export function ContactForm({
  state,
  lead,
  act,
  busy,
  close,
  created,
  notify,
}: {
  state: State;
  lead: Lead | null;
  act: Action;
  busy: boolean;
  close: () => void;
  created: (id: number) => void;
  notify?: (text: string, error?: boolean) => void;
}) {
  const info = lead ? profile(state, lead.id) : {};
  const [missing, setMissing] = useState(false);
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(event.currentTarget));
    // Mesma regra do servidor, dita aqui antes de enviar.
    if (!String(values.name ?? "").trim() && !String(values.company ?? "").trim()) {
      setMissing(true);
      (event.currentTarget.elements.namedItem("name") as HTMLInputElement | null)?.focus();
      return;
    }
    setMissing(false);
    const result = await act({ action: "gf_profile", id: lead?.id, ...values });
    if (result) {
      if (lead) close();
      else created(Number(result.id));
      notify?.(lead ? "Contato atualizado." : "Contato criado.");
    }
  }
  return (
    <Modal
      title={lead ? "Editar contato" : "Novo contato"}
      description="Dados de contato, segmentação e origem da oportunidade."
      close={close}
      busy={busy}
    >
      <form onSubmit={save}>
        {missing && <p role="alert" className="gf-error">Informe o nome ou a empresa.</p>}
        <div className="form-grid">
          <label>
            Nome
            <input name="name" maxLength={160} defaultValue={lead?.name} />
          </label>
          <label>
            Empresa
            <input
              name="company"
              maxLength={160}
              defaultValue={lead?.company}
            />
          </label>
          <label>
            Telefone / contato
            <input
              name="contact"
              inputMode="tel"
              autoComplete="tel"
              maxLength={160}
              defaultValue={lead?.contact}
            />
          </label>
          <label>
            E-mail
            <input
              name="email"
              type="email"
              maxLength={160}
              defaultValue={
                info.email || (lead?.contact.includes("@") ? lead.contact : "")
              }
            />
          </label>
          <label>
            Segmento
            <input
              name="segment"
              maxLength={160}
              defaultValue={info.segment}
              placeholder="Ex.: Tecnologia"
            />
          </label>
          <label>
            Fonte
            <input
              name="source"
              maxLength={160}
              defaultValue={info.source}
              placeholder="Ex.: Google Maps / indicação"
            />
          </label>
          <label>
            Origem
            <select name="origin" defaultValue={lead?.origin || "Outbound"}>
              <option value="Outbound">{ORIGIN.Outbound}</option>
              <option value="Inbound">{ORIGIN.Inbound}</option>
            </select>
          </label>
          <label>
            Público
            <select name="target" defaultValue={lead?.target || "Ambos"}>
              <option>Ambos</option>
              <option>B2B</option>
              <option>B2C</option>
            </select>
          </label>
          <label>
            Responsável
            {!lead&&state.user?.role==='manager'?<select name="owner_id" defaultValue={state.user.id}>
              {state.team?.users.filter(u=>u.active).map(u=><option key={u.id} value={u.id}>{u.name}</option>)}
            </select>:<input readOnly value={lead?(state.workspace.meta[lead.id]?.owner||state.user?.name||''):(state.user?.name||'')}/>}
          </label>
          <label>
            Tags (separadas por ;)
            <textarea
              name="tags"
              rows={2}
              maxLength={300}
              defaultValue={lead ? state.workspace.meta[lead.id]?.tags : ""}
            />
          </label>
        </div>
        <div className="modal-actions">
          <Button disabled={busy} onClick={close}>
            Cancelar
          </Button>
          <Button type="submit" variant="primary" disabled={busy}>
            <Save size={15} />
            Salvar contato
          </Button>
        </div>
      </form>
    </Modal>
  );
}

type ImportRow = {
  line: number;
  row: Record<string, string>;
  status: string;
  reason: string;
};
type Preview = {
  batch: string;
  headers: string[];
  mapping: Record<string, string>;
  rows: ImportRow[];
};
function Importer({
  state,
  act,
  busy,
  close,
  notify,
}: Props & { close: () => void }) {
  const [text, setText] = useState(""),
    [preview, setPreview] = useState<Preview | null>(null),
    [mapping, setMapping] = useState<Record<string, string>>({}),
    [error, setError] = useState(""),
    [mappingDirty, setMappingDirty] = useState(false),
    [ownerId,setOwnerId]=useState(String(state.user?.id||''));
  async function analyze(content = text, fields = mapping) {
    const result = await act({
      action: "gf_import_preview",
      csv: content,
      ...(Object.keys(fields).length ? { mapping: fields } : {}),
    });
    if (result) {
      const next = result as unknown as Preview;
      setPreview(next);
      setMapping(next.mapping);
      setMappingDirty(false);
    }
  }
  return (
    <Modal
      title="Importar leads por CSV"
      description="Prévia antes de gravar. Contatos duplicados serão ignorados, preservando os cadastros existentes."
      busy={busy}
      close={close}
    >
      <div className="gf-stack">
        {state.user?.role==='manager'?<label>Responsável pelos novos contatos<select value={ownerId} onChange={e=>setOwnerId(e.target.value)} disabled={busy}>
          {state.team?.users.filter(u=>u.active).map(u=><option key={u.id} value={u.id}>{u.name}</option>)}
        </select></label>:<p>Os novos contatos serão adicionados à sua carteira.</p>}
        <label className="field">
          Arquivo CSV UTF-8 (até 700 KB e 500 linhas)
          <input
            type="file"
            accept=".csv,text/csv"
            disabled={busy}
            onChange={async (event) => {
              const file = event.target.files?.[0];
              if (!file) return;
              setError("");
              setPreview(null);
              if (file.size > 700000) {
                setError("Divida o CSV em arquivos de até 700 KB.");
                return;
              }
              try {
                const value = new TextDecoder("utf-8", { fatal: true }).decode(
                  await file.arrayBuffer(),
                );
                setText(value);
                setMapping({});
                await analyze(value, {});
              } catch {
                setError("Salve o arquivo como CSV UTF-8 antes de importar.");
              }
            }}
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <Button
          onClick={() =>
            csv("modelo-leads-grupo-franca.csv", Object.entries(labels).filter(([key])=>key!=='owner').map(([,value])=>value), [
              [
                "Ana",
                "Empresa Exemplo",
                "81999999999",
                "ana@example.com",
                "Tecnologia",
                "Google Maps",
                "Outbound",
                "B2B",
                "Prioridade",
                "Pesquisa: sem site",
              ],
            ])
          }
        >
          <Download size={14} />
          Baixar modelo CSV
        </Button>
        {preview && (
          <>
            <div className="form-grid">
              {Object.entries(labels).filter(([key])=>key!=='owner').map(([key, label]) => (
                <label key={key}>
                  {label}
                  <select
                    value={mapping[key] || ""}
                    onChange={(event) => {
                      setMapping({ ...mapping, [key]: event.target.value });
                      setMappingDirty(true);
                    }}
                  >
                    <option value="">Não importar este campo</option>
                    {preview.headers.map((header) => (
                      <option key={header}>{header}</option>
                    ))}
                  </select>
                </label>
              ))}
            </div>
            <p>
              {preview.rows.filter((row) => row.status === "ready").length}{" "}
              novos ·{" "}
              {preview.rows.filter((row) => row.status === "duplicate").length}{" "}
              duplicados ·{" "}
              {preview.rows.filter((row) => row.status === "invalid").length}{" "}
              inválidos
            </p>
            <div className="gf-preview table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Linha</th>
                    <th>Contato</th>
                    <th>Resultado</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.rows.map((row) => (
                    <tr key={row.line}>
                      <td>{row.line}</td>
                      <td>{row.row.company || row.row.name}</td>
                      <td>
                        {row.status === "ready"
                          ? "Pronto para importar"
                          : row.reason}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Button
              variant="primary"
              disabled={
                busy ||
                mappingDirty ||
                !preview.rows.some((row) => row.status === "ready")
              }
              onClick={async () => {
                const result = await act({
                  action: "gf_import_commit",
                  batch: preview.batch,
                  ...(ownerId?{owner_id:Number(ownerId)}:{}),
                });
                if (result) {
                  notify?.(
                    `${plural(Number(result.created), "contato importado", "contatos importados")}; ${plural(Number(result.skipped), "ignorado", "ignorados")}.`,
                  );
                  close();
                }
              }}
            >
              <FileUp size={16} />
              Confirmar importação
            </Button>
          </>
        )}
        {text && (!preview || mappingDirty) && (
          <Button disabled={busy} onClick={() => analyze()}>
            Reanalisar com o mapeamento escolhido
          </Button>
        )}
      </div>
    </Modal>
  );
}

export function Contacts({
  state,
  act,
  busy,
  notify,
  open,
  edit,
  newContact,
  blocked = false,
}: Props & {
  open: (id: number) => void;
  edit: (lead: Lead) => void;
  newContact: () => void;
  blocked?: boolean;
}) {
  const [query, setQuery] = useState(""),
    [segment, setSegment] = useState(""),
    [source, setSource] = useState(""),
    [owner, setOwner] = useState(""),
    [origin, setOrigin] = useState(""),
    [stage, setStage] = useState(""),
    [followup, setFollowup] = useState(""),
    [page, setPage] = useState(0),
    [importing, setImporting] = useState(false),
    [outcomeLead, setOutcomeLead] = useState<Lead | null>(null),
    [outcomeValue, setOutcomeValue] = useState("open");
  const [voiceIds,setVoiceIds]=useState<number[]>([]),[voiceReview,setVoiceReview]=useState(false);
  const rows = state.leads.filter((lead) => {
    const p = profile(state, lead.id),
      meta = state.workspace.meta[lead.id];
    return (
      (!blocked || lead.blocked) &&
      (!segment || p.segment === segment) &&
      (!source || p.source === source) &&
      (!owner || (meta?.owner || "Sem responsável") === owner) &&
      (!origin || lead.origin === origin) &&
      (!stage || commercialStage(state,lead) === stage) &&
      matchFollowup(lead, state.now, followup) &&
      `${lead.name} ${lead.company} ${lead.contact} ${p.email || ""} ${meta?.tags || ""} ${lead.notes}`
        .toLowerCase()
        .includes(query.toLowerCase())
    );
  });
  const values = (key: "segment" | "source" | "owner") =>
    Array.from(
      new Set(
        state.leads
          .map((lead) =>
            key === "owner"
              ? state.workspace.meta[lead.id]?.owner || "Sem responsável"
              : profile(state, lead.id)[key] || "",
          )
          .filter(Boolean),
      ),
    ).sort();
  const safePage=Math.min(page,Math.max(0,Math.ceil(rows.length/15)-1));
  function choose(setter: (value: string) => void, value: string) {
    setter(value);
    setPage(0);
  }
  return (
    <>
      <Header
        title={blocked ? "Não contatar" : "Contatos"}
        description="Base segmentada, histórico preservado e duplicados sob controle."
      >
        {!blocked&&!state.telephony_hold&&can(state,'voice')&&<Button disabled={busy||!voiceIds.length} onClick={()=>setVoiceReview(true)}>Adicionar à discagem ({voiceIds.length})</Button>}
        <Button
          onClick={() =>
            csv(
              "grupo-franca-leads.csv",
              [
                ...Object.values(labels),
                "Etapa",
                "Objetivo",
                "Prazo",
                "Resultado",
                "Motivo",
                "Retorno",
              ],
              rows.map((lead) => {
                const p = profile(state, lead.id),
                  m = state.workspace.meta[lead.id];
                return [
                  lead.name,
                  lead.company,
                  lead.contact,
                  p.email,
                  p.segment,
                  p.source,
                  lead.origin,
                  lead.target,
                  m?.owner,
                  m?.tags,
                  lead.notes,
                  (state.team?.stage_labels||COMMERCIAL_STAGES)[commercialStage(state,lead)],
                  p.goal,
                  p.timing,
                  outcomes[p.outcome || "open"],
                  p.reason,
                  lead.followup,
                ];
              }),
            )
          }
        >
          <Download size={15} />
          Exportar CSV
        </Button>
        {!blocked && (
          <>
            <Button disabled={!can(state,"import")} onClick={() => setImporting(true)}>
              <FileUp size={15} />
              Importar CSV
            </Button>
            {can(state,"create")&&<NewButton onClick={newContact} />}
          </>
        )}
      </Header>
      <section className="card">
        <SearchBox
          value={query}
          onChange={(value) => choose(setQuery, value)}
        />
        <details className="contact-filters"><summary>Filtros{[segment,source,owner,origin,stage,followup].filter(Boolean).length?` (${[segment,source,owner,origin,stage,followup].filter(Boolean).length} ativos)`:''}</summary><div className="gf-filters">
          {(
            [
              ["Segmento", segment, setSegment, "segment"],
              ["Fonte", source, setSource, "source"],
              ["Responsável", owner, setOwner, "owner"],
            ] as const
          ).map(([label, value, setter, key]) => (
            <select
              key={key}
              aria-label={label}
              value={value}
              onChange={(event) => choose(setter, event.target.value)}
            >
              <option value="">{label}: todos</option>
              {values(key).map((option) => (
                <option key={option}>{option}</option>
              ))}
            </select>
          ))}
          <select
            aria-label="Origem"
            value={origin}
            onChange={(event) => choose(setOrigin, event.target.value)}
          >
            <option value="">Todas as origens</option>
            <option value="Inbound">{ORIGIN.Inbound}</option>
            <option value="Outbound">{ORIGIN.Outbound}</option>
          </select>
          <select
            aria-label="Etapa"
            value={stage}
            onChange={(event) => choose(setStage, event.target.value)}
          >
            <option value="">Todas as etapas</option>
            {Object.entries(state.team?.stage_labels||COMMERCIAL_STAGES).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
          <select aria-label="Retorno" value={followup} onChange={(event) => choose(setFollowup, event.target.value)}>
            <option value="">Retorno: todos</option>
            {Object.entries(FOLLOWUP_FILTERS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </div></details>
        {rows.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  {!blocked&&can(state,'voice')&&<th className="select-col"><span className="sr-only">Selecionar</span></th>}
                  <th>Contato</th>
                  <th>Segmento / fonte</th>
                  <th>Responsável</th>
                  <th>Etapa</th>
                  <th>Resultado</th>
                  <th>Ações</th>
                </tr>
              </thead>
              <tbody>
                {rows.slice(safePage * 15, safePage * 15 + 15).map((lead) => {
                  const p = profile(state, lead.id);
                  return (
                    <tr key={lead.id}>
                      {!blocked&&can(state,'voice')&&<td className="select-col"><input type="checkbox" aria-label={'Selecionar para discagem '+(lead.name||lead.company)} disabled={Boolean(lead.blocked)} checked={voiceIds.includes(lead.id)} onChange={e=>setVoiceIds(ids=>e.target.checked?[...ids,lead.id]:ids.filter(id=>id!==lead.id))}/></td>}
                      <td>
                        <button
                          className="person person-button"
                          onClick={() => open(lead.id)}
                        >
                          <Avatar name={lead.company || lead.name} />
                          <span>
                            <b>{lead.company || lead.name}</b>
                            <small>
                              {lead.contact || p.email || "Sem contato"}
                            </small>
                          </span>
                        </button>
                      </td>
                      <td>
                        {p.segment || "Não informado"}
                        <small className="owner">
                          {p.source || ORIGIN[lead.origin] || lead.origin}
                        </small>
                      </td>
                      <td>
                        {state.workspace.meta[lead.id]?.owner || "Sem responsável"}
                      </td>
                      <td>
                        <span className="status neutral" data-tone={lead.blocked?'lost':state.team?.stages[lead.id]}>{lead.blocked?'Não contatar':state.team?.stage_labels[state.team.stages[lead.id]]||state.phases[lead.phase]}</span>
                        <Temperature value={state.lead_temperature?.[lead.id] ?? ""} />
                      </td>
                      <td><span className="status neutral" data-tone={p.outcome === "won" ? "won" : p.outcome === "lost" ? "lost" : "new"}>{outcomes[p.outcome || "open"]}</span></td>
                      <td>
                        <div className="row-actions">
                          <Button
                            title="Editar contato"
                            aria-label={"Editar contato " + (lead.company || lead.name)}
                            variant="icon"
                            disabled={busy||!can(state,"edit")}
                            onClick={() => edit(lead)}
                          >
                            <Pencil size={15} />
                          </Button>
                          <Button aria-label={"Registrar resultado de " + (lead.company || lead.name)} disabled={!can(state,"move")} onClick={() => { setOutcomeLead(lead); setOutcomeValue(profile(state, lead.id).outcome || "open"); }}>
                            Resultado
                          </Button>
                          <Button
                            title="Abrir ficha"
                            aria-label={"Abrir ficha de " + (lead.company || lead.name)}
                            variant="icon"
                            onClick={() => open(lead.id)}
                          >
                            <ArrowUpRight size={16} />
                          </Button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty
            title="Nenhum contato neste filtro"
            description={blocked ? "Nenhum contato pediu para não ser contatado neste filtro." : "Cadastre um contato, importe uma lista ou ajuste os filtros."}
          >
            {[query,segment,source,owner,origin,stage,followup].some(Boolean) && (
              <Button onClick={() => { for (const set of [setQuery,setSegment,setSource,setOwner,setOrigin,setStage,setFollowup]) set(""); setPage(0); }}>
                Limpar filtros
              </Button>
            )}
          </Empty>
        )}
        <div className="pagination">
          <small>{plural(rows.length, "contato", "contatos")}</small>
          <div>
            <Button disabled={!safePage} onClick={() => setPage(safePage - 1)}>
              Anterior
            </Button>
            <span>Página {safePage + 1}</span>
            <Button
              disabled={(safePage + 1) * 15 >= rows.length}
              onClick={() => setPage(safePage + 1)}
            >
              Próxima
            </Button>
          </div>
        </div>
      </section>
      {voiceReview&&<VoiceSelection ids={voiceIds} close={()=>setVoiceReview(false)} done={()=>{setVoiceIds([]);notify?.('Contatos incluídos. Acompanhe em Histórico → Ligações individuais.');}}/>}
      {importing && (
        <Importer
          state={state}
          act={act}
          busy={busy}
          close={() => setImporting(false)}
          notify={notify}
        />
      )}
      {outcomeLead && (
        <Modal
          title="Resultado comercial"
          description={outcomeLead.company || outcomeLead.name}
          close={() => setOutcomeLead(null)}
          busy={busy}
        >
          <form
            onSubmit={async (event) => {
              event.preventDefault();
              if (
                await act({
                  action: "gf_outcome",
                  id: outcomeLead.id,
                  ...Object.fromEntries(new FormData(event.currentTarget)),
                })
              )
                setOutcomeLead(null);
            }}
          >
            <label className="field">
              Resultado
              <select
                name="outcome"
                value={outcomeValue}
                onChange={(e) => setOutcomeValue(e.target.value)}
              >
                {Object.entries(outcomes).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              {outcomeValue === "lost" ? "Motivo da perda" : "Motivo / contexto"}
              <textarea
                name="reason"
                required={outcomeValue === "lost"}
                minLength={outcomeValue === "lost" ? 3 : undefined}
                maxLength={1000}
                defaultValue={profile(state, outcomeLead.id).reason}
              />
            </label>
            <div className="modal-actions">
              <Button type="submit" variant="primary" disabled={busy}>
                Salvar resultado
              </Button>
            </div>
          </form>
        </Modal>
      )}
    </>
  );
}

type Metrics = {
  counts: Record<string, number>;
  cohort: Record<string, number>;
  approached: number;
  daily: Record<string, { sent: number; received: number }>;
  sources: string[];
  failures: number;
};
export function Growth({ state, act, busy }: Props) {
  const [start, setStart] = useState(() => {
      const d = new Date(state.now);
      d.setDate(d.getDate() - 29);
      return d.toISOString().slice(0, 10);
    }),
    [end, setEnd] = useState(state.now.slice(0, 10)),
    [source, setSource] = useState(""),
    [report, setReport] = useState<Metrics | null>(null),
    [failed, setFailed] = useState(false);
  const actRef = useRef(act);
  actRef.current = act;
  async function load() {
    setFailed(false);
    const result = await actRef.current({
      action: "gf_metrics",
      start,
      end,
      source,
    });
    if (result) setReport(result as unknown as Metrics);
    else setFailed(true);
  }
  useEffect(() => {
    let current = true;
    setReport(null);
    setFailed(false);
    void actRef
      .current({ action: "gf_metrics", start, end, source })
      .then((result) => {
        if (!current) return;
        if (result) setReport(result as unknown as Metrics);
        else setFailed(true);
      });
    return () => {
      current = false;
    };
  }, [start, end, source]);
  return (
    <>
      <Header
        title="Análise comercial"
        description="Atividade real por período e fonte. Simulações ficam fora destes números."
      >
        <Button disabled={busy} onClick={load}>
          <RefreshCw size={15} />
          Atualizar
        </Button>
      </Header>
      <section className="card gf-filters">
        <label>
          De
          <input
            type="date"
            value={start}
            onChange={(event) => setStart(event.target.value)}
          />
        </label>
        <label>
          Até
          <input
            type="date"
            value={end}
            onChange={(event) => setEnd(event.target.value)}
          />
        </label>
        <label>
          Fonte
          <select
            value={source}
            onChange={(event) => setSource(event.target.value)}
          >
            <option value="">Todas as fontes</option>
            {Array.from(
              new Set(
                [
                  ...(report?.sources || []),
                  ...Object.values(extra(state).profiles).map((p) => p.source),
                  source,
                ].filter(Boolean),
              ),
            ).map((value) => (
              <option key={value}>{value}</option>
            ))}
          </select>
        </label>
      </section>
      {!report && !failed && <p role="status">Carregando análise…</p>}
      {failed && (
        <div role="alert" className="card work-pad">
          <p>Não foi possível carregar a análise deste período.</p>
          <Button disabled={busy} onClick={load}>Tentar de novo</Button>
        </div>
      )}
      {report && (
        <>
          <div className="metrics-grid gf-metrics">
            {(
              [
                ["sent", "Contatos com envio real"],
                ["received", "Contatos que responderam"],
                ["qualified", "Interesse qualificado"],
                ["meeting_booked", "Reuniões reservadas"],
                ["won", "Oportunidades convertidas"],
              ] as const
            ).map(([key, label]) => (
              <article className="metric blue" key={key}>
                <span>{label}</span>
                <strong>{report.counts[key] || 0}</strong>
                <small>Contatos únicos com atividade no período</small>
              </article>
            ))}
          </div>
          <div className="two-col">
            <section className="card gf-pad">
              <h2>Conversão entre contatos abordados</h2>
              <p>
                {report.approached === 1 ? "1 contato teve" : `${report.approached} contatos tiveram`} envio aceito no período.
              </p>
              {(
                [
                  ["received", "Responderam depois do envio"],
                  ["qualified", "Qualificados depois do envio"],
                  ["meeting_booked", "Reservaram reunião"],
                  ["won", "Convertidos"],
                ] as const
              ).map(([key, label]) => (
                <div className="gf-stat" key={key}>
                  <span>{label}</span>
                  <b>
                    {report.cohort[key]} ·{" "}
                    {report.approached
                      ? (
                          (report.cohort[key] / report.approached) *
                          100
                        ).toFixed(1).replace(".", ",")
                      : "0"}
                    %
                  </b>
                </div>
              ))}
              <small>
                Considera eventos registrados depois do primeiro envio desse
                contato no período, até a data final.
              </small>
            </section>
            <section className="card gf-pad">
              <h2>Envios e recebimentos por dia</h2>
              {Object.entries(report.daily)
                .sort()
                .map(([day, counts]) => (
                  <div className="gf-stat" key={day}>
                    <span>{day.split("-").reverse().join("/")}</span>
                    <b>
                      {counts.sent} enviados · {counts.received} recebidos
                    </b>
                  </div>
                ))}
              {!Object.keys(report.daily).length && (
                <p>Sem atividade real no período.</p>
              )}
              <p>{plural(report.failures, "envio", "envios")} com falha ou resultado incerto.</p>
            </section>
          </div>
          <p className="data-note">
            Envios registrados não comprovam entrega nem leitura. Qualificações e
            vendas incluem os registros manuais do funil. Reuniões reservadas não
            significam reuniões realizadas. Testes de envio ficam fora das abordagens.
          </p>
        </>
      )}
    </>
  );
}

const connectionFields: Record<string, string> = {
  GF_SMTP_HOST: "Servidor SMTP",
  GF_SMTP_PORT: "Porta SMTP (465 ou 587)",
  GF_MAIL_USER: "Usuário do e-mail",
  GF_MAIL_FROM: "E-mail remetente",
  GF_MAIL_PASSWORD: "Senha de aplicativo do e-mail",
  GF_IMAP_HOST: "Servidor IMAP",
  GF_IMAP_PORT: "Porta IMAP (993)",
  GF_IMAP_FOLDER: "Pasta IMAP (INBOX)",
  GF_GOOGLE_CALENDAR_ID: "Google · ID da agenda (primary)",
};
export function Integrations({ state, act, busy, notify }: Props) {
  const data = extra(state),
    [tab, setTab] = useState<"mail" | "connections">("mail"),
    [fields, setFields] = useState<Record<string, string>>({
      ...data.connections.values,
    }),
    [selected, setSelected] = useState(""),
    [subject, setSubject] = useState(""),
    [body, setBody] = useState(""),
    [review, setReview] = useState<Letter | null>(null),
    [auto, setAuto] = useState(false),
    [startReal, setStartReal] = useState(false),
    [automationReview, setAutomationReview] = useState(false),
    [autoLimit, setAutoLimit] = useState(
      data.connections.automation?.limit || 40,
    ),
    [autoCalendar, setAutoCalendar] = useState(
      data.connections.automation?.calendar || false,
    );
  const automation = data.connections.automation;
  const actRef = useRef(act),
    busyRef = useRef(busy);
  actRef.current = act;
  busyRef.current = busy;
  useEffect(() => {
    if (!auto || automation?.enabled) return;
    const timer = setInterval(() => {
      if (!busyRef.current) void actRef.current({ action: "gf_mail_poll" });
    }, 60000);
    return () => clearInterval(timer);
  }, [auto, automation?.enabled]);
  async function poll() {
    const result = await act({ action: "gf_mail_poll" });
    if (result)
      notify?.(
        result.initialized
          ? result.reset
            ? "O identificador da caixa mudou. Recepção reiniciada a partir das próximas mensagens."
            : "Recepção iniciada. A próxima atualização buscará apenas mensagens novas."
          : `${plural(Number(result.added), "mensagem recebida", "mensagens recebidas")}; ${plural(Number(result.ignored), "ignorada", "ignoradas")}.`,
      );
  }
  const [ask, confirmDialog] = useConfirm();
  return (
    <>
      {confirmDialog}
      <Header
        title="Integrações"
        description="E-mail real, atendimento assistido ou automático e agenda com autorização própria."
      />
      <div className="gf-tabs">
        <Button
          variant={tab === "mail" ? "primary" : ""}
          onClick={() => setTab("mail")}
        >
          <Mail size={16} />
          E-mail
        </Button>
        <Button
          variant={tab === "connections" ? "primary" : ""}
          onClick={() => setTab("connections")}
        >
          Configurar conexões
        </Button>
      </div>
      {tab === "connections" ? (
        <form
          className="card gf-pad"
          onSubmit={async (event) => {
            event.preventDefault();
            if (await act({ action: "gf_credentials", ...fields })) {
              setFields((previous) =>
                Object.fromEntries(
                  Object.entries(previous).filter(
                    ([key]) =>
                      !key.includes("PASSWORD") &&
                      !key.includes("SECRET") &&
                      !key.includes("TOKEN"),
                  ),
                ),
              );
              notify?.(
                "Credenciais disponíveis nesta sessão. Teste as conexões.",
              );
            }
          }}
        >
          <h2>Credenciais da operação</h2>
          <p>
            Os segredos ficam na memória do servidor e precisam ser informados
            novamente após reiniciar. Também é possível usar variáveis de
            ambiente GF_.
          </p>
          <div className="form-grid">
            {Object.entries(connectionFields).map(([key, label]) => (
              <label key={key}>
                {label}
                <input
                  type={/PASSWORD|SECRET|TOKEN/.test(key) ? "password" : "text"}
                  autoComplete="off"
                  maxLength={4000}
                  value={fields[key] || ""}
                  onChange={(event) =>
                    setFields({ ...fields, [key]: event.target.value })
                  }
                  placeholder={
                    /PASSWORD|SECRET|TOKEN/.test(key)
                      ? "Vazio mantém o valor atual"
                      : ""
                  }
                />
              </label>
            ))}
          </div>
          <label className="gf-check">
            <input
              type="checkbox"
              checked={fields.GF_MAIL_NEW_SENDERS === "1"}
              onChange={(event) =>
                setFields({
                  ...fields,
                  GF_MAIL_NEW_SENDERS: event.target.checked ? "1" : "0",
                })
              }
            />
            Cadastrar remetentes novos como leads inbound
          </label>
          <div className="gf-actions">
            <Button type="submit" variant="primary" disabled={busy}>
              <Save size={15} />
              Aplicar nesta sessão
            </Button>
            <Button
              disabled={busy}
              onClick={async () => {
                if (await act({ action: "gf_forget" })) {
                  setFields({});
                  setAuto(false);
                }
              }}
            >
              Limpar credenciais da sessão
            </Button>
          </div>
          <p>Google Agenda: cada pessoa conecta a própria agenda em Agenda → Configurações.</p>
          <div className="gf-status-grid">
            {(["smtp", "imap", "google"] as const).map((kind) => (
              <article className="gf-connection" key={kind}>
                <b>{kind.toUpperCase()}</b>
                <p>
                  {data.connections.checked[kind]
                    ? "Autenticação testada em " +
                      date(data.connections.checked[kind])
                    : data.connections.configured[kind]
                      ? "Configurado · teste pendente"
                      : "Não configurado"}
                </p>
                <Button
                  disabled={busy || !data.connections.configured[kind]}
                  onClick={async () => {
                    if (await act({ action: "gf_connection_test", kind }))
                      notify?.("Conexão autenticada com sucesso.");
                  }}
                >
                  Testar conexão
                </Button>
              </article>
            ))}
          </div>
          <p>
            O Google Calendar requer Calendar API habilitada, autorização OAuth
            para a agenda e um refresh token com acesso a eventos. Nenhuma conta
            é conectada só por preencher o nome.
          </p>
        </form>
      ) : (
        <>
          <div className="info-banner">
            <Mail size={18} />
            <span>
              A primeira leitura marca o ponto de início da caixa. Depois,
              buscamos até 50 mensagens novas por atualização. E-mails
              automáticos, anexos e mensagens maiores que 2 MB não são
              importados. Respostas automáticas dependem da ativação explícita
              do modo abaixo.
            </span>
          </div>
          <div className="gf-actions">
            <Button
              disabled={busy || !data.connections.configured.imap}
              onClick={poll}
            >
              <RefreshCw size={15} />
              Atualizar recebimentos
            </Button>
            <label className="gf-check">
              <input
                type="checkbox"
                checked={auto}
                disabled={
                  !data.connections.configured.imap || automation?.enabled
                }
                onChange={(event) => setAuto(event.target.checked)}
              />
              Receber a cada minuto enquanto esta tela estiver aberta
            </label>
          </div>
          <section className="card gf-pad">
            <h2>Atendimento automático da França IA</h2>
            <p>
              {automation?.enabled
                ? "Ativo no servidor, inclusive com esta tela fechada. Pause para interromper novas respostas."
                : "Desativado. O modo assistido mantém a revisão individual de cada rascunho."}
            </p>
            <div className="form-grid">
              <label>
                Limite diário de tentativas de envio
                <input
                  type="number"
                  min={1}
                  max={500}
                  value={autoLimit}
                  disabled={automation?.enabled}
                  onChange={(event) => setAutoLimit(Number(event.target.value))}
                />
              </label>
              <label className="gf-check">
                <input
                  type="checkbox"
                  checked={autoCalendar}
                  disabled={automation?.enabled}
                  onChange={(event) => setAutoCalendar(event.target.checked)}
                />
                Sincronizar reservas e enviar convites pelo Google
                automaticamente
              </label>
            </div>
            <p>
              Responde somente mensagens recebidas; não dispara sua lista de
              leads. Pedidos de humano pausam o contato. Pedidos de não contato
              bloqueiam os envios. O limite considera também tentativas manuais
              no mesmo dia.
            </p>
            <Button
              variant="primary"
              disabled={busy}
              onClick={async () => {
                if (automation?.enabled) {
                  await act({
                    action: "gf_automation",
                    enabled: false,
                    limit: autoLimit,
                    calendar: autoCalendar,
                  });
                } else setAutomationReview(true);
              }}
            >
              {automation?.enabled
                ? "Pausar atendimento automático"
                : "Ativar atendimento automático"}
            </Button>
            {!data.connections.checked.smtp ||
            !data.connections.checked.imap ? (
              <p>Teste SMTP e IMAP em Configurar conexões antes de ativar.</p>
            ) : null}
            {automation?.last_run && (
              <p>Última atualização: {date(automation.last_run)}</p>
            )}
            {automation?.last_error && (
              <p className="gf-error">{automation.last_error}</p>
            )}
          </section>
          <section className="card gf-pad">
            <h2>Preparar mensagem</h2>
            <div className="form-grid">
              <label>
                Contato
                <select
                  value={selected}
                  onChange={(event) => setSelected(event.target.value)}
                >
                  <option value="">Selecione um contato</option>
                  {state.leads
                    .filter((lead) => !lead.blocked)
                    .map((lead) => (
                      <option key={lead.id} value={lead.id}>
                        {lead.company || lead.name} ·{" "}
                        {profile(state, lead.id).email || lead.contact}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                Assunto
                <input
                  maxLength={200}
                  value={subject}
                  onChange={(event) => setSubject(event.target.value)}
                  placeholder="Vazio usa o assunto da conversa"
                />
              </label>
              <label className="full">
                Mensagem manual
                <textarea
                  rows={4}
                  maxLength={16000}
                  value={body}
                  onChange={(event) => setBody(event.target.value)}
                  placeholder="Escreva para assumir o atendimento. O envio manual pausa a SDR."
                />
              </label>
            </div>
            <div className="gf-actions">
              <Button
                disabled={busy || !selected}
                onClick={() => setStartReal(true)}
              >
                Usar contato na operação real
              </Button>
              <Button
                disabled={busy || !selected || !body.trim()}
                onClick={async () => {
                  if (
                    await act({
                      action: "gf_mail_draft",
                      id: Number(selected),
                      mode: "manual",
                      subject,
                      body,
                    })
                  ) {
                    setBody("");
                    notify?.(
                      "Rascunho criado. Revise na lista antes de enviar.",
                    );
                  }
                }}
              >
                Criar rascunho manual
              </Button>
              <Button
                variant="primary"
                disabled={busy || !selected}
                onClick={async () => {
                  if (
                    await act({
                      action: "gf_mail_draft",
                      id: Number(selected),
                      mode: "ai",
                      subject,
                    })
                  )
                    notify?.("Resposta da França IA preparada para revisão.");
                }}
              >
                <BrainCircuit size={16} />
                Preparar com França IA
              </Button>
            </div>
          </section>
          <section className="card gf-pad">
            <h2>Mensagens e envios recentes</h2>
            {data.mail.map((letter) => (
              <article className="gf-letter" key={letter.id}>
                <div className="gf-letter-heading">
                  <b>
                    {letter.direction === "in" ? "Recebido de" : "Para"}{" "}
                    {letter.recipient}
                  </b>
                  <span
                    className={
                      "status " +
                      (["failed", "unknown"].includes(letter.status)
                        ? "red"
                        : letter.status === "sent"
                          ? "green"
                          : "blue")
                    }
                  >
                    {statuses[letter.status] || letter.status}
                  </span>
                </div>
                <strong>{letter.subject}</strong>
                <small>
                  {date(letter.created)} ·{" "}
                  {letter.mode === "ai"
                    ? "França IA"
                    : letter.mode === "manual"
                      ? "Manual"
                      : "IMAP"}
                </small>
                <details open={letter.status === "draft"}>
                  <summary>Conteúdo da mensagem</summary>
                  <p className="gf-mail-body">{letter.body}</p>
                </details>
                {letter.error && <p className="gf-error">{letter.error}</p>}
                <div className="gf-actions">
                  {["draft", "failed"].includes(letter.status) && (
                    <>
                      <Button
                        variant="primary"
                        disabled={busy || !data.connections.configured.smtp}
                        onClick={() => setReview(letter)}
                      >
                        <Send size={14} />
                        Revisar e enviar
                      </Button>
                      <Button
                        disabled={busy}
                        onClick={() => {
                          void ask("Cancelar este rascunho de e-mail? Ele não será enviado.", "Cancelar rascunho")
                            .then((ok) => { if (ok) void act({ action: "gf_mail_cancel", mail: letter.id }); });
                        }}
                      >
                        Cancelar rascunho
                      </Button>
                    </>
                  )}
                  {letter.status === "unknown" && (
                    <>
                      <small>
                        Confira esta mensagem na caixa do remetente antes de
                        decidir:
                      </small>
                      <Button
                        disabled={busy}
                        onClick={() =>
                          act({
                            action: "gf_mail_reconcile",
                            mail: letter.id,
                            resolution: "sent",
                          })
                        }
                      >
                        Conferi: foi enviado
                      </Button>
                      <Button
                        disabled={busy}
                        onClick={() =>
                          act({
                            action: "gf_mail_reconcile",
                            mail: letter.id,
                            resolution: "failed",
                          })
                        }
                      >
                        Conferi: não foi enviado
                      </Button>
                    </>
                  )}
                </div>
              </article>
            ))}
            {!data.mail.length && (
              <Empty
                title="Nenhum e-mail registrado"
                description="Configure a conta e inicie os recebimentos ou prepare uma abordagem."
              />
            )}
          </section>
        </>
      )}
      {automationReview && (
        <Modal
          title="Ativar respostas automáticas reais"
          description="A França IA responderá novos e-mails sem revisão individual, dentro do limite escolhido. A lista importada não será disparada automaticamente."
          close={() => setAutomationReview(false)}
          busy={busy}
        >
          <p>
            {autoCalendar
              ? "Reservas também serão sincronizadas e os convites enviados pelo Google Calendar autorizado."
              : "Reservas ficam locais até você sincronizar a agenda."}
          </p>
          <p>
            O servidor precisa continuar aberto. Você poderá pausar o modo a
            qualquer momento; um envio já em andamento pode terminar.
          </p>
          <div className="modal-actions">
            <Button disabled={busy} onClick={() => setAutomationReview(false)}>
              Voltar
            </Button>
            <Button
              variant="primary"
              disabled={busy}
              onClick={async () => {
                if (
                  await act({
                    action: "gf_automation",
                    enabled: true,
                    limit: autoLimit,
                    calendar: autoCalendar,
                  })
                ) {
                  setAutomationReview(false);
                  setAuto(false);
                  notify?.("Atendimento automático ativado no servidor.");
                }
              }}
            >
              Confirmar ativação automática
            </Button>
          </div>
        </Modal>
      )}
      {startReal && (
        <Modal
          title="Iniciar operação real"
          description="O histórico será preservado. Relato, objetivo, prazo e reservas de teste serão reiniciados; o modo de teste será encerrado para este contato."
          close={() => setStartReal(false)}
          busy={busy}
        >
          <div className="modal-actions">
            <Button onClick={() => setStartReal(false)} disabled={busy}>
              Voltar
            </Button>
            <Button
              variant="primary"
              disabled={busy}
              onClick={async () => {
                if (
                  await act({ action: "gf_start_real", id: Number(selected) })
                ) {
                  setStartReal(false);
                  notify?.("Contato preparado para atendimento real.");
                }
              }}
            >
              Confirmar início da operação real
            </Button>
          </div>
        </Modal>
      )}
      {review && (
        <Modal
          title="Confirmar envio real"
          description={"Destinatário: " + review.recipient}
          close={() => setReview(null)}
          busy={busy}
        >
          <h3>{review.subject}</h3>
          <p className="gf-mail-body">{review.body}</p>
          <div className="modal-actions">
            <Button disabled={busy} onClick={() => setReview(null)}>
              Voltar
            </Button>
            <Button
              variant="primary"
              disabled={busy}
              onClick={async () => {
                const result = await act({
                  action: "gf_mail_send",
                  mail: review.id,
                  confirmed: true,
                });
                if (result) {
                  setReview(null);
                  notify?.(
                    result.status === "sent"
                      ? "Mensagem aceita pelo servidor SMTP."
                      : String(result.error || "Confira o resultado do envio."),
                    result.status !== "sent",
                  );
                }
              }}
            >
              <Send size={15} />
              Enviar para este contato
            </Button>
          </div>
        </Modal>
      )}
    </>
  );
}

const intentions: Record<string, string> = {
  yes: "Aceitação",
  no: "Recusa pontual",
  stop: "Não contatar",
  human: "Atendimento humano",
  question: "Pergunta",
  statement: "Relato",
  unclear: "Indefinido",
};
export function FrancaAI({ state, act, busy, notify }: Props) {
  const data = extra(state),
    [text, setText] = useState(""),
    [label, setLabel] = useState("statement"),
    [test, setTest] = useState<Record<string, unknown> | null>(null),
    [question, setQuestion] = useState(""),
    [answer, setAnswer] = useState("");
  const [ask, confirmDialog] = useConfirm();
  return (
    <>
      {confirmDialog}
      <Header
        level={2}
        title="França IA"
        description="Inteligência comercial local, treinada com exemplos aprovados e respostas controladas pelo Grupo França."
      >
        <Button
          variant="primary"
          disabled={busy || state.config.provider === "França IA"}
          onClick={async () => {
            if (await act({ action: "config", provider: "França IA" }))
              notify?.(
                "França IA ativada. O e-mail usa este motor ao preparar respostas.",
              );
          }}
        >
          <BrainCircuit size={16} />
          {state.config.provider === "França IA"
            ? "França IA ativa"
            : "Ativar França IA"}
        </Button>
      </Header>
      <div className="info-banner">
        <BrainCircuit size={21} />
        <span>
          Este motor combina um classificador treinável, regras comerciais e
          busca nas respostas aprovadas. Funciona sem API
          paga. Não é um modelo de linguagem treinado do zero e não aprende
          sozinho com mensagens de clientes.
        </span>
      </div>
      <div className="two-col">
        <section className="card gf-pad">
          <h2>Testar e ensinar intenções</h2>
          <label className="field">
            Mensagem de exemplo
            <textarea
              maxLength={4000}
              rows={4}
              value={text}
              onChange={(event) => setText(event.target.value)}
            />
          </label>
          <div className="gf-actions">
            <Button
              disabled={busy || !text.trim()}
              onClick={async () => {
                const result = await act({ action: "gf_ai_test", text });
                if (result) setTest(result);
              }}
            >
              Testar interpretação
            </Button>
          </div>
          {test && (
            <div className="gf-result">
              <b>{intentions[String(test.intent)] || String(test.intent)}</b>
              <p>
                Método: {String(test.method)} · pontuação relativa:{" "}
                {String(test.score)}
              </p>
              <small>
                A pontuação não representa uma probabilidade calibrada de
                acerto.
              </small>
              <p>{String(test.answer)}</p>
            </div>
          )}
          <label className="field">
            Intenção correta
            <select
              value={label}
              onChange={(event) => setLabel(event.target.value)}
            >
              {Object.entries(intentions).map(([value, title]) => (
                <option key={value} value={value}>
                  {title}
                </option>
              ))}
            </select>
          </label>
          <Button
            disabled={busy || text.trim().length < 2}
            onClick={async () => {
              if (await act({ action: "gf_example", text, label })) {
                setText("");
                setTest(null);
                notify?.(
                  "Exemplo aprovado. Clique em Treinar para publicar uma nova versão.",
                );
              }
            }}
          >
            <Check size={15} />
            Aprovar exemplo
          </Button>
          <div className="gf-actions">
            <Button
              disabled={busy}
              onClick={async () => {
                const result = await act({ action: "gf_ai_export" });
                if (result) json("franca-ia-modelo-base.json", result);
              }}
            >
              Exportar modelo e base
            </Button>
            <Button
              variant="primary"
              disabled={busy}
              onClick={async () => {
                const result = await act({ action: "gf_train" });
                if (result)
                  notify?.(
                    `Modelo versão ${result.version} treinado com ${result.examples} exemplos.`,
                  );
              }}
            >
              Treinar e publicar versão
            </Button>
          </div>
          <p>
            {data.model
              ? "Modelo v" + data.model.id + " · " + date(data.model.created)
              : "Modelo inicial com exemplos de partida."}{" "}
            · {plural(data.examples.length, "exemplo adicional listado", "exemplos adicionais listados")}.
          </p>
          {data.model && (
            <details>
              <summary>Verificações fixas desta versão</summary>
              {(
                JSON.parse(data.model.evaluation) as {
                  text: string;
                  expected: string;
                  intent: string;
                }[]
              ).map((row, index) => (
                <p key={index}>
                  {row.expected === row.intent ? "✓" : "⚠"} {row.text}:{" "}
                  {row.intent} (esperado: {row.expected})
                </p>
              ))}
              <small>
                Conjunto pequeno de verificações. Não mede desempenho em
                clientes reais.
              </small>
            </details>
          )}
        </section>
        <section className="card gf-pad">
          <h2>Base de respostas aprovadas</h2>
          <form
            onSubmit={async (event) => {
              event.preventDefault();
              if (await act({ action: "gf_knowledge", question, answer })) {
                setQuestion("");
                setAnswer("");
              }
            }}
          >
            <label className="field">
              Pergunta / palavras-chave
              <input
                required
                maxLength={1000}
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
              />
            </label>
            <label className="field">
              Resposta aprovada
              <textarea
                required
                rows={4}
                maxLength={3000}
                value={answer}
                onChange={(event) => setAnswer(event.target.value)}
              />
            </label>
            <Button type="submit" disabled={busy} variant="primary">
              Adicionar à base
            </Button>
          </form>
          {data.knowledge.map((item) => (
            <article className="gf-letter" key={item.id}>
              <b>{item.question}</b>
              <p>{item.answer}</p>
              <Button
                variant="icon"
                title="Remover resposta aprovada"
                disabled={busy}
                onClick={() => {
                  void ask(`Remover a resposta aprovada "${item.question}"? A França IA deixa de usá-la.`, "Remover")
                    .then((ok) => { if (ok) void act({ action: "gf_knowledge", remove: item.id }); });
                }}
              >
                <Trash2 size={15} />
              </Button>
            </article>
          ))}
        </section>
      </div>
      <section className="card gf-pad">
        <h2>Fluxo comercial</h2>
        <p>
          Apresentação → relato literal → objetivo → prazo → convite →
          disponibilidade → confirmação. Pedidos de atendimento humano pausam a
          SDR; pedidos de não contato bloqueiam novos envios e encerram
          cadências.
        </p>
        <p>
          No modo assistido de Integrações → E-mail, a França IA prepara
          rascunhos para você revisar e enviar. Preços,
          promessas e casos comerciais devem ser cadastrados e aprovados na base
          antes de serem usados.
        </p>
      </section>
    </>
  );
}
