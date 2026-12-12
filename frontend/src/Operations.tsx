import { useState, type FormEvent } from "react";
import {IconPlus as Plus,IconTrash as Trash2,IconCheck as Check,IconClock as Clock3,IconMessageCircle as MessageSquare,IconClipboardList as ClipboardList,IconSitemap as Workflow,IconArrowUpRight as ArrowUpRight,IconDeviceFloppy as Save} from '@tabler/icons-react';
import type { State, Action, Step } from "./types";
import { Avatar, Button, Empty, Header, Modal, Phase } from "./components";
import { date, plural } from "./api";
const kinds = {
  task: "Tarefa manual",
  message: "Mensagem manual",
  wait: "Tempo de espera",
};
export function Cadences({
  state,
  act,
  busy,
  open,
  confirm,
}: {
  state: State;
  act: Action;
  busy: boolean;
  open: (id: number) => void;
  confirm: (s: string, data: Record<string, unknown>) => void;
}) {
  const [editor, setEditor] = useState(false),
    [name, setName] = useState(""),
    [steps, setSteps] = useState<Step[]>([
      {
        kind: "task",
        hours: 0,
        text: "Pesquisar a empresa e preparar a abordagem",
      },
      { kind: "wait", hours: 24, text: "" },
      {
        kind: "message",
        hours: 0,
        text: "Preparar retorno com base na conversa anterior",
      },
    ]),
    [assign, setAssign] = useState<number | null>(null),
    [leadId, setLeadId] = useState("");
  const runs = state.workspace.runs.filter((r) => r.status === "active");
  const available = state.leads.filter(
    (l) => !l.blocked && !l.paused && !runs.some((r) => r.lead_id === l.id),
  );
  function stepChange(i: number, patch: Partial<Step>) {
    setSteps((s) => s.map((v, n) => (n === i ? { ...v, ...patch } : v)));
  }
  async function save(e: FormEvent) {
    e.preventDefault();
    if (await act({ action: "cadence_save", name, steps })) {
      setEditor(false);
      setName("");
    }
  }
  return (
    <>
      <Header
        title="Cadências"
        description="Dê ritmo ao acompanhamento, sem perder o contexto."
      >
        <Button variant="primary" disabled={Boolean(state.user&&state.user.role!=="manager")} onClick={() => setEditor(true)}>
          <Plus size={16} />
          Criar cadência
        </Button>
      </Header>
      <div className="info-banner">
        <Workflow size={19} />
        <span>
          Execução assistida: organize tarefas e esperas. A conclusão é manual e
          não envia mensagens para canais externos.
        </span>
      </div>
      <div className="two-col cadences-grid">
        <section>
          <div className="section-title">
            <h2>Seus fluxos de acompanhamento</h2>
            <span>{state.workspace.cadences.length} fluxos</span>
          </div>
          {state.workspace.cadences.length ? (
            state.workspace.cadences.map((c) => {
              const list: Step[] = JSON.parse(c.steps);
              return (
                <article className="card cadence-card" key={c.id}>
                  <div className="card-heading">
                    <div className="person">
                      <div className="cadence-symbol">
                        <Workflow size={21} />
                      </div>
                      <div>
                        <h2>{c.name}</h2>
                        <p>
                          {list.length} etapas ·{" "}
                          {runs.filter((r) => r.cadence_id === c.id).length} em
                          andamento
                        </p>
                      </div>
                    </div>
                  </div>
                  <ol className="cadence-steps">
                    {list.map((s, i) => (
                      <li key={i}>
                        <span
                          className={
                            "step-icon " +
                            (s.kind === "wait"
                              ? "amber"
                              : s.kind === "message"
                                ? "green"
                                : "blue")
                          }
                        >
                          {s.kind === "wait" ? (
                            <Clock3 size={15} />
                          ) : s.kind === "message" ? (
                            <MessageSquare size={15} />
                          ) : (
                            <ClipboardList size={15} />
                          )}
                        </span>
                        <div>
                          <b>{kinds[s.kind]}</b>
                          <p>{s.text || "Aguardar o prazo definido"}</p>
                        </div>
                        <small>
                          {s.hours > 0 ? s.hours + "h" : "Imediato"}
                        </small>
                      </li>
                    ))}
                  </ol>
                  <div className="cadence-footer">
                    <span className="label-tag">Acompanhamento manual</span>
                    <Button
                      disabled={busy || !available.length}
                      onClick={() => {
                        setLeadId(String(available[0]?.id || ""));
                        setAssign(c.id);
                      }}
                    >
                      <Plus size={15} />
                      Adicionar contato
                    </Button>
                    {!available.length && <small className="disabled-reason">Todos os contatos livres já estão em uma cadência.</small>}
                  </div>
                </article>
              );
            })
          ) : (
            <section className="card">
              <Empty
                title="Um fluxo para cada estratégia"
                description="Crie uma sequência de ações, mensagens manuais e esperas."
              >
                <Button variant="primary" disabled={Boolean(state.user&&state.user.role!=="manager")} onClick={() => setEditor(true)}>
                  <Plus size={16} />
                  Criar primeiro fluxo
                </Button>
              </Empty>
            </section>
          )}
        </section>
        <section>
          <div className="section-title">
            <h2>Em andamento</h2>
            <span>{plural(runs.length, "contato", "contatos")}</span>
          </div>
          {runs.length ? (
            runs.map((r) => {
              const l = state.leads.find((l) => l.id === r.lead_id)!,
                c = state.workspace.cadences.find(
                  (c) => c.id === r.cadence_id,
                )!,
                list: Step[] = JSON.parse(c.steps),
                s = list[r.step],
                // Motivo visível: botão desativado sem explicação parece defeito.
                why = l.blocked ? "Contato em Não contatar." : l.paused ? "Contato pausado."
                  : s.kind === "wait" && r.due > state.now ? `Disponível a partir de ${date(r.due)}.` : "";
              return (
                <article className="card run-card" key={r.id}>
                  <div className="person">
                    <Avatar name={l.company || l.name} />
                    <div>
                      <h3>{l.company || l.name}</h3>
                      <small>{c.name}</small>
                    </div>
                    <Phase lead={l} state={state} />
                  </div>
                  <div className="run-progress">
                    <span>
                      Etapa {r.step + 1} de {list.length}
                    </span>
                    <div className="progress-track">
                      <div
                        style={{ width: `${(r.step / list.length) * 100}%` }}
                      />
                    </div>
                  </div>
                  <div className="run-task">
                    <b>{kinds[s.kind]}</b>
                    <p>{s.text || "Aguardar o prazo definido"}</p>
                    <small>
                      <Clock3 size={13} />
                      {date(r.due)}
                      {r.due <= state.now ? " · Disponível" : ""}
                    </small>
                  </div>
                  <div className="row-actions wrap">
                    <Button
                      variant="primary"
                      disabled={busy || Boolean(why)}
                      onClick={() => act({ action: "cadence_next", id: l.id })}
                    >
                      <Check size={15} />
                      Concluir etapa
                    </Button>
                    {why && <small className="disabled-reason">{why}</small>}
                    <Button onClick={() => open(l.id)}>
                      Conversa
                      <ArrowUpRight size={14} />
                    </Button>
                    <Button
                      variant="text"
                      disabled={busy}
                      onClick={() =>
                        confirm("Encerrar este acompanhamento manual?", {
                          action: "cadence_cancel",
                          id: l.id,
                        })
                      }
                    >
                      Encerrar
                    </Button>
                  </div>
                </article>
              );
            })
          ) : (
            <section className="card">
              <Empty
                title="Pronto para começar"
                description="Adicione um contato disponível a uma cadência para acompanhar as etapas."
              />
            </section>
          )}
        </section>
      </div>
      {editor && (
        <Modal
          title="Criar cadência"
          description="Os prazos começam a contar ao entrar em cada etapa, em horas corridas."
          busy={busy}
          close={() => setEditor(false)}
        >
          <form onSubmit={save}>
            <label className="field">
              Nome do fluxo
              <input
                autoFocus
                required
                value={name}
                maxLength={120}
                onChange={(e) => setName(e.target.value)}
                placeholder="Ex.: Prospecção inicial B2B"
              />
            </label>
            <div className="step-editor-list">
              {steps.map((s, i) => (
                <div key={i} className="step-editor">
                  <div className="step-editor-heading">
                    <span>ETAPA {String(i + 1).padStart(2, "0")}</span>
                    <Button
                      variant="icon"
                      title={"Remover etapa " + (i + 1)}
                      disabled={steps.length === 1}
                      onClick={() =>
                        setSteps((old) => old.filter((_, n) => n !== i))
                      }
                    >
                      <Trash2 size={15} />
                    </Button>
                  </div>
                  <div className="form-grid">
                    <label>
                      Tipo
                      <select
                        value={s.kind}
                        onChange={(e) =>
                          stepChange(i, {
                            kind: e.target.value as Step["kind"],
                          })
                        }
                      >
                        {Object.entries(kinds).map(([v, t]) => (
                          <option key={v} value={v}>
                            {t}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Prazo em horas
                      <input
                        type="number"
                        min={0}
                        max={720}
                        step={1}
                        required
                        value={s.hours}
                        onChange={(e) =>
                          stepChange(i, { hours: Number(e.target.value) })
                        }
                      />
                    </label>
                    {s.kind !== "wait" && (
                      <label className="full">
                        {s.kind === "message"
                          ? "Mensagem para preparar"
                          : "Descrição da tarefa"}
                        <textarea
                          rows={2}
                          required
                          maxLength={4000}
                          value={s.text}
                          onChange={(e) =>
                            stepChange(i, { text: e.target.value })
                          }
                        />
                      </label>
                    )}
                  </div>
                </div>
              ))}
            </div>
            <Button
              disabled={steps.length >= 20}
              onClick={() =>
                setSteps((old) => [
                  ...old,
                  { kind: "task", hours: 0, text: "" },
                ])
              }
            >
              <Plus size={15} />
              Adicionar etapa
            </Button>
            <div className="modal-actions">
              <Button disabled={busy} onClick={() => setEditor(false)}>
                Cancelar
              </Button>
              <Button type="submit" disabled={busy} variant="primary">
                <Save size={15} />
                Salvar fluxo
              </Button>
            </div>
          </form>
        </Modal>
      )}
      {assign !== null && (
        <Modal
          title="Iniciar acompanhamento"
          description="O contato poderá participar de uma cadência por vez."
          busy={busy}
          close={() => setAssign(null)}
        >
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (
                await act({
                  action: "cadence_assign",
                  cadence: assign,
                  id: Number(leadId),
                })
              )
                setAssign(null);
            }}
          >
            <label className="field">
              Contato disponível
              <select
                required
                value={leadId}
                onChange={(e) => setLeadId(e.target.value)}
              >
                {available.map((l) => (
                  <option key={l.id} value={l.id}>
                    {l.company || l.name} · {l.name}
                  </option>
                ))}
              </select>
            </label>
            <div className="modal-actions">
              <Button disabled={busy} onClick={() => setAssign(null)}>
                Cancelar
              </Button>
              <Button
                type="submit"
                variant="primary"
                disabled={busy || !leadId}
              >
                Iniciar acompanhamento
              </Button>
            </div>
          </form>
        </Modal>
      )}
    </>
  );
}
