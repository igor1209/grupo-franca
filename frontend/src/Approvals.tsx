import {useState} from 'react';
import {Button,Empty,Header,useConfirm} from './components';
import {date,plural} from './api';
import {type Action,type Proposal,type State} from './types';
import {FACTS} from './LeadPanel';

const LEVEL: Record<string, string> = {frio: 'Frio', morno: 'Morno', quente: 'Quente'};
const STATUS: Record<Proposal['status'], string> = {pendente: 'Pendente', aprovada: 'Aprovada', rejeitada: 'Rejeitada', obsoleta: 'Obsoleta'};

/** Fila de propostas dos agentes. Só o gerente vê; nada muda no CRM sem clique aqui. */
export function Approvals({state, act, busy}: {state: State; act: Action; busy: boolean}) {
  const [reasons, setReasons] = useState<Record<number, string>>({});
  const [done, setDone] = useState('');
  const [ask, confirmDialog] = useConfirm();
  const items = state.proposals ?? [];
  const pending = items.filter(p => p.status === 'pendente').length;
  const decide = async (p: Proposal, approve: boolean) => {
    if (await act({action: approve ? 'gf_proposal_approve' : 'gf_proposal_reject', proposal: p.id, motivo: reasons[p.id] ?? ''}))
      setDone(approve ? `Temperatura de ${p.company || p.name} atualizada para ${LEVEL[p.valor_proposto]}.` : `Proposta de ${p.company || p.name} rejeitada.`);
  };

  return (
    <>
      <Header title="Aprovações" description={`${plural(pending,'proposta','propostas')} de temperatura aguardando sua decisão. Nada muda no CRM sem sua aprovação.`} />
      {confirmDialog}
      <section className="card work-pad">
        {done && <p role="status">{done}</p>}
        {items.length === 0 ? (
          <Empty title="Nenhuma proposta" description="Quando um agente sugerir uma temperatura, ela aparece aqui." />
        ) : (
          <>{[items.filter(p => p.status === 'pendente'), items.filter(p => p.status !== 'pendente')].map((group, decided) => {
            const list = <ul className="approval-list">
            {group.map(p => (
              <li key={p.id} className="approval-item" aria-label={`Proposta ${p.id} de ${p.company || p.name}`}>
                <header>
                  <strong>{p.company || p.name}</strong>
                  <span className={`status ${p.status === 'aprovada' ? 'green' : p.status === 'pendente' ? 'amber' : 'red'}`}>{STATUS[p.status]}</span>
                </header>
                <p>
                  Base <b>{LEVEL[p.valor_base]}</b> → proposta <b>{LEVEL[p.valor_proposto]}</b> · {p.fatos_contados} {p.fatos_contados === 1 ? 'fato' : 'fatos'} · Sugerido pela IA · {date(p.created)}
                </p>
                <p className="approval-why">{p.justificativa}</p>
                <ul className="approval-evidence" aria-label="Evidências">
                  {p.evidencias.map(e => <li key={e.campo + e.trecho}><b>{FACTS[e.campo] ?? e.campo}:</b> “{e.trecho}”</li>)}
                </ul>
                {p.status === 'pendente' ? (
                  <div className="approval-actions">
                    <label>Motivo (opcional, usado se rejeitar)
                      <textarea maxLength={500} rows={2} value={reasons[p.id] ?? ''} onChange={e => setReasons({...reasons, [p.id]: e.target.value})} />
                    </label>
                    <Button variant="primary" disabled={busy} onClick={async () => {
                      if (await ask(`Mudar a temperatura oficial de ${LEVEL[p.valor_anterior || p.valor_base]} para ${LEVEL[p.valor_proposto]}?`, 'Aprovar temperatura')) void decide(p, true);
                    }}>Aprovar</Button>
                    <Button disabled={busy} onClick={() => void decide(p, false)}>Rejeitar</Button>
                  </div>
                ) : (
                  <p className="approval-decided">{p.decided_at ? date(p.decided_at) : ''}{p.motivo ? ` · ${p.motivo}` : ''}</p>
                )}
              </li>
            ))}
          </ul>;
            // Decididas ficam recolhidas: a fila do gerente é o que ainda espera decisão.
            return !group.length ? null : decided ? <details key="decided"><summary>Decididas ({group.length})</summary>{list}</details> : <div key="pending">{list}</div>;
          })}</>
        )}
      </section>
    </>
  );
}
