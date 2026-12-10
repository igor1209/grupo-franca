import {useEffect,useRef,useState} from 'react';
import {LiveVoiceSession} from './liveVoice';

export function LuizaLive({keyStatus,leads=[]}:{keyStatus:'configurada'|'ausente'|'verificando';leads?:{id:number;name:string;company:string}[]}) {
  const session=useRef<LiveVoiceSession|null>(null);
  const mounted=useRef(true);
  const [active,setActive]=useState(false),[status,setStatus]=useState('Pronta para conversar');
  const [leadId,setLeadId]=useState(''),[elapsed,setElapsed]=useState(0),[heard,setHeard]=useState(''),[latency,setLatency]=useState<number|null>(null),[blocked,setBlocked]=useState(false);
  useEffect(()=>{
    mounted.current=true;
    return ()=>{mounted.current=false;void session.current?.stop();session.current=null;};
  },[]);
  function start(){
    if(session.current)return;
    setHeard('');setLatency(null);
    const current=new LiveVoiceSession(notice=>{
      if(!mounted.current)return;
      setStatus(notice.status);setElapsed(notice.elapsed);setBlocked(Boolean(notice.audioBlocked));
      if(notice.heard)setHeard(notice.heard);
      if(notice.latencyMs!==undefined)setLatency(notice.latencyMs);
    },()=>{session.current=null;if(mounted.current)setActive(false);},leadId?Number(leadId):undefined);
    session.current=current;setActive(true);
    void current.start();
  }
  return <section className="card work-pad" aria-label="Conversa com a Luiza">
    <h2>Conversar com a Luiza</h2>
    <p>Converse pelo navegador com a Luiza, assistente virtual do Grupo França. Use fones, comece dizendo "alô" e interrompa falando normalmente. A conversa consome créditos da OpenAI e não envia mensagens, nem altera contatos ou agenda.</p>
    {keyStatus==='verificando'&&<p role="status">Verificando configuração…</p>}
    {keyStatus==='ausente'&&<p role="alert">A conversa por voz não está disponível no momento. Fale com o administrador do sistema.</p>}
    {leads.length>0&&<label>Contato para a Luiza qualificar (opcional)<select value={leadId} disabled={active} onChange={e=>setLeadId(e.target.value)}><option value="">Nenhum: só conversar</option>{leads.map(l=><option key={l.id} value={l.id}>{l.company||l.name}</option>)}</select></label>}
    <p role="status">{status} · {elapsed}s decorridos</p>
    {latency!==null&&<p aria-label="Latência aproximada">Última resposta: ≈ {latency} ms após sua fala (medida no navegador)</p>}
    {heard&&<p aria-label="Última fala reconhecida">Você disse: {heard}</p>}
    <div className="gf-actions">
      <button className="btn" disabled={active||keyStatus!=="configurada"} onClick={start}>Iniciar conversa com a Luiza</button>
      {blocked&&<button className="btn primary" onClick={()=>void session.current?.unlockAudio().catch(()=>undefined)}>Liberar áudio</button>}
      <button className="btn" disabled={!active} onClick={()=>void session.current?.stop()}>Encerrar conversa com a Luiza</button>
    </div>
  </section>;
}
