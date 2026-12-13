import {useEffect,useRef,useState} from 'react';
import {IconX as X} from '@tabler/icons-react';
import {date,json} from './api';
import {Button,LostReason,Temperature} from './components';
import {ContactNotes,whatsappLink} from './Sections';
import {SecretNote} from './SecretNote';
import {can,COMMERCIAL_STAGES,followupStatus,ORIGIN,overdueDays,type Action,type Lead,type State} from './types';

export const FACTS:Record<string,string>={company:'Empresa',activity:'Atividade',difficulty:'Dificuldade',process:'Processo atual',interest:'Interesse',decision_role:'Papel na decisão',timing:'Prazo',next_action:'Próxima ação'};

function Row({label,children}:{label:string;children:React.ReactNode}){
  return <div className="panel-row"><span className="panel-label">{label}</span><span className="panel-value">{children}</span></div>;
}

/** Ficha do contato em painel lateral de 400 px (não bloqueia a lista), como no Twenty. */
export function LeadPanel({lead,state,manager,act,busy,edit,remove,block,close}:{lead:Lead;state:State;manager:boolean;act:Action;busy:boolean;edit:(l:Lead)=>void;remove:(l:Lead)=>void;block:(l:Lead)=>void;close:()=>void}){
  useEffect(()=>{const key=(e:KeyboardEvent)=>{if(e.key!=='Escape'||document.querySelector('dialog[open]'))return;
    // Esc num campo (nota, data, seletor) é do campo: não fecha a ficha nem some com o texto digitado.
    if(e.target instanceof HTMLElement&&e.target.closest('input,textarea,select,[contenteditable]'))return;
    close();};window.addEventListener('keydown',key);return()=>window.removeEventListener('keydown',key);},[close]);
  // Foco vai para a ficha ao abrir outro contato e volta para onde estava ao fechar.
  const heading=useRef<HTMLHeadingElement>(null);
  useEffect(()=>{const back=document.activeElement as HTMLElement|null;heading.current?.focus();return()=>{if(back?.isConnected)back.focus();};},[lead.id]);
  const stage=state.team?.stages[lead.id],stageLabel=lead.blocked?'Não contatar':state.team?.stage_labels[stage||'']||state.phases[lead.phase]||'';
  const [losing,setLosing]=useState(false);
  const labels=state.team?.stage_labels||COMMERCIAL_STAGES;
  const owner=state.workspace.meta[lead.id]?.owner||state.user?.name||'';
  const tags=(state.workspace.meta[lead.id]?.tags||'').split(';').map(t=>t.trim()).filter(Boolean);
  const link=!lead.blocked&&whatsappLink(lead.contact);
  const luiza=state.luiza_info?.[lead.id];
  const reason=(state as State&{commercial?:{profiles?:Record<string,{reason?:string}>}}).commercial?.profiles?.[lead.id]?.reason||'';
  return <aside className="side-panel" aria-label="Ficha do contato">
    <header className="panel-head"><h2 ref={heading} tabIndex={-1}>{lead.name||lead.company}</h2><Button variant="icon" title="Fechar ficha" onClick={close}><X size={16}/></Button></header>
    <div className="panel-body">
      {lead.paused&&!lead.blocked&&<p className="status amber">IA pausada neste contato</p>}
      <section><h3>Contato</h3>
        <Row label="Empresa">{lead.company||'—'}</Row>
        <Row label="Telefone">{lead.contact||'—'}</Row>
        <Row label="Origem">{ORIGIN[lead.origin]||lead.origin}{lead.target?` · ${lead.target}`:''}</Row>
        <Row label="Responsável">{owner||'—'}</Row>
        {tags.length>0&&<Row label="Tags"><span className="tag-list" aria-label="Tags" title={tags.join('; ')}>{tags.slice(0,6).map((t,i)=><span key={i} className="tag">{t}</span>)}{tags.length>6&&<span className="tag">+{tags.length-6}</span>}</span></Row>}
      </section>
      <section><h3>Funil</h3>
        <Row label="Etapa">{lead.blocked?<span className="status neutral" data-tone="lost">{stageLabel}</span>:
          <select aria-label="Etapa" value={stage||'new'} disabled={busy||!can(state,'move')} onChange={e=>{const next=e.target.value;if(next==='lost')setLosing(true);else void act({action:'team_move',id:lead.id,stage:next});}}>
            {Object.entries(labels).map(([v,t])=><option key={v} value={v}>{t}</option>)}
          </select>}</Row>
        {losing&&<LostReason name={lead.name||lead.company} busy={busy} save={reason=>act({action:'team_move',id:lead.id,stage:'lost',reason})} close={()=>setLosing(false)}/>}
        {stage==='lost'&&reason&&<Row label="Motivo da perda"><span className="note-view">{reason}</span></Row>}
        <Row label="Retorno">{lead.followup?date(lead.followup):'Sem retorno'}{followupStatus(lead,state.now)==='overdue'&&<span className="status red overdue">{(n=>n?`Vencido há ${n} dia${n>1?'s':''}`:'Vencido')(overdueDays(lead,state.now))}</span>}</Row>
        <Row label="Temperatura"><Temperature value={state.lead_temperature?.[lead.id]??''}/>{!state.lead_temperature?.[lead.id]&&'—'}</Row>
      </section>
      {/* Notas logo abaixo do funil: é o que se lê primeiro ao abrir a ficha. */}
      {can(state,'edit')?<ContactNotes key={lead.id} lead={lead} act={act} busy={busy} now={state.now}/>:<section><h3>Notas internas</h3><p className="note-view">{lead.notes||'Sem notas.'}</p></section>}
      {luiza&&<section><h3>Luiza (voz) <span className="status neutral">IA</span></h3><p><small>Inferido pela Luiza na ligação. Confirme com o cliente.</small></p>
        {luiza.facts.map(f=><Row key={f.field} label={FACTS[f.field]||f.field}>{f.value}</Row>)}
        {luiza.notes.map((n,i)=><p key={i}><small>{date(n.created)}</small> {n.text}</p>)}
      </section>}
      <section><h3>Necessidade</h3><p className="note-view">{lead.need||'Sem necessidade registrada.'}</p>{lead.blocked?<p>Contato em Não contatar.</p>:null}</section>
      <div className="gf-actions">
        {link&&<a className="btn primary" href={link} target="_blank" rel="noopener noreferrer" aria-label="Abrir WhatsApp (abre em nova aba)">Abrir WhatsApp</a>}
        {can(state,'edit')&&<Button onClick={()=>edit(lead)}>Editar cadastro</Button>}
        {!lead.blocked&&can(state,'message')&&<Button disabled={busy} onClick={()=>void act({action:'pause',id:lead.id})}>{lead.paused?'Retomar IA neste contato':'Pausar IA neste contato'}</Button>}
        {!lead.blocked&&can(state,'edit')&&<Button variant="danger-text" disabled={busy} onClick={()=>block(lead)}>Não contatar</Button>}
        {manager&&<Button disabled={busy} onClick={async()=>{const data=await act({action:'gf_lead_export',id:lead.id});if(data)json(`contato-${lead.id}-dados.json`,data);}}>Exportar dados</Button>}
        {manager&&<Button variant="danger-text" onClick={()=>remove(lead)}>Excluir contato</Button>}
      </div>
      {can(state,'edit')&&<SecretNote key={'s'+lead.id} lead={lead} state={state} act={act} busy={busy}/>}
    </div>
  </aside>;
}
