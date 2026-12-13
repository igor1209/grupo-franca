import {useCallback,useEffect,useState} from 'react';
import {IconClock as Clock,IconChartBar as ChartNoAxesColumnIncreasing,IconChartLine as ChartNoAxesCombined,IconLayoutKanban as LayoutGrid,IconUsers as Users,IconMessageCircle as MessageSquare,IconCalendar as CalendarDays,IconHistory as History,IconRobot as Bot,IconChartBar as BarChart3,IconChevronDown as ChevronDown,IconMenu2 as Menu,IconLogout as LogOut,IconKey as KeyRound,IconShieldCheck as ShieldCheck,IconRefresh as RefreshCw} from '@tabler/icons-react';
import type {Icon as TablerIcon} from '@tabler/icons-react';
import {Access} from './Access';
import {api,connect} from './api';
import {lock} from './secretNotes';
import {Avatar,Brand,Button,EmptyArt,Loading,Modal,Toast} from './components';
import {can,followupStatus,type State,type Lead,type Page,type Action,type Session} from './types';
import {Overview,SalesPipeline,Management} from './Workplace';
import {Contacts,ContactForm,Growth,Agenda,Integrations} from './Platform';
import {Approvals} from './Approvals';
import {LeadPanel} from './LeadPanel';
import {Cadences} from './Operations';
import {VoicePanel,VoiceSettings} from './Voice';
import {WhatsAppPage,CallsHistory,CadenceHistory,Returns,AgentSettings} from './Sections';

type Screen=Page|'whatsapp'|'history_calls'|'history_cadences'|'returns'|'approvals'|'integrations';
const menu:readonly [Screen,string,TablerIcon][]=[
  ['dashboard','Visão geral',ChartNoAxesColumnIncreasing],
  ['growth','Análise comercial',ChartNoAxesCombined],
  ['pipeline','Funil comercial',LayoutGrid],
  ['contacts','Contatos',Users],
  ['returns','Retornos',Clock],
  ['whatsapp','WhatsApp',MessageSquare],
  ['agenda','Agenda',CalendarDays],
];
const titles:Partial<Record<Screen,string>>={approvals:'Aprovações',history_calls:'Ligações individuais',history_cadences:'Histórico de cadências',returns:'Retornos',settings:'Agentes de IA',cadences:'Cadências',blocked:'Não contatar',integrations:'Integrações',team:'Equipe'};
export default function App(){
  const [session,setSession]=useState<Session|null>(null),[state,setState]=useState<State|null>(null);
  const [page,setPage]=useState<Screen>('dashboard'),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [sidebar,setSidebar]=useState(false),[historyOpen,setHistoryOpen]=useState(false),[settingsOpen,setSettingsOpen]=useState(false);
  const [selected,setSelected]=useState<number|null>(null),[form,setForm]=useState<'new'|'edit'|null>(null),[editing,setEditing]=useState<Lead|null>(null);
  const [password,setPassword]=useState(false),[passwordError,setPasswordError]=useState('');
  const [sessions,setSessions]=useState<{id:string;device:string;created:number;last_seen:number;expires:number;current:boolean}[]|null>(null);
  const [toast,setToast]=useState<{text:string;error:boolean}|null>(null),[expiredNotice,setExpiredNotice]=useState(false);
  const [confirmation,setConfirmation]=useState<{text:string;data:Record<string,unknown>;label?:string;done?:()=>void}|null>(null);
  const notify=useCallback((text:string,error=false)=>setToast({text,error}),[]);
  const closeToast=useCallback(()=>setToast(null),[]);
  const load=useCallback(async(background=false)=>{setState(await api<State>('/api/state',undefined,background));setError('');},[]);
  useEffect(()=>{
    document.documentElement.dataset.theme='dark';
    connect().then(async s=>{setSession(s);if(s.user&&!s.user.must_change){
      await load();
    }}).catch(e=>setError(e.message));
    const expired=()=>{setExpiredNotice(true);lock();setState(null);setSelected(null);setForm(null);setConfirmation(null);setPassword(false);connect().then(async s=>{setSession(s);if(s.user&&!s.user.must_change)await load();}).catch(e=>setError(e.message));};
    window.addEventListener('gf-session-expired',expired);
    return()=>window.removeEventListener('gf-session-expired',expired);
  },[load]);
  // Atualização automática: pausa com a aba escondida; após 2 falhas seguidas avisa que os dados podem estar velhos.
  const [offline,setOffline]=useState<{fails:number;since:Date}>({fails:0,since:new Date()});
  useEffect(()=>{if(!state?.user)return;const timer=setInterval(()=>{if(busy||document.hidden)return;
    load(true).then(()=>setOffline({fails:0,since:new Date()})).catch(()=>setOffline(o=>({...o,fails:o.fails+1})));},15000);return()=>clearInterval(timer);},[Boolean(state?.user),busy,load]);
  useEffect(()=>{if(!sidebar)return;const esc=(e:KeyboardEvent)=>{if(e.key==='Escape')setSidebar(false)};window.addEventListener('keydown',esc);return()=>window.removeEventListener('keydown',esc);},[sidebar]);
  useEffect(()=>{if(session&&!session.user)lock();},[session]);// saiu, encerrou a sessão ou trocou o autenticador: a nota confidencial volta a ficar trancada
  // Até 1180 px a ficha fica por cima da tela: o fundo fica inerte para o teclado não ir parar atrás dela.
  const [narrow,setNarrow]=useState(()=>window.matchMedia?.('(max-width: 1180px)').matches??false);
  useEffect(()=>{const media=window.matchMedia?.('(max-width: 1180px)');if(!media)return;const change=()=>setNarrow(media.matches);media.addEventListener('change',change);return()=>media.removeEventListener('change',change);},[]);
  const act:Action=async(data,ok)=>{
    setBusy(true);
    try{const result=await api<Record<string,unknown>>('/api/action',data);await load();if(ok)notify(ok);return result;}
    catch(e){notify(e instanceof Error?e.message:'Não foi possível concluir.',true);return null;}
    finally{setBusy(false);}
  };
  const ready=(s:Session)=>{setSession(s);if(s.user&&!s.user.must_change)void load().catch(e=>setError(e.message));};
  if(session&&(!session.user||session.user.must_change))return <>{expiredNotice&&!session.user&&<p className="session-notice" role="alert">Sua sessão expirou. Entre de novo.</p>}<Access session={session} onReady={s=>{setExpiredNotice(false);ready(s);}}/></>;
  if(!state)return <div className="startup"><Brand className="startup-logo"/>{error?<><EmptyArt/><p role="alert">{error}</p><Button onClick={()=>location.reload()}>Tentar novamente</Button></>:<Loading/>}</div>;
  const manager=state.user?.role==='manager';
  // Estado vem do servidor, que sempre inicia desligado; só o gerente liga em Integrações.
  const aiOn=Boolean((state as State&{commercial?:{connections?:{automation?:{enabled?:boolean}}}}).commercial?.connections?.automation?.enabled);
  const lead=state.leads.find(l=>l.id===selected);
  function navigate(next:Screen){
    if(!manager&&['settings','team','cadences','blocked','approvals'].includes(next))return;
    setPage(next);setSidebar(false);setSelected(null);
    if(['history_calls','history_cadences'].includes(next))setHistoryOpen(true);
    if(['settings','cadences','blocked','integrations'].includes(next))setSettingsOpen(true);
  }
  const legacyNavigate=(next:Page)=>navigate(next==='inbox'?'whatsapp':next==='history'?'history_calls':next);
  const open=(id:number)=>setSelected(id);
  const newContact=()=>{if(can(state,'create')){setEditing(null);setForm('new');}else notify('Cadastro não autorizado para este perfil.',true);};
  const edit=(l:Lead)=>{if(can(state,'edit')){setSelected(null);setEditing(l);setForm('edit');}else notify('Edição não autorizada para este perfil.',true);};
  const confirm=(text:string,data:Record<string,unknown>,options?:{label?:string;done?:()=>void})=>setConfirmation({text,data,...options});
  const activeHistory=['history_calls','history_cadences'].includes(page);
  const activeSettings=['settings','cadences','blocked','integrations'].includes(page);
  const pendingProposals=(state.proposals??[]).filter(p=>p.status==='pendente').length;
  const overdue=state.leads.filter(l=>followupStatus(l,state.now)==='overdue').length;
  const title=menu.find(([key])=>key===page)?.[1]||titles[page]||'Grupo França';
  document.title=title+' · Grupo França';
  return <div className={"app-shell"+(lead?" has-panel":"")}>
    <a className="skip-link" href="#conteudo">Pular para o conteúdo</a>
    {sidebar&&<button className="sidebar-scrim" aria-label="Fechar menu" onClick={()=>setSidebar(false)}/>}
    <aside className={'sidebar '+(sidebar?'mobile-open':'')}>
      <div className="brand"><Brand className="sidebar-logo"/></div>
      <nav aria-label="Menu principal">
        <span className="nav-label">Comercial</span>
        {menu.map(([key,label,Icon])=><button key={key} disabled={busy} className={page===key?'active':''} aria-current={page===key?'page':undefined} onClick={()=>navigate(key)}><Icon size={18} strokeWidth={1.65}/><span>{label}</span>{key==='returns'&&overdue>0&&<span className="nav-count" title="Retornos vencidos" aria-label={overdue+(overdue===1?' retorno vencido':' retornos vencidos')}>{overdue}</span>}</button>)}
        <div className="nav-group"><button className={activeHistory?'group-selected':''} aria-expanded={historyOpen} aria-controls="history-menu" onClick={()=>setHistoryOpen(v=>!v)}><History size={18}/><span>Histórico</span><ChevronDown size={14} className={historyOpen?'chevron-open':''}/></button>
          {historyOpen&&<div className="nav-submenu" id="history-menu">{([['history_calls','Ligações individuais'],['history_cadences','Cadências executadas']] as const).map(([key,label])=><button key={key} disabled={busy} className={page===key?'active':''} aria-current={page===key?'page':undefined} onClick={()=>navigate(key)}>{label}</button>)}</div>}
        </div>
        {manager&&<div className="nav-group"><button className={activeSettings?'group-selected':''} aria-expanded={settingsOpen} aria-controls="settings-menu" onClick={()=>setSettingsOpen(v=>!v)}><Bot size={18}/><span>Configuração</span><ChevronDown size={14} className={settingsOpen?'chevron-open':''}/></button>
          {settingsOpen&&<div className="nav-submenu" id="settings-menu">{([['settings','Agentes de IA'],['cadences','Cadências'],['blocked','Não contatar'],['integrations','Integrações']] as const).map(([key,label])=><button key={key} disabled={busy} className={page===key?'active':''} aria-current={page===key?'page':undefined} onClick={()=>navigate(key)}>{label}</button>)}</div>}
        </div>}
        {manager&&<span className="nav-label">Gestão</span>}
        {manager&&<button disabled={busy} className={page==='team'?'active':''} onClick={()=>navigate('team')}><BarChart3 size={18}/><span>Equipe</span></button>}
        {manager&&<button disabled={busy} className={page==='approvals'?'active':''} onClick={()=>navigate('approvals')}><ShieldCheck size={18}/><span>Aprovações</span>{pendingProposals>0&&<span className="nav-count" aria-label={pendingProposals+' pendentes'}>{pendingProposals}</span>}</button>}
      </nav>
      <div className="sidebar-footer"><div className="account"><Avatar name={state.user?.name||'Gerente'}/><div><b>{state.user?.name}</b><small>{manager?'Gerente':'Vendedor'}</small></div>
        <Button variant="icon" title="Alterar senha" onClick={()=>{setPasswordError('');setPassword(true);}}><KeyRound size={16}/></Button>
        <Button variant="icon" title="Sessões ativas" onClick={async()=>{try{const result=await api<{sessions:NonNullable<typeof sessions>}>('/api/auth/sessions',{});setSessions(result.sessions);}catch(e){notify(e instanceof Error?e.message:'Falha ao listar sessões.',true);}}}><ShieldCheck size={16}/></Button>
        <Button variant="icon" title="Sair" disabled={busy} onClick={async()=>{try{await api('/api/auth/logout',{});setState(null);setSelected(null);setSession(await connect());}catch(e){notify(e instanceof Error?e.message:'Falha ao sair.',true);}}}><LogOut size={16}/></Button>
      </div></div>
    </aside>
    <div className="main-shell" inert={Boolean(lead)&&narrow}><header className="topbar"><div className="breadcrumbs"><Button variant="icon menu-toggle" title="Abrir menu" aria-expanded={sidebar} onClick={()=>setSidebar(v=>!v)}><Menu size={20}/></Button><b>{title}</b>{offline.fails>=2&&<span role="status" className="status amber">Sem conexão · dados de {offline.since.toLocaleTimeString('pt-BR',{hour:'2-digit',minute:'2-digit'})}</span>}{<span role="status" className={'status '+(aiOn?'green':'neutral')}>{aiOn?'IA automática ligada':'IA automática desligada'}</span>}</div><Button variant="icon" title="Atualizar dados" disabled={busy} onClick={()=>void load().catch(e=>notify(e.message,true))}><RefreshCw size={16}/></Button></header>
      <main id="conteudo" tabIndex={-1} key={page} className={page==='settings'?'narrow':undefined}>
        {page==='dashboard'&&<Overview state={state} open={open} navigate={legacyNavigate} newContact={newContact}/>}
        {page==='growth'&&<Growth state={state} act={act} busy={busy}/>}
        {page==='pipeline'&&<SalesPipeline state={state} act={act} busy={busy} open={open} newContact={newContact}/>}
        {(page==='contacts'||(page==='blocked'&&manager))&&<Contacts state={state} act={act} busy={busy} open={open} edit={edit} newContact={newContact} blocked={page==='blocked'} notify={notify}/>}
        {page==='whatsapp'&&<WhatsAppPage state={state}/>}
        {page==='agenda'&&<Agenda state={state} act={act} busy={busy} open={open} confirm={confirm} notify={notify}/>}
        {page==='history_calls'&&<CallsHistory state={state}/>}
        {page==='history_cadences'&&<><CadenceHistory state={state} open={open}/>{!state.telephony_hold&&<VoicePanel state={state} mode="campaigns"/>}</>}
        {page==='returns'&&<><Returns state={state} open={open}/>{!state.telephony_hold&&<VoicePanel state={state} mode="returns"/>}</>}
        {page==='settings'&&manager&&<><AgentSettings state={state} act={act} busy={busy}/><VoiceSettings state={state}/>
        </>}
        {page==='integrations'&&manager&&<Integrations state={state} act={act} busy={busy} notify={notify}/>}
        {page==='cadences'&&manager&&<Cadences state={state} act={act} busy={busy} open={open} confirm={confirm}/>}
        {page==='team'&&manager&&<Management state={state} act={act} busy={busy}/>}
        {page==='approvals'&&manager&&<Approvals state={state} act={act} busy={busy}/>}
      </main>
    </div>
    {lead&&<LeadPanel lead={lead} state={state} manager={manager} act={act} busy={busy} edit={edit} close={()=>setSelected(null)} remove={l=>confirm(`Excluir ${l.name||l.company} de vez? Esta ação apaga o contato, o histórico, as conversas, as reuniões, os e-mails e as ligações dele e não pode ser desfeita. Eventos que já estão no Google Agenda e conversas no WhatsApp do aparelho não são apagados.`,{action:'gf_lead_delete',id:l.id,confirm:true},{label:'Excluir definitivamente',done:()=>{setSelected(null);notify('Contato excluído.');}})} block={l=>confirm(`Incluir ${l.name||l.company} em Não contatar? A IA para, a cadência e os rascunhos de e-mail dele são cancelados, e a plataforma não tem como desfazer.`,{action:'block',id:l.id},{label:'Não contatar',done:()=>notify('Contato incluído em Não contatar.')})}/>}
    {form&&<ContactForm state={state} lead={form==='edit'?editing:null} busy={busy} act={act} notify={notify} close={()=>setForm(null)} created={id=>{setForm(null);setSelected(id);}}/>}
    {confirmation&&<Modal title="Confirmar ação" description={confirmation.text} busy={busy} close={()=>setConfirmation(null)}><div className="modal-actions"><Button disabled={busy} onClick={()=>setConfirmation(null)}>Voltar</Button><Button variant={confirmation.label?'danger':'primary'} disabled={busy} onClick={async()=>{if(await act(confirmation.data)){const done=confirmation.done;setConfirmation(null);done?.();}}}>{confirmation.label||'Confirmar'}</Button></div></Modal>}
    {password&&<Modal title="Alterar senha" busy={busy} close={()=>setPassword(false)}><form onSubmit={async e=>{e.preventDefault();const values=Object.fromEntries(new FormData(e.currentTarget));if(values.password!==values.confirm){setPasswordError('As senhas precisam ser iguais.');return;}setBusy(true);try{await api('/api/auth/password',values);setPassword(false);notify('Senha alterada.');}catch(e){setPasswordError(e instanceof Error?e.message:'Falha ao alterar senha.');}finally{setBusy(false);}}}>{[['current_password','Senha atual'],['password','Nova senha'],['confirm','Confirmar nova senha']].map(([name,label])=><label key={name}>{label}<input name={name} type="password" required minLength={name==='current_password'?1:10} maxLength={128} autoComplete={name==='current_password'?'current-password':'new-password'}/></label>)}{passwordError&&<p role="alert">{passwordError}</p>}<div className="modal-actions"><Button type="submit" disabled={busy} variant="primary">Salvar senha</Button></div></form></Modal>}
    {sessions&&<Modal title="Sessões ativas" close={()=>setSessions(null)} busy={busy}><p>Encerre dispositivos que você não reconhece.</p>{sessions.map(s=><div className="gf-actions" key={s.id}><span>{s.device}{s.current?' · este dispositivo':''} · visto em {new Date(s.last_seen*1000).toLocaleString('pt-BR')}</span><Button disabled={busy} onClick={async()=>{setBusy(true);try{await api('/api/auth/revoke-session',{id:s.id});if(s.current){setSessions(null);setState(null);setSession(await connect());}else setSessions(v=>v?.filter(item=>item.id!==s.id)||null);}catch(e){notify(e instanceof Error?e.message:'Falha ao encerrar sessão.',true);}finally{setBusy(false);}}}>Encerrar</Button></div>)}
      {session?.mfa_enabled&&<section><h3>Autenticador da conta</h3>
            <p>Para trocar o dispositivo, confirme sua senha e um código atual. Suas sessões serão encerradas e você cadastrará o novo autenticador.</p>
            <form onSubmit={async e=>{e.preventDefault();setBusy(true);try{
              const values=Object.fromEntries(new FormData(e.currentTarget));
              await api('/api/auth/mfa-reset',values);setSessions(null);setState(null);setSession(await connect());
            }catch(e){notify(e instanceof Error?e.message:'Não foi possível trocar o autenticador.',true);}finally{setBusy(false);}}}>
              <label>Senha atual<input name="current_password" type="password" required autoComplete="current-password"/></label>
              <label>Código do autenticador ou de recuperação<input name="code" required autoComplete="one-time-code" maxLength={64}/></label>
              <Button type="submit" disabled={busy}>Trocar autenticador</Button>
            </form></section>}</Modal>}
    {toast&&<Toast toast={toast} close={closeToast}/>}
  </div>;
}
