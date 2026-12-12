import {useCallback, useEffect, useState, type FormEvent} from 'react';
import {IconPhone as Phone,IconRefresh as RefreshCw} from '@tabler/icons-react';
import {api, csv} from './api';
import {Button, Empty, Header, Modal} from './components';
import {can, type State} from './types';
import './voice.css';
import {LuizaLive} from './LuizaLive';
import {LuizaConversations} from './LuizaFunnel';

type Policy = {
  timezone:string; windows:number[][]; weekdays:number[]; daily_attempts:number; weekly_attempts:number;
  ring_seconds:number; max_seconds:number; daily_calls:number; retention_days:number; daily_budget_cents:number;
  reserve_per_call_cents:number; currency:string; budget_basis:string; budget_valid_until:string;
  exposure_verified:boolean; auto_classify:boolean; concurrent_calls?:number; busy_retry_minutes?:number; no_answer_retry_minutes?:number;
};
type Readiness = {state:string; missing?:string[]; test_verified:boolean; enabled:boolean; from_number:string;
  policy:Policy; version_id:number|null; model?:string; voice?:string};
type Task = {id:string;campaign_id:string;lead_id:number;owner_id:number;phone:string;status:string;due:string;priority:number;reason:string};
type Call = {id:string;task_id:string;campaign_id?:string;lead_id:number;owner_id:number;phone:string;status:string;
  created:string;ended:string|null;duration:number;answered_by:string;next_action:string;callback_at:string|null;
  classification:string;summary:string;rationale:string;end_reason:string;is_test:number;active:number;version_id:number;
  first_response_ms:number|null;turn_latencies:string;reserve_cents:number;currency:string;provider_price:string|null;
  provider_currency:string|null;input_bytes:number;output_bytes:number;stream_ended:number;test_verified:number;retained:number};
type Content = {opening:string;knowledge:string;fit_terms:string[];exclusion_terms:string[]};
type Snapshot = {telephony_hold?:boolean;readiness:Readiness;tasks:Task[];calls:Call[];campaigns:{id:string;name:string;status:string;is_test:number;can_control?:boolean;queue_counts?:Record<string,number>;attempts?:number;human_confirmed?:number}[];
  configuration_status?:Record<string,'configurada'|'ausente'>;
  diagnostics?:{capacity:number;occupied:number;available:number;external_connectivity:string};
  metrics:Record<string,number>;version?:{id:number;content:Content}|null;test_phones?:string[];truncated:boolean};
type Preview = {preview_id?:string;items:{lead_id:number;owner:string;phone:string;name:string}[];
  rejected:{lead_id:number;reason:string}[];policy?:Policy;from_number?:string;version_id?:number;is_test?:boolean};
type Detail = {call:Call;transcripts:{item_id:string;role:string;text:string;interrupted:number}[];
  evidence:{field:string;certainty:string;value:string;quote:string}[];tools:{name:string;status:string;result:string}[];
  decision:{classification:string;reason:string}|null};

const states:Record<string,string> = {
  not_configured:'Não configurado',incomplete:'Configuração incompleta',ready_for_test:'Pronto para teste',
  draft:'Rascunho',active:'Em execução',paused:'Pausado',failed:'Com falha',queued:'Na fila',leased:'Preparando',running:'Em ligação',
  review:'Revisão necessária',done:'Sequência encerrada',cancelled:'Cancelado',creating:'Solicitando ligação',
  unknown:'Resultado incerto',initiated:'Iniciada',ringing:'Chamando','in-progress':'Atendida pelo provedor',
  completed:'Concluída pelo provedor',busy:'Ocupado','no-answer':'Não atendeu',canceled:'Cancelada pelo provedor',
  manual_reported:'Registro manual externo',
};
const classifications:Record<string,string> = {qualified:'Qualificado',evaluating:'Em avaliação',no_interest:'Sem interesse',out_of_profile:'Fora do perfil',human_review:'Revisão humana'};
const nextActions:Record<string,string> = {callback:'Retorno combinado',human_review:'Revisão humana',seller_review:'Revisão comercial',no_interest:'Encerrar sequência',do_not_contact:'Não contatar',none:'Sem próxima ação'};
const fieldLabels:Record<string,string> = {company:'Empresa',activity:'Atividade',difficulty:'Dificuldade',process:'Processo atual',interest:'Interesse',decision_role:'Papel na decisão',timing:'Momento',next_action:'Próxima ação'};
const metricLabels:Record<string,string> = {attempted:'Tentativas',provider_answered:'Atendidas pelo provedor',human_confirmed:'Interlocutores identificados',
  useful:'Conversas úteis',suggested_qualified:'Qualificações sugeridas',approved_qualified:'Qualificações aprovadas',meetings_created:'Reuniões criadas no Google',
  confirmed_sales_period:'Vendas manuais no período'};
export const voiceDate = (v:string|null|undefined) => v ? new Date(v).toLocaleString('pt-BR',{timeZone:'America/Sao_Paulo',dateStyle:'short',timeStyle:'short'}) : 'Sem data';
const money = (value:number,currency:string) => (value/100).toLocaleString('pt-BR',{style:'currency',currency});
const timeText = (minutes:number) => String(Math.floor(minutes/60)).padStart(2,'0')+':'+String(minutes%60).padStart(2,'0');
const policyText = (p:Policy) => p.windows.map(([a,b])=>timeText(a)+'–'+timeText(b)).join(' e ');
const errorText = (e:unknown) => e instanceof Error ? e.message : 'Não foi possível concluir. Atualize os dados e tente novamente.';

function useVoice(enabled:boolean,query='') {
  const [data,setData]=useState<Snapshot|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const refresh=useCallback(async(background=false)=>{
    if(!enabled)return;
    try{const result=await api<Snapshot>('/api/voice'+query,undefined,background);if(!result?.readiness)throw new Error('Não foi possível carregar a voz. Atualize a plataforma.');setData(result);setError('');}
    catch(e){setError(errorText(e));}
  },[enabled,query]);
  useEffect(()=>{void refresh();const timer=setInterval(()=>void refresh(true),10000);return()=>clearInterval(timer);},[refresh]);
  const action=async(op:string,body:unknown)=>{
    setBusy(true);setError('');
    try{const result=await api<Record<string,unknown>>('/api/voice/'+op,body);await refresh();return result;}
    catch(e){setError(errorText(e));return null;}
    finally{setBusy(false);}
  };
  return {data,error,busy,refresh,action};
}

export function VoiceSelection({ids,isTest=false,close,done}:{ids:number[];isTest?:boolean;close:()=>void;done?:()=>void}) {
  const [preview,setPreview]=useState<Preview|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[confirmed,setConfirmed]=useState(false),[campaignName,setCampaignName]=useState(isTest?'Teste controlado':'Campanha de prospecção');
  useEffect(()=>{let current=true;api<Preview>('/api/voice/preview',{ids,is_test:isTest}).then(p=>{if(current)setPreview(p);}).catch(e=>{if(current)setError(errorText(e));});return()=>{current=false;};},[ids.join(','),isTest]);
  async function enqueue(){
    setBusy(true);
    try{await api('/api/voice/enqueue',{preview_id:preview?.preview_id,confirmed:true,name:campaignName});done?.();close();}
    catch(e){setError(errorText(e));}
    finally{setBusy(false);}
  }
  return <Modal title={isTest?'Revisar teste controlado':'Revisar discagem'} close={close} busy={busy}>
    {error&&<p role="alert">{error}</p>}
    {!preview&&!error&&<p>Validando contatos e responsáveis…</p>}
    {preview&&<>
      <label>Nome da campanha<input value={campaignName} maxLength={100} onChange={e=>setCampaignName(e.target.value)}/></label><p><b>{preview.items.length} contato(s)</b> · Origem: {preview.from_number||'Ainda não configurada'} · Roteiro v{preview.version_id}</p>
      {preview.policy&&<p>Até {preview.policy.daily_attempts} tentativas por telefone ao dia e {preview.policy.weekly_attempts} em sete dias. Horários: {policyText(preview.policy)}, nos dias aprovados pelo gerente, em Brasília. Uma chamada por vez.</p>}
      <div className="voice-list">{preview.items.map(item=><div key={item.lead_id}><b>{item.name}</b><span>{item.phone} · Responsável: {item.owner}</span></div>)}</div>
      {preview.rejected.length>0&&<div role="status"><h3>Contatos que não entrarão</h3>{preview.rejected.map(item=><p key={item.lead_id}>Contato #{item.lead_id}: {item.reason}</p>)}</div>}
      <p>{isTest?'Este teste cria uma campanha em rascunho. Iniciar campanha autoriza as chamadas reais aos telefones controlados selecionados, com custos. Não cria reuniões nem envia mensagens.':'A confirmação cria uma campanha em rascunho. Use Iniciar campanha para percorrer a fila automaticamente, respeitando a liberação do gerente. Retorno por voz está desativado.'}</p>
      <label className="voice-check"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>{isTest?'Confirmo que controlo estes telefones e autorizo as chamadas desta campanha de teste.':'Revisei contatos, responsáveis, origem e política de tentativas.'}</label>
      <div className="modal-actions"><Button disabled={busy} onClick={close}>Voltar</Button><Button variant="primary" disabled={busy||!confirmed||!preview.items.length||!preview.preview_id} onClick={()=>void enqueue()}>Confirmar inclusão na fila</Button></div>
    </>}
  </Modal>;
}

function CallDetail({id,state,close,changed}:{id:string;state:State;close:()=>void;changed:()=>void}) {
  const [data,setData]=useState<Detail|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const [endConfirmed,setEndConfirmed]=useState(false),[testConfirmed,setTestConfirmed]=useState(false);
  const [classification,setClassification]=useState('human_review'),[stage,setStage]=useState(''),[reason,setReason]=useState('');
  const load=useCallback(async()=>{try{const d=await api<Detail>('/api/voice/calls/'+id);setData(d);setClassification(d.decision?.classification||d.call.classification);}catch(e){setError(errorText(e));}},[id]);
  useEffect(()=>{void load();},[load]);
  async function act(op:string,body:unknown){setBusy(true);setError('');try{await api('/api/voice/'+op,body);await load();changed();}catch(e){setError(errorText(e));}finally{setBusy(false);}}
  const call=data?.call;
  return <Modal title="Detalhes da ligação" close={close} busy={busy}>
    {error&&<p role="alert">{error}</p>}
    {call&&data&&<>
      <p><b>{state.leads.find(l=>l.id===call.lead_id)?.name||'Contato'}</b> · {call.phone} · {voiceDate(call.created)} · Brasília</p>
      {Boolean(call.is_test)&&<p className="voice-notice">Teste controlado · excluído dos indicadores comerciais.</p>}
      <dl className="voice-facts"><dt>Resultado técnico</dt><dd>{states[call.status]||call.status} · {call.duration}s</dd><dt>Detecção do provedor</dt><dd>{call.answered_by||'Não informada'}</dd><dt>Avaliação sugerida</dt><dd>{classifications[call.classification]}</dd><dt>Próxima ação</dt><dd>{nextActions[call.next_action]||'Aguardando revisão'}{call.callback_at?' · '+voiceDate(call.callback_at):''}</dd><dt>Roteiro usado</dt><dd>Versão {call.version_id}</dd><dt>Reserva de orçamento</dt><dd>{money(call.reserve_cents,call.currency)} · estimativa conservadora</dd><dt>Custo informado pela telefonia</dt><dd>{call.provider_price!==null?call.provider_price+' '+call.provider_currency:'Ainda não informado pelo provedor'}</dd></dl>
      <h3>Resumo</h3><p className="voice-pre">{call.summary||'Ainda não há resumo estruturado.'}</p><p>{call.rationale}</p>{call.end_reason&&<p>Encerramento: {call.end_reason}</p>}
      <h3>Evidências</h3>{data.evidence.length?data.evidence.map(e=><div className="voice-evidence" key={e.field}><b>{fieldLabels[e.field]||e.field}</b> · {({confirmed:'Confirmado',inference:'Inferência',missing:'Não informado'} as Record<string,string>)[e.certainty]}<p>{e.value}</p>{e.quote&&<blockquote>{e.quote}</blockquote>}</div>):<p>Nenhuma evidência registrada.</p>}
      {!call.retained&&<p>O conteúdo foi removido conforme a política de retenção.</p>}
      <details><summary>Transcrição e latência</summary>{data.transcripts.map(t=><p className="voice-pre" key={t.item_id}><b>{t.role==='user'?'Interlocutor':'Luiza'}:</b> {t.text}</p>)}<p>Primeira resposta: {call.first_response_ms===null?'não medida':call.first_response_ms+' ms'}. Entre turnos: {JSON.parse(call.turn_latencies||'[]').join(', ')||'não medida'} ms.</p></details>
      {data.tools.filter(t=>t.name==='whatsapp_suggestion').map((t,i)=>{const r=JSON.parse(t.result);return r.text?<div key={i}><h3>Sugestão para WhatsApp</h3><p className="voice-pre">{r.text}</p><p>Não enviada. Revise e confirme no menu WhatsApp.</p></div>:null;})}
      {can(state,'move')&&!call.is_test&&<form onSubmit={e=>{e.preventDefault();void act('review',{id,classification,stage,reason});}}>
        <h3>Revisão comercial</h3><label>Classificação<select value={classification} onChange={e=>setClassification(e.target.value)}>{Object.entries(classifications).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
        <label>Movimentação do funil<select value={stage} onChange={e=>setStage(e.target.value)}><option value="">Manter etapa atual</option>{Object.entries(state.team?.stage_labels||{}).filter(([k])=>k!=='won').map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
        <label>Justificativa<textarea value={reason} onChange={e=>setReason(e.target.value)} required maxLength={2000}/></label><Button type="submit" disabled={busy||!reason.trim()}>Confirmar classificação e movimentação</Button>
        {data.decision&&<p>Última revisão: {classifications[data.decision.classification]} · {data.decision.reason}</p>}
      </form>}
      {Boolean(call.active)&&<div className="voice-notice"><label className="voice-check"><input type="checkbox" checked={endConfirmed} onChange={e=>setEndConfirmed(e.target.checked)}/>Confirmo que desejo encerrar esta ligação ativa.</label><Button disabled={busy||!endConfirmed} onClick={()=>void act('end-call',{id,confirmed:true})}>Solicitar encerramento</Button></div>}
      {state.user?.role==='manager'&&Boolean(call.is_test)&&call.status==='completed'&&<div className="voice-notice"><label className="voice-check"><input type="checkbox" checked={testConfirmed} onChange={e=>setTestConfirmed(e.target.checked)}/>Conferi o áudio nos dois sentidos, o registro e os efeitos do teste controlado.</label><Button disabled={busy||!testConfirmed||!call.input_bytes||!call.output_bytes||!call.stream_ended} onClick={()=>void act('verify-test',{id,confirmed:true})}>Registrar validação do teste</Button>{Boolean(call.test_verified)&&<p>Teste validado pelo gerente.</p>}</div>}
      {state.user?.role==='manager'&&call.status==='unknown'&&<form onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);void act('reconcile',{id,sid:f.get('sid'),confirmed:f.get('confirmed')==='on'});}}><h3>Reconciliar com o provedor</h3><p>Confira telefone, origem e horário no painel da Twilio. Não solicite outra ligação.</p><label>SID da chamada<input name="sid" required pattern="CA[a-fA-F0-9]{32}"/></label><label className="voice-check"><input type="checkbox" name="confirmed" required/>Conferi que este registro corresponde à ligação.</label><Button type="submit" disabled={busy}>Consultar e reconciliar</Button></form>}
    </>}
  </Modal>;
}

export function VoicePanel({state,mode='calls'}:{state:State;mode?:'calls'|'returns'|'campaigns'}) {
  const authorized=can(state,'voice');
  const [start,setStart]=useState(''),[end,setEnd]=useState(''),[owner,setOwner]=useState(''),[campaign,setCampaign]=useState(''),[detail,setDetail]=useState<string|null>(null);
  const [manualKey,setManualKey]=useState('');
  const params=new URLSearchParams();
  if(start)params.set('start',start+'T00:00:00-03:00');
  if(end)params.set('end',end+'T23:59:59-03:00');
  if(owner)params.set('owner',owner);if(campaign)params.set('campaign',campaign);
  const {data,error,busy,refresh,action}=useVoice(authorized,'?'+params.toString());
  const title=mode==='calls'?'Ligações individuais':mode==='returns'?'Retornos de voz':'Campanhas de discagem';
  const tasks=data?.tasks.filter(t=>mode!=='returns'||t.priority>0)||[];
  const name=(id:number)=>state.leads.find(l=>l.id===id)?.name||'Contato #'+id;
  return <section className="voice-section"><Header level={mode==='calls'?1:2} title={title} description="Fila, resultados e revisão comercial. Horários de Brasília.">{mode==='calls'&&authorized&&<Button disabled={busy||!data?.readiness.version_id} onClick={()=>setManualKey(crypto.randomUUID().replaceAll('-',''))}>Registrar tentativa manual</Button>}<Button onClick={()=>void refresh()} disabled={busy||!authorized}><RefreshCw size={15}/>Atualizar</Button></Header>
    {!authorized?<p>O gerente precisa liberar a permissão de ligações para esta conta.</p>:<>
      {mode==='calls'&&<LuizaLive keyStatus={data?(data.configuration_status?.GF_VOICE_OPENAI_API_KEY??'ausente'):'verificando'} leads={state.leads}/>}
      {mode==='calls'&&state.luiza&&<LuizaConversations rows={state.luiza_recent??[]}/>}
      {error&&<p role="alert">{error}</p>}
      {data&&<>
        {!data.telephony_hold&&        <p className="voice-notice"><b>Telefonia: {data.telephony_hold?'desativada':states[data.readiness.state]}</b> · Origem: {data.readiness.from_number||'Não configurada'} · {policyText(data.readiness.policy)} · Brasília{!data.readiness.enabled&&' · A fila comercial aguarda ativação.'}</p>}
        <div className="voice-filters"><label>De<input type="date" value={start} onChange={e=>setStart(e.target.value)}/></label><label>Até<input type="date" value={end} onChange={e=>setEnd(e.target.value)}/></label>
          {state.user?.role==='manager'&&<label>Responsável<select value={owner} onChange={e=>setOwner(e.target.value)}><option value="">Toda a equipe</option>{state.team?.users.map(u=><option key={u.id} value={u.id}>{u.name}</option>)}</select></label>}
          <label>Lote<select value={campaign} onChange={e=>setCampaign(e.target.value)}><option value="">Todos os lotes</option>{data.campaigns.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        </div>
        {mode==='calls'&&<><div className="voice-metrics">{Object.entries(metricLabels).map(([key,label])=><div key={key}><b>{data.metrics[key]||0}</b><span>{label}</span></div>)}</div><p className="voice-caption">Testes excluídos. Atendimento do provedor não comprova conversa humana. Vendas são confirmações manuais do período, sem atribuição automática à ligação ou ao lote.</p></>}
        <section className="card work-pad"><h2>{mode==='returns'?'Retornos combinados':'Fila persistente'}</h2>
          {tasks.length?<div className="table-wrap"><table><thead><tr><th>Contato</th><th>Estado</th><th>Próxima tentativa</th><th>Ações</th></tr></thead><tbody>{tasks.map(t=><tr key={t.id}><td>{name(t.lead_id)}<small>{t.phone}</small></td><td>{states[t.status]||t.status}<small>{t.reason}</small></td><td>{voiceDate(t.due)}{t.priority>0&&<small>Retorno combinado</small>}</td><td>{['queued','leased','paused'].includes(t.status)&&<div className="gf-actions"><Button disabled={busy||(data.telephony_hold&&t.status==='paused')} onClick={()=>void action('task',{id:t.id,operation:t.status==='paused'?'resume':'pause'})}>{t.status==='paused'?'Retomar':'Pausar'}</Button><Button disabled={busy} onClick={()=>void action('task',{id:t.id,operation:'cancel'})}>Cancelar item</Button></div>}</td></tr>)}</tbody></table></div>:<Empty title="Nenhum item na fila" description="Selecione contatos na sua carteira e use Adicionar à discagem."/>}
        </section>
        {!data.telephony_hold&&<section className="card work-pad"><h2>Campanhas · Discador progressivo</h2>{data.telephony_hold&&<p>Telefonia bloqueada nesta entrega. Use Testar voz no navegador em Ligações individuais.</p>}<p>Uma chamada simultânea por instalação. A fila avança automaticamente após cada resultado técnico. Agenda e retorno por voz desativados.</p>{data.diagnostics&&<p>Capacidade: {data.diagnostics.capacity} · Ocupada: {data.diagnostics.occupied} · Livre: {data.diagnostics.available}. Conectividade externa: ainda não validada em telefonia real.</p>}{data.calls.filter(c=>c.active).map(c=><p key={c.id}><b>Chamada atual:</b> {name(c.lead_id)} · {states[c.status]||c.status} <Button onClick={()=>setDetail(c.id)}>Acompanhar chamada</Button></p>)}{data.campaigns.map(c=><div className="voice-campaign" key={c.id}><span><b>{c.name}</b> · {c.status==='completed'?'Concluída':states[c.status]||c.status}{c.is_test?' · Teste controlado':''}<small> · Tentativas no período: {c.attempts||0} · Humanos confirmados: {c.human_confirmed||0} · Na fila: {c.queue_counts?.queued||0} · Revisão: {c.queue_counts?.review||0}</small></span>{c.can_control!==false&&<div className="gf-actions">{['draft','paused'].includes(c.status)&&<Button disabled={busy||data.telephony_hold} onClick={()=>void action('campaign',{id:c.id,operation:'start'})}>{c.status==='draft'?'Iniciar campanha':'Retomar campanha'}</Button>}{c.status==='active'&&<Button disabled={busy} onClick={()=>void action('campaign',{id:c.id,operation:'pause'})}>Pausar campanha</Button>}{['draft','paused','active'].includes(c.status)&&<Button disabled={busy} onClick={()=>void action('campaign',{id:c.id,operation:'end'})}>Encerrar campanha</Button>}</div>}</div>)}<p>Pausar ou encerrar impede novas chamadas; uma ligação em andamento termina normalmente. Encerrá-la exige ação separada no detalhe. Campanhas comuns também dependem da ativação do gerente; campanhas de teste só aceitam a lista autorizada.</p></section>}
        {mode==='calls'&&<section className="card work-pad"><div className="voice-heading"><h2>Histórico de ligações</h2><Button disabled={!data.calls.length} onClick={()=>csv('grupo-franca-ligacoes.csv',['Contato','Data Brasília','Técnico','Comercial','Próxima ação','Teste'],data.calls.map(c=>[name(c.lead_id),voiceDate(c.created),states[c.status]||c.status,classifications[c.classification],nextActions[c.next_action]||'',c.is_test?'Sim':'Não']))}>Exportar histórico visível</Button></div>
          {data.calls.length?<div className="table-wrap"><table><thead><tr><th>Contato</th><th>Quando</th><th>Técnico</th><th>Avaliação sugerida</th><th><span className="sr-only">Ações</span></th></tr></thead><tbody>{data.calls.map(c=><tr key={c.id}><td>{name(c.lead_id)}{Boolean(c.is_test)&&<small>Teste controlado</small>}</td><td>{voiceDate(c.created)}</td><td>{states[c.status]||c.status}</td><td>{classifications[c.classification]}</td><td><Button onClick={()=>setDetail(c.id)}>Ver ligação</Button></td></tr>)}</tbody></table></div>:<Empty title="Nenhuma ligação registrada" description="As chamadas aparecerão aqui quando o gerente concluir o teste e ativar a operação."/>}
          {data.truncated&&<p>Há mais registros. Reduza o período para consultar os indicadores completos.</p>}
        </section>}
      </>}
    </>}
    {detail&&<CallDetail id={detail} state={state} close={()=>setDetail(null)} changed={()=>void refresh()}/>}
    {manualKey&&<Modal title="Registrar chamada realizada fora da plataforma" close={()=>setManualKey('')} busy={busy}>
      <p>Este registro conta para os limites por telefone e reserva de orçamento. Não inicia uma chamada nem declara atendimento confirmado pelo provedor.</p>
      {error&&<p role="alert">{error}</p>}
      <form onSubmit={async e=>{e.preventDefault();const f=new FormData(e.currentTarget);if(await action('manual',{key:manualKey,lead_id:Number(f.get('lead_id')),at:String(f.get('at'))+'-03:00',note:f.get('note')}))setManualKey('');}}>
        <label>Contato da sua carteira<select name="lead_id" required><option value="">Selecione</option>{state.leads.map(l=><option key={l.id} value={l.id}>{l.name||l.company}</option>)}</select></label>
        <label>Data e hora da tentativa em Brasília<input name="at" type="datetime-local" required/></label>
        <label>Relato do operador<textarea name="note" minLength={5} maxLength={1000} required/></label>
        <Button type="submit" disabled={busy}>Salvar tentativa realizada</Button>
      </form>
    </Modal>}
  </section>;
}

export function VoiceSettings({state}:{state:State}) {
  const {data,error,busy,action,refresh}=useVoice(state.user?.role==='manager');
  const [testLead,setTestLead]=useState(''),[testing,setTesting]=useState(false),[batching,setBatching]=useState(false),[testBatch,setTestBatch]=useState<string[]>([]);
  if(state.user?.role!=='manager')return null;
  if(!data)return <section className="card work-pad"><h2>Luiza</h2><p role={error?'alert':undefined}>{error||'Carregando configuração de voz…'}</p></section>;
  const ready=data.readiness,p=ready.policy;
  const content=data.version?.content;
  async function policySave(e:FormEvent<HTMLFormElement>){
    e.preventDefault();const f=new FormData(e.currentTarget);
    const next={...p};
    for(const key of ['daily_attempts','weekly_attempts','ring_seconds','max_seconds','daily_calls','retention_days','daily_budget_cents','reserve_per_call_cents','busy_retry_minutes','no_answer_retry_minutes'] as const)next[key]=Number(f.get(key));
    next.currency=String(f.get('currency'));next.budget_basis=String(f.get('budget_basis'));
    next.budget_valid_until=f.get('budget_valid_until')?String(f.get('budget_valid_until'))+'T23:59:59-03:00':'';
    next.concurrent_calls=1;next.exposure_verified=f.get('exposure_verified')==='on';next.auto_classify=false;
    next.weekdays=f.getAll('weekday').map(Number).sort();
    next.windows=[0,1].map(i=>['start','end'].map(k=>{const [h,m]=String(f.get(k+i)).split(':').map(Number);return h*60+m;}));
    await action('policy',next);
  }
  const hold=Boolean(data.telephony_hold);
  return <section className="voice-section">{hold?<section className="card work-pad"><h2>Ligações por telefone</h2><p>Desativadas. O assistente de voz funciona no navegador, com o roteiro abaixo.</p>{error&&<p role="alert">{error}</p>}</section>:<section className="card work-pad"><h2>Telefonia SDR · {states[ready.state]}</h2>
    {error&&<p role="alert">{error}</p>}
    <p>Teste no navegador: chave OpenAI {data.configuration_status?.GF_VOICE_OPENAI_API_KEY||'ausente'}. Telefonia: {data.telephony_hold?'desativada':'sujeita à configuração abaixo'}.</p>
    <p>Modelo: {ready.model} · Voz: {ready.voice} · Origem: {ready.from_number||'Não configurada'}. Gravação de áudio desativada.</p>
    {ready.missing?.length? <ul>{ready.missing.map(item=><li key={item}>{item}</li>)}</ul>:<p>Configuração pronta para {ready.test_verified?'ativação pelo gerente':'teste controlado'}.</p>}
    <div className="gf-actions"><Button disabled={busy||(data.telephony_hold&&!ready.enabled)||(!ready.enabled&&(!ready.test_verified||Boolean(ready.missing?.length)))} onClick={()=>void action('activation',{enabled:!ready.enabled})}>{ready.enabled?'Pausar operação':'Ativar operação'}</Button>{ready.state==='failed'&&<Button disabled={busy} onClick={()=>void action('clear-fault',{})}>Configuração corrigida; exigir novo teste</Button>}</div>
    <p className="voice-caption">A abertura do painel e o reinício do servidor não ativam a discagem. Alterar política ou roteiro pausa a operação e exige novo teste.</p>
    <details><summary>Configuração no servidor</summary><p>O teste no navegador usa GF_VOICE_OPENAI_API_KEY. A telefonia usa GF_VOICE_TWILIO_ACCOUNT_SID, GF_VOICE_TWILIO_AUTH_TOKEN, GF_VOICE_FROM e GF_VOICE_PUBLIC_URL e permanece desativada. Use GF_VOICE_MODEL e GF_VOICE_VOICE para modelo e voz. Chaves não são preenchidas neste painel.</p><p>A entrada telefônica usa um processo separado e um endereço HTTPS/WSS. Consulte deploy/TELEFONIA.md antes de configurar o proxy.</p></details>
  </section>}
  <section className="card work-pad"><h2>Roteiro e base aprovados</h2>{data.telephony_hold&&<p>O teste de navegador usa esta versão aprovada. Não exige configuração nem aprovação financeira de telefonia.</p>}<form key={data.version?.id||0} onSubmit={async e=>{e.preventDefault();const f=new FormData(e.currentTarget);await action('version',{approved:f.get('approved')==='on',content:{opening:f.get('opening'),knowledge:f.get('knowledge'),fit_terms:String(f.get('fit_terms')).split('\n').map(x=>x.trim()).filter(Boolean),exclusion_terms:String(f.get('exclusion_terms')).split('\n').map(x=>x.trim()).filter(Boolean)}});}}>
    <label>Abertura de voz<textarea name="opening" required maxLength={2000} rows={3} defaultValue={content?.opening||'Olá, posso falar com [primeiro nome]? Sou o assistente virtual do Grupo França. Entramos em contato para entender como sua empresa está trabalhando a aquisição de clientes. Você pode conversar por um instante?'}/></label>
    <label>Informações comerciais autorizadas<textarea name="knowledge" required minLength={30} maxLength={16000} rows={6} defaultValue={content?.knowledge||''}/></label>
    <div className="form-grid"><label>Critérios de compatibilidade, um por linha<textarea name="fit_terms" required rows={3} defaultValue={content?.fit_terms.join('\n')||''}/></label><label>Critérios concretos de exclusão, um por linha<textarea name="exclusion_terms" rows={3} defaultValue={content?.exclusion_terms.join('\n')||''}/></label></div>
    <label className="voice-check"><input type="checkbox" name="approved" required/>Aprovo esta base, o roteiro e os critérios para uma nova versão.</label><Button disabled={busy} type="submit">Salvar nova versão aprovada</Button>
  </form></section>
  {!hold&&<details className="card work-pad"><summary>Limites, orçamento e retenção</summary><form key={JSON.stringify(p)} onSubmit={e=>void policySave(e)}>
    <div className="form-grid">{([['daily_attempts','Tentativas por telefone ao dia',1,5],['weekly_attempts','Tentativas em sete dias',1,10],['ring_seconds','Toque máximo em segundos',15,60],['max_seconds','Conversa máxima em segundos',30,600],['daily_calls','Chamadas máximas ao dia',1,1000],['retention_days','Retenção do conteúdo em dias',1,365]] as const).map(([key,label,min,max])=><label key={key}>{label}<input type="number" name={key} defaultValue={p[key]} min={min} max={max} required/></label>)}</div>
    <div className="form-grid"><label>Capacidade simultânea<select value="1" onChange={()=>{}}><option value="1">1 chamada · progressivo</option></select></label><label>Intervalo ocupado (minutos)<input name="busy_retry_minutes" type="number" min={30} max={1440} required defaultValue={p.busy_retry_minutes??30}/></label><label>Intervalo mínimo sem atendimento (minutos)<input name="no_answer_retry_minutes" type="number" min={240} max={10080} required defaultValue={p.no_answer_retry_minutes??240}/></label></div><fieldset><legend>Dias permitidos</legend><div className="voice-days">{['Seg','Ter','Qua','Qui','Sex','Sáb','Dom'].map((day,i)=><label className="voice-check" key={day}><input type="checkbox" name="weekday" value={i} defaultChecked={p.weekdays.includes(i)}/>{day}</label>)}</div></fieldset>
    <div className="form-grid">{[0,1].map(i=><div key={i} className="voice-filters"><label>Início do período {i+1}<input type="time" name={'start'+i} defaultValue={timeText(p.windows[i]?.[0]??0)} required/></label><label>Fim do período {i+1}<input type="time" name={'end'+i} defaultValue={timeText(p.windows[i]?.[1]??0)} required/></label></div>)}</div>
    <div className="form-grid"><label>Moeda<select name="currency" defaultValue={p.currency}><option>BRL</option><option>USD</option></select></label><label>Teto diário, em centavos<input type="number" name="daily_budget_cents" min={0} max={10000000} required defaultValue={p.daily_budget_cents}/></label><label>Reserva por chamada, em centavos<input type="number" name="reserve_per_call_cents" min={0} max={10000000} required defaultValue={p.reserve_per_call_cents}/></label><label>Validade da verificação de custo<input type="date" name="budget_valid_until" required defaultValue={p.budget_valid_until.slice(0,10)}/></label></div>
    <label>Base verificável da exposição financeira<textarea name="budget_basis" required minLength={20} maxLength={2000} rows={3} defaultValue={p.budget_basis}/></label>
    <p>A reserva precisa cobrir o pior caso de telefonia, IA, impostos e câmbio durante a duração permitida. Ela permanece comprometida pelo dia inteiro. Sem base confiável ou limites verificáveis nos provedores, mantenha a operação desativada.</p>
    <label className="voice-check"><input type="checkbox" name="exposure_verified" defaultChecked={p.exposure_verified}/>Verifiquei a exposição e documentei a fonte, os limites e a validade. Entendo que uma estimativa não é garantia de cobrança exata.</label>
    <p>Classificação automática permanece desativada. O vendedor confirma as mudanças do funil.</p><Button type="submit" disabled={busy}>Salvar política e pausar operação</Button>
  </form></details>}
  {!hold&&<section className="card work-pad"><h2>Teste controlado</h2><p>Cadastre um contato de teste e inclua seu telefone em GF_VOICE_TEST_PHONES no servidor. A confirmação abaixo pode gerar custos.</p>
    <label>Contato controlado<select value={testLead} onChange={e=>setTestLead(e.target.value)}><option value="">Selecione o contato</option>{state.leads.map(l=><option key={l.id} value={l.id}>{l.name||l.company} · {l.contact}</option>)}</select></label>
    <Button disabled={busy||!testLead||Boolean(ready.missing?.length)} onClick={()=>{setBatching(false);setTesting(true);}}><Phone size={15}/>Revisar chamada de teste</Button>
    <label>Pequena fila após validar o primeiro teste<select multiple value={testBatch} disabled={!ready.test_verified} onChange={e=>setTestBatch(Array.from(e.target.selectedOptions,o=>o.value))}>{state.leads.map(l=><option key={l.id} value={l.id}>{l.name||l.company} · {l.contact}</option>)}</select></label><Button disabled={busy||!ready.test_verified||testBatch.length<2||testBatch.length>5||Boolean(ready.missing?.length)} onClick={()=>{setBatching(true);setTesting(true);}}>Revisar pequena fila de teste</Button><p>De dois a cinco contatos, todos na lista de telefones autorizados do servidor. Cada item gera no máximo uma tentativa de teste; nenhuma retentativa automática de teste.</p><p>Depois da ligação, abra Histórico → Ligações individuais, confira o registro e valide o teste nos detalhes.</p>
  </section>}
  {!hold&&testing&&<VoiceSelection ids={batching?testBatch.map(Number):[Number(testLead)]} isTest close={()=>setTesting(false)} done={()=>void refresh()}/>}
  </section>;
}
