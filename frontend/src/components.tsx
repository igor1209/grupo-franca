import {Component,useEffect,useId,useRef,useState,type ButtonHTMLAttributes,type ReactNode} from 'react';
import {IconPlus as Plus,IconSearch as Search,IconX as X,IconLoader2 as LoaderCircle,IconAlertCircle as AlertCircle,IconCircleCheck as CheckCircle2} from '@tabler/icons-react';
import type {Lead,State} from './types';
import {initials} from './api';
export function Button({children,onClick,variant='',disabled=false,type='button',title,...aria}:{children:ReactNode;onClick?:()=>void;variant?:string;disabled?:boolean;type?:'button'|'submit';title?:string}&Pick<ButtonHTMLAttributes<HTMLButtonElement>,'aria-expanded'|'aria-label'|'aria-pressed'|'aria-current'>){return <button title={title} type={type} className={'btn '+variant} onClick={onClick} disabled={disabled} {...aria}>{children}</button>}
// level 2: seção secundária na mesma tela (um só h1 por tela).
export function Header({title,description,children,level=1}:{title:string;description:string;children?:ReactNode;level?:1|2}){const H=level===1?'h1':'h2';return <div className="page-heading"><div><H>{title}</H><p>{description}</p></div><div className="heading-actions">{children}</div></div>}
export function NewButton({onClick}:{onClick:()=>void}){return <Button variant="primary" onClick={onClick}><Plus size={17}/>Novo contato</Button>}
/** Rosca de uma escala de cores com o total no centro e a legenda ao lado (como o gráfico do painel do Twenty). */
export function Donut({label,parts}:{label:string;parts:{label:string;value:number;color:string}[]}){
  const total=parts.reduce((n,p)=>n+p.value,0),R=40,C=2*Math.PI*R;let offset=0;
  return <div className="donut">
    <svg role="img" aria-label={`${label}: ${total} no total`} viewBox="0 0 100 100" width="132" height="132">
      <circle className="donut-track" cx="50" cy="50" r={R} fill="none" strokeWidth="12"/>
      {parts.filter(p=>p.value>0).map(p=>{const len=p.value/total*C,el=<circle key={p.label} className="donut-slice" cx="50" cy="50" r={R} fill="none" strokeWidth="12" stroke={p.color} strokeDasharray={`${Math.max(len-1.5,0)} ${C}`} strokeDashoffset={-offset} transform="rotate(-90 50 50)"/>;offset+=len;return el;})}
      <text x="50" y="50" textAnchor="middle" dominantBaseline="central" className="donut-total">{total}</text>
    </svg>
    <ul className="donut-legend">{parts.map(p=><li key={p.label}><i style={{background:p.color}}/><span>{p.label}</span><b>{p.value}</b></li>)}</ul>
  </div>;
}
/** Ilustração isométrica dos estados vazios (cor do acento, como nas telas vazias do Twenty). */
export function EmptyArt(){return <svg className="empty-art" viewBox="0 0 96 76" width="96" height="76" aria-hidden="true"><polygon className="art-left" points="12,30 48,48 48,68 12,50"/><polygon className="art-right" points="84,30 48,48 48,68 84,50"/><polygon className="art-top" points="48,12 84,30 48,48 12,30"/><ellipse className="art-hole" cx="48" cy="30" rx="9" ry="5"/><polygon className="art-chip-top" points="76,10 84,14 76,18 68,14"/><polygon className="art-chip-side" points="68,14 76,18 76,24 68,20"/></svg>}
export function Empty({title,description,children}:{title:string;description:string;children?:ReactNode}){return <div className="empty"><EmptyArt/><h3>{title}</h3><p>{description}</p>{children}</div>}
export function SearchBox({value,onChange,placeholder='Buscar contato ou empresa…'}:{value:string;onChange:(v:string)=>void;placeholder?:string}){return <label className="search"><Search size={17}/><input aria-label={placeholder} value={value} onChange={e=>onChange(e.target.value)} placeholder={placeholder}/></label>}
export function Phase({lead,state}:{lead:Lead;state:State}){return <><span className={'status '+(lead.blocked?'red':lead.paused?'amber':lead.phase==='booked'?'green':lead.phase==='opening'?'neutral':'blue')}><i/>{lead.blocked?'Não contatar':lead.paused?'Pausado':state.phases[lead.phase]||lead.phase}</span><Temperature value={state.lead_temperature?.[lead.id]??''}/></>}
export function Avatar({name,color=''}:{name:string;color?:string}){return <span className={'avatar '+color}>{initials(name)}</span>}
export function Modal({title,description,children,close,busy=false}:{title:string;description?:string;children:ReactNode;close:()=>void;busy?:boolean}){
 const ref=useRef<HTMLDialogElement>(null),heading=useId();
 useEffect(()=>{ref.current?.showModal();
  // Foco no primeiro campo, não no X de fechar.
  ref.current?.querySelector<HTMLElement>('input:not([type=hidden]),select,textarea')?.focus();
  return()=>ref.current?.close()},[]);
 return <dialog ref={ref} aria-labelledby={heading} onCancel={e=>{e.preventDefault();if(!busy)close()}} onClick={e=>{if(e.target===ref.current&&!busy)close()}}><div className="modal-head"><div><h2 id={heading}>{title}</h2>{description&&<p>{description}</p>}</div><Button variant="icon" title="Fechar" disabled={busy} onClick={close}><X size={20}/></Button></div>{children}</dialog>
}
export function Loading(){return <div className="loading"><LoaderCircle className="spin"/><span>Carregando…</span></div>}
export function Brand({className=""}:{className?:string}) {
  return (
    <img
      className={`official-logo ${className}`}
      src="/assets/grupo-franca.svg?v=5"
      width="739"
      height="226"
      alt="Grupo França"
    />
  );
}
const TEMPERATURE:Record<string,string>={frio:'sky',morno:'yellow',quente:'orange'};
/** Chance of closing, from how much the contact told Luiza; nothing while we know nothing. */
export function Temperature({value}:{value:string}){return TEMPERATURE[value]?<span className={'status '+TEMPERATURE[value]} title="Estimada pela IA a partir da conversa; mudanças passam pela aprovação do gerente"><i/>{value[0].toUpperCase()+value.slice(1)}</span>:null}
/** Confirmação única do app para ações sem volta: mesma janela, "Voltar" e botão vermelho com o verbo da ação. */
export function useConfirm(){
 const [ask,setAsk]=useState<{text:string;label:string;resolve:(ok:boolean)=>void}|null>(null);
 const confirm=(text:string,label:string)=>new Promise<boolean>(resolve=>setAsk({text,label,resolve}));
 const finish=(ok:boolean)=>{ask?.resolve(ok);setAsk(null);};
 const dialog=ask&&<Modal title="Confirmar ação" description={ask.text} close={()=>finish(false)}><div className="modal-actions"><Button onClick={()=>finish(false)}>Voltar</Button><Button variant="danger" onClick={()=>finish(true)}>{ask.label}</Button></div></Modal>;
 return [confirm,dialog] as const;
}
/** Aviso no rodapé. Usa popover para ficar na camada de cima, visível mesmo com uma janela aberta. Erro não some sozinho. */
export function Toast({toast,close}:{toast:{text:string;error:boolean};close:()=>void}){
 const ref=useRef<HTMLDivElement&{showPopover?:()=>void}>(null);
 useEffect(()=>{const el=ref.current;if(!el)return;if(!el.showPopover){el.removeAttribute('popover');return;}try{el.showPopover();}catch{/* já aberto */}},[toast]);
 useEffect(()=>{if(toast.error)return;const timer=setTimeout(close,5000);return()=>clearTimeout(timer);},[toast,close]);
 return <div ref={ref} popover="manual" className={'toast '+(toast.error?'error':'')} role={toast.error?'alert':'status'}>{toast.error?<AlertCircle size={18}/>:<CheckCircle2 size={18}/>}<span>{toast.text}</span><button aria-label="Fechar aviso" onClick={close}>×</button></div>;
}
/** Erro inesperado numa tela: mostra aviso com recarregar em vez de deixar a página em branco. */
export class ErrorBoundary extends Component<{children:ReactNode},{failed:boolean}>{
 state={failed:false};
 static getDerivedStateFromError(){return {failed:true};}
 render(){return this.state.failed?<div className="startup" role="alert"><p>Algo deu errado nesta tela.</p><Button onClick={()=>location.reload()}>Recarregar</Button></div>:this.props.children;}
}
/** Motivo obrigatório ao marcar um contato como perdido (funil e ficha). */
export function LostReason({name,busy,save,close}:{name:string;busy:boolean;save:(reason:string)=>Promise<unknown>;close:()=>void}){
  const [reason,setReason]=useState(''),ok=reason.trim().length>=3;
  return <Modal title="Por que foi perdido?" description={name} close={close} busy={busy}><form onSubmit={async e=>{e.preventDefault();if(ok&&await save(reason.trim()))close();}}><label className="field">Motivo da perda<textarea name="reason" required minLength={3} maxLength={1000} value={reason} onChange={e=>setReason(e.target.value)}/></label><div className="modal-actions"><Button type="submit" variant="primary" disabled={busy||!ok}>Marcar como perdido</Button></div></form></Modal>;
}
