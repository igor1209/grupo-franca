import {useState,type FormEvent} from 'react';
import {IconDeviceFloppy as Save} from '@tabler/icons-react';
import {Button,Empty,Header} from './components';
import {FrancaAI} from './Platform';
import {date} from './api';
import {type State,type Lead,type Action} from './types';

export function whatsappLink(value:string){
  if(value.includes('@'))return '';
  let number=value.replace(/\D/g,'');
  if(!value.trim().startsWith('+')&&[10,11].includes(number.length))number='55'+number;
  return /^[1-9]\d{9,14}$/.test(number)?'https://wa.me/'+number:'';
}
export {WhatsAppIntegration as WhatsAppPage} from './WhatsApp';
export {VoicePanel as CallsHistory} from './Voice';
export function CadenceHistory({state,open}:{state:State;open:(id:number)=>void}){
  const labels:Record<string,string>={active:'Em andamento',done:'Concluída',cancelled:'Cancelada'};
  return <><Header title="Histórico de cadências" description="Acompanhamento dos fluxos."/><section className="card work-pad">{state.workspace.runs.length?<div className="table-wrap"><table><thead><tr><th>Contato</th><th>Fluxo</th><th>Etapa atual</th><th>Prazo da etapa</th><th>Status</th></tr></thead><tbody>{state.workspace.runs.map(r=><tr key={r.id}><td><Button variant="text" onClick={()=>open(r.lead_id)}>{state.leads.find(l=>l.id===r.lead_id)?.name||'Abrir contato'}</Button></td><td>{state.workspace.cadences.find(c=>c.id===r.cadence_id)?.name||'Fluxo'}</td><td>{r.status==='done'?'Finalizada':r.step+1}</td><td>{date(r.due)}</td><td>{labels[r.status]||r.status}</td></tr>)}</tbody></table></div>:<Empty title="Nenhuma cadência registrada" description="As execuções dos fluxos aparecerão aqui."/>}</section></>;
}
export function Returns({state,open}:{state:State;open:(id:number)=>void}){
  const rows=state.leads.filter(l=>l.followup&&!l.blocked).sort((a,b)=>a.followup.localeCompare(b.followup));
  return <><Header title="Retornos" description="Acompanhamentos programados."/><section className="card work-pad">{rows.map(l=><div className="channel-contact" key={l.id}><span><b>{l.name||l.company}</b><small>{date(l.followup)} · {l.followup<=state.now?'Pendente':'Programado'}</small></span><Button aria-label={'Ver ficha de '+(l.name||l.company)} onClick={()=>open(l.id)}>Ver ficha</Button></div>)}{!rows.length&&<Empty title="Nenhum retorno programado" description="Programe o próximo contato na ficha do lead."/>}</section></>;
}
// Rascunho de nota não salva, por contato: sobrevive à troca de contato até salvar ou recarregar a página.
const noteDrafts=new Map<number,string>();
// Atalho de retorno: dia N a partir de hoje, às 09:00 (regra do dono: 3 dias sem resposta = sem seguimento).
function inDays(now:string,days:number){return new Date(Date.parse(now.slice(0,10)+'T00:00:00Z')+days*86400000).toISOString().slice(0,10)+'T09:00';}
export function ContactNotes({lead,act,busy,now}:{lead:Lead;act:Action;busy:boolean;now?:string}){
  const [notes,setNotes]=useState(noteDrafts.get(lead.id)??lead.notes),[followup,setFollowup]=useState(lead.followup.slice(0,16));
  async function save(e:FormEvent){e.preventDefault();if(await act({action:'notes',id:lead.id,notes,followup},'Ficha salva.'))noteDrafts.delete(lead.id);}
  return <form onSubmit={save}><label>Notas internas<textarea className="grow" value={notes} onChange={e=>{setNotes(e.target.value);noteDrafts.set(lead.id,e.target.value);}} maxLength={20000} rows={Math.min(14,Math.max(4,notes.split('\n').length+1))}/></label><label>Próximo retorno<input type="datetime-local" disabled={Boolean(lead.blocked)} min={now?.slice(0,16)} value={followup} onChange={e=>setFollowup(e.target.value)}/></label>{now&&!lead.blocked&&<div className="row-actions wrap">{([['Amanhã',1],['Em 3 dias',3],['Em 1 semana',7]] as const).map(([label,days])=><Button key={label} variant="text" onClick={()=>setFollowup(inDays(now,days))}>{label}</Button>)}{followup&&<Button variant="text" onClick={()=>setFollowup('')}>Remover retorno</Button>}</div>}<div className="modal-actions"><Button type="submit" disabled={busy} variant="primary"><Save size={15}/>Salvar ficha</Button></div></form>;
}
export function AgentSettings({state,act,busy}:{state:State;act:Action;busy:boolean}){
  return <><Header title="Agentes de IA" description="França IA (texto) e Luiza (voz)."/><section className="card work-pad"><h2>França IA · Aquisição de clientes</h2><p>Apresentação, diagnóstico da necessidade, qualificação e encaminhamento para reunião com {state.config.owner}.</p><form onSubmit={async e=>{e.preventDefault();await act({action:'config',...Object.fromEntries(new FormData(e.currentTarget))},'Configuração dos agentes salva.');}}><div className="form-grid">{[['outbound','Apresentação'],['inbound','Recepção'],['question','Pergunta de qualificação'],['invite','Convite para reunião']].map(([key,label])=><label key={key}>{label}<textarea name={key} defaultValue={String(state.config[key as keyof typeof state.config])} required maxLength={10000} rows={3}/></label>)}<label>Início do atendimento<input type="number" name="start" min={0} max={23} defaultValue={state.config.start}/></label><label>Fim do atendimento<input type="number" name="end" min={1} max={24} defaultValue={state.config.end}/></label></div><div className="modal-actions"><Button type="submit" variant="primary" disabled={busy}>Salvar assistente</Button></div></form></section><details className="card work-pad advanced-agent"><summary>Conhecimento e treinamento</summary><FrancaAI state={state} act={act} busy={busy}/></details></>;
}
