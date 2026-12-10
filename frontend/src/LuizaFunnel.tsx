import {useState} from 'react';
import {IconClock as Clock3,IconMessages as MessagesSquare,IconTarget as Target,IconStopwatch as Timer} from '@tabler/icons-react';
import {date} from './api';
import {Temperature} from './components';
import type {LuizaConversation,LuizaStats} from './types';

const pct=(a:number,b:number)=>b?Math.round(100*a/b)+'%':'0%';
const hm=(s:number)=>`${Math.floor(s/3600)}h ${Math.floor(s%3600/60)}m`;
const ms=(s:number)=>`${Math.floor(s/60)}m ${s%60}s`;

/** Manager view of the Luiza conversations: cards, staircase funnel, rates and lead temperature. */
export function LuizaFunnel({stats}:{stats:Record<number,LuizaStats>}) {
  const [days,setDays]=useState(7);
  const s=stats[days];
  const cards=[['Conversas',s.conversations,MessagesSquare],['Tempo total',hm(s.seconds_total),Clock3],
    ['Duração média',ms(s.seconds_avg),Timer],['Contatos qualificados',s.qualified,Target]] as const;
  const steps=[['Conversas',s.conversations],['Conversas +30 s',s.over_30s],['Contatos qualificados',s.qualified]] as const;
  const rates=[['Taxa de conversa +30 s',pct(s.over_30s,s.conversations),'conversas +30 s ÷ conversas'],
    ['Taxa de qualificação',pct(s.qualified,s.contacts),'contatos qualificados ÷ contatos atendidos']] as const;
  const top=Math.max(s.conversations,1);
  return <section className="card work-pad luiza-funnel" aria-label="Conversas da Luiza">
    <div className="work-title"><h2>Conversas da Luiza</h2>
      <label>Período<select aria-label="Período" value={days} onChange={e=>setDays(Number(e.target.value))}>
        <option value={7}>Últimos 7 dias</option><option value={30}>Últimos 30 dias</option><option value={90}>Últimos 90 dias</option></select></label></div>
    {!s.conversations&&<p>Nenhuma conversa neste período.</p>}
    <div className="work-stats">{cards.map(([label,value,Icon])=><article className="card" key={label} aria-label={label}>
      <Icon size={18}/><span>{label}</span><b>{value}</b></article>)}</div>
    <div className="stair" aria-label="Funil de resultados">{steps.map(([label,value],i)=><div key={label} style={{marginLeft:i*6+'%',width:(100-i*6)+'%'}}>
      <span>{label}</span><i style={{width:Math.max(value?3:0,100*value/top)+'%'}}/><b>{value}</b></div>)}</div>
    <div className="work-stats">{rates.map(([label,value,hint])=><article className="card" key={label} aria-label={label} title={hint}>
      <span>{label}</span><b>{value}</b><small>{hint}</small></article>)}</div>
    <h3>Chance de fechar (contatos qualificados)</h3>
    <div className="work-stats">{([['Frio','frio','só quer conhecer'],['Morno','morno','interesse em descoberta'],['Quente','quente','mais perto de fechar']] as const)
      .map(([label,key,hint])=><article className={'card temp-'+key} key={key} aria-label={label}><span>{label}</span><b>{s.temperatures[key]}</b><small>{hint}</small></article>)}</div>
  </section>;
}

const length=(s:number)=>s<60?s+'s':ms(s);

/** Recent conversations, newest first: when, with whom, how long and how warm the contact is. */
export function LuizaConversations({rows}:{rows:LuizaConversation[]}) {
  return <section className="card work-pad" aria-label="Conversas recentes da Luiza">
    <div className="work-title"><h2>Conversas recentes da Luiza</h2></div>
    {rows.length?<div className="table-wrap"><table><thead><tr><th>Data</th><th>Contato</th><th>Duração</th><th>Temperatura</th></tr></thead><tbody>
      {rows.map(r=><tr key={r.cid}><td>{date(r.created)}</td><td>{r.lead_id?(r.company||r.name):'Sem contato'}</td>
        <td>{length(r.seconds)}</td><td><Temperature value={r.temperature}/>{!r.temperature&&'—'}</td></tr>)}</tbody></table></div>
      :<p>Nenhuma conversa registrada ainda. Escolha um contato, converse com a Luiza e clique em encerrar.</p>}
  </section>;
}
