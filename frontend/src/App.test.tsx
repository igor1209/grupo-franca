// @vitest-environment jsdom
import {afterEach,beforeAll,expect,it,vi} from 'vitest';
import {render,screen,cleanup,waitFor,fireEvent,within,act} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App from './App';
import type {State,Lead} from './types';
import {lock} from './secretNotes';

vi.mock('./secretNotes',async original=>{
 const real=await original<typeof import('./secretNotes')>();
 return {...real,lock:vi.fn(real.lock)};
});

beforeAll(()=>{
 HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','')};
 HTMLDialogElement.prototype.close=function(){this.removeAttribute('open')};
 HTMLElement.prototype.scrollIntoView=vi.fn();
});
afterEach(()=>{cleanup();vi.unstubAllGlobals();localStorage.clear()});
function setup(){
 const config={company:'Empresa Teste',owner:'nossa equipe',provider:'Regras (teste)',openai_model:'gpt-4.1-mini',local_model:'',local_url:'http://localhost:11434',daily_limit:40,start:9,end:18,outbound:'Olá',inbound:'Bem-vindo',question:'O que precisa?',invite:'Vamos conversar?',knowledge:'Base comercial'};
 const data:State={leads:[],meetings:[],phases:{opening:'Abordagem',need:'Entender relato',invite:'Convite',booked:'Reunião local',stopped:'Não contatar'},config,now:'2026-10-29T09:00:00',key_ready:false,workspace:{meta:{},history:[],cadences:[],runs:[],usage:[]}};
 data.user={id:1,name:'Gerente Teste',username:'admin',role:'manager',permissions:[],active:1,target:0,must_change:0,created:data.now};
 data.team={users:[data.user],assignments:{},stages:{},stage_labels:{new:'Novos',contacted:'Contatados',qualified:'Qualificados',meeting:'Reunião',proposal:'Proposta',won:'Ganho',lost:'Perdido'},permission_labels:{create:'Cadastrar contatos'}};
 const calls:Record<string,unknown>[]=[];
 vi.stubGlobal('fetch',vi.fn(async(path:string,options?:RequestInit)=>{
  let result:unknown=data;
  if(path==='/api/session')result={token:'test-token',setup_required:false,user:data.user};
  else if(path==='/api/action'){
   const body=JSON.parse(String(options?.body));calls.push(body);
   if(body.action==='gf_profile'){
    const lead:Lead={id:1,name:body.name,company:body.company,contact:body.contact,origin:body.origin,target:body.target,phase:'opening',need:'',notes:'',followup:'',paused:0,blocked:0,created:data.now,updated:data.now};data.leads.push(lead);result={id:1};
   }else if(body.action==='cadence_save'){data.workspace.cadences.push({id:1,name:body.name,steps:JSON.stringify(body.steps),created:data.now});result={ok:true}}
   else if(body.action==='team_management'){result={rows:[],audit:[],start:data.now,end:data.now}}
   else if(body.action==='gf_metrics'){result={counts:{},cohort:{},approached:0,daily:{},sources:[],failures:0}}
   else if(body.action==='config'){data.config={...config,...body};result={ok:true}}
   else result={ok:true};
  }else if(path==='/api/whatsapp')result={connections:[],error:''};
  else if(path.startsWith('/api/calendar?'))result={events:[],connected:false,error:''};
  else if(path.startsWith('/api/contact'))result={lead:data.leads[0],messages:[{id:1,lead_id:1,role:'assistant',text:'Olá, teste',created:data.now,provider:'Regras (teste)'}],summary:'Resumo comercial',meeting:null};
  return {ok:true,json:async()=>structuredClone(result)};
 }));
 return {data,calls};
}
it('opens current navigation pages without the removed internal chat',async()=>{
 setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 const nav=within(screen.getByRole('navigation',{name:'Menu principal'}));
 expect(nav.queryByRole('button',{name:'Conversas'})).toBeNull();
 expect(nav.getByText('Comercial')).toBeTruthy();
 for(const label of ['Análise comercial','Contatos','Retornos','WhatsApp','Funil comercial','Agenda','Equipe']){
  await userEvent.click(nav.getByRole('button',{name:label}));
  expect(await screen.findByRole('heading',{name:label})).toBeTruthy();
 }
 for(const [group,pages] of [
  ['Histórico',[['Ligações individuais','Ligações individuais'],['Cadências executadas','Histórico de cadências']]],
  ['Configuração',[['Agentes de IA','Agentes de IA'],['Cadências','Cadências'],['Não contatar','Não contatar'],['Integrações','Integrações']]],
 ] as const){
  await userEvent.click(nav.getByRole('button',{name:group}));
  expect(nav.getByRole('button',{name:group}).getAttribute('aria-expanded')).toBe('true');
  for(const [label,title] of pages){
   await userEvent.click(nav.getByRole('button',{name:label}));
   expect(await screen.findByRole('heading',{name:title})).toBeTruthy();
  }
 }
});
it('creates a contact and opens its record without an internal conversation',async()=>{
 const {calls}=setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 await userEvent.click(screen.getByRole('button',{name:'Novo contato'}));
 await userEvent.type(screen.getByLabelText('Nome',{exact:true}),'Ana');
 await userEvent.type(screen.getByLabelText('Empresa',{exact:true}),'Empresa Teste');
 await userEvent.type(screen.getByLabelText('Telefone / contato'),'11987654321');
 await userEvent.click(screen.getByRole('button',{name:'Salvar contato'}));
 await screen.findByRole('heading',{name:'Ana'});
 expect(calls.filter(c=>c.action==='gf_profile')).toEqual([expect.objectContaining({name:'Ana',company:'Empresa Teste',contact:'11987654321'})]);
 expect(screen.getByRole('button',{name:'Editar cadastro'})).toBeTruthy();
 expect(screen.getByRole('link',{name:'Abrir WhatsApp (abre em nova aba)'}).getAttribute('href')).toBe('https://wa.me/5511987654321');
 expect(screen.queryByRole('heading',{name:'Novo contato'})).toBeNull();
 expect(screen.queryByRole('textbox',{name:'Mensagem'})).toBeNull();
 expect(screen.queryByRole('button',{name:'Enviar mensagem'})).toBeNull();
 expect(calls.some(c=>c.action==='send')).toBe(false);
 expect(vi.mocked(fetch).mock.calls.some(([path])=>String(path).startsWith('/api/contact'))).toBe(false);
});
it('retains assistant settings across pages and uses a fixed dark theme',async()=>{
 const {calls}=setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 expect(document.documentElement.dataset.theme).toBe('dark');
 expect(screen.queryByRole('button',{name:'Ativar tema claro'})).toBeNull();
 const nav=within(screen.getByRole('navigation',{name:'Menu principal'}));
 await userEvent.click(nav.getByRole('button',{name:'Configuração'}));
 await userEvent.click(nav.getByRole('button',{name:'Agentes de IA'}));
 expect(screen.queryByLabelText('Motor de conversa')).toBeNull();
 fireEvent.change(screen.getByLabelText('Início do atendimento'),{target:{value:'8'}});
 await userEvent.click(screen.getByRole('button',{name:'Salvar assistente'}));
 await waitFor(()=>expect(calls.some(c=>c.action==='config'&&c.start==='8')).toBe(true));
 await userEvent.click(nav.getByRole('button',{name:'Visão geral'}));
 await userEvent.click(nav.getByRole('button',{name:'Agentes de IA'}));
 expect((screen.getByLabelText('Início do atendimento') as HTMLInputElement).value).toBe('8');
});
it('gerente baixa os dados de um contato em JSON (LGPD)',async()=>{
 const {calls}=setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 const create=vi.fn(()=>'blob:x');vi.stubGlobal('URL',Object.assign(URL,{createObjectURL:create,revokeObjectURL:vi.fn()}));
 const click=vi.spyOn(HTMLAnchorElement.prototype,'click').mockImplementation(()=>{});
 await userEvent.click(screen.getByRole('button',{name:'Novo contato'}));
 await userEvent.type(screen.getByLabelText('Nome',{exact:true}),'Ana');
 await userEvent.type(screen.getByLabelText('Telefone / contato'),'11987654321');
 await userEvent.click(screen.getByRole('button',{name:'Salvar contato'}));
 await screen.findByRole('heading',{name:'Ana'});
 await userEvent.click(screen.getByRole('button',{name:'Exportar dados'}));
 await waitFor(()=>expect(calls.filter(c=>c.action==='gf_lead_export')).toEqual([{action:'gf_lead_export',id:1}]));
 expect(create).toHaveBeenCalled();
 expect(click).toHaveBeenCalled();
 click.mockRestore();
});
it('exclui de vez um contato só depois da confirmação destrutiva',async()=>{
 const {calls}=setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 await userEvent.click(screen.getByRole('button',{name:'Novo contato'}));
 await userEvent.type(screen.getByLabelText('Nome',{exact:true}),'Ana');
 await userEvent.type(screen.getByLabelText('Telefone / contato'),'11987654321');
 await userEvent.click(screen.getByRole('button',{name:'Salvar contato'}));
 await screen.findByRole('heading',{name:'Ana'});
 await userEvent.click(screen.getByRole('button',{name:'Excluir contato'}));
 expect(await screen.findByText(/não pode ser desfeita/)).toBeTruthy();
 expect(screen.getByText(/Google Agenda/)).toBeTruthy();
 expect(calls.some(c=>c.action==='gf_lead_delete')).toBe(false);
 await userEvent.click(screen.getByRole('button',{name:'Voltar'}));
 expect(calls.some(c=>c.action==='gf_lead_delete')).toBe(false);
 await userEvent.click(screen.getByRole('button',{name:'Excluir contato'}));
 await userEvent.click(await screen.findByRole('button',{name:'Excluir definitivamente'}));
 await waitFor(()=>expect(calls.filter(c=>c.action==='gf_lead_delete')).toEqual([{action:'gf_lead_delete',id:1,confirm:true}]));
 await waitFor(()=>expect(screen.queryByRole('heading',{name:'Ana'})).toBeNull());
 expect(await screen.findByText('Contato excluído.')).toBeTruthy();
});
it('depois de reiniciar o painel (token novo) recarrega os dados em vez de ficar em "Carregando"',async()=>{
 setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 vi.mocked(fetch).mockClear();
 act(()=>{window.dispatchEvent(new Event('gf-session-expired'));});
 await waitFor(()=>expect(vi.mocked(fetch)).toHaveBeenCalledWith('/api/state',expect.anything()));
 expect(await screen.findByRole('heading',{name:'Visão geral'})).toBeTruthy();
});
it('atualização automática da tela avisa o servidor que não é uso (inatividade continua valendo)',async()=>{
 const timers=vi.spyOn(window,'setInterval');
 setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 await waitFor(()=>expect(timers.mock.calls.some(([,delay])=>delay===15000)).toBe(true));
 const poll=timers.mock.calls.filter(([,delay])=>delay===15000).at(-1)?.[0] as (()=>void)|undefined;
 timers.mockRestore();
 vi.mocked(fetch).mockClear();
 poll!();
 await waitFor(()=>expect(vi.mocked(fetch)).toHaveBeenCalledWith('/api/state',expect.objectContaining({headers:expect.objectContaining({'X-SDR-Background':'1'})})));
 await userEvent.click(screen.getByRole('button',{name:'Atualizar dados'}));
 const manual=vi.mocked(fetch).mock.calls.at(-1)?.[1] as RequestInit;
 expect(manual.headers).not.toHaveProperty('X-SDR-Background');
});
it('tranca a nota confidencial ao sair e quando a sessão expira',async()=>{
 const {data}=setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 vi.mocked(lock).mockClear();
 act(()=>{window.dispatchEvent(new Event('gf-session-expired'));});
 expect(lock).toHaveBeenCalled();
 await screen.findByRole('heading',{name:'Visão geral'});
 vi.mocked(lock).mockClear();
 data.user=undefined;
 await userEvent.click(screen.getByRole('button',{name:'Sair'}));
 await waitFor(()=>expect(lock).toHaveBeenCalled());
});
it('ficha do contato: Não contatar só depois da confirmação e Pausar IA neste contato',async()=>{
 const {calls}=setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 await userEvent.click(screen.getByRole('button',{name:'Novo contato'}));
 await userEvent.type(screen.getByLabelText('Nome',{exact:true}),'Ana');
 await userEvent.type(screen.getByLabelText('Telefone / contato'),'11987654321');
 await userEvent.click(screen.getByRole('button',{name:'Salvar contato'}));
 await screen.findByRole('heading',{name:'Ana'});
 await userEvent.click(screen.getByRole('button',{name:'Pausar IA neste contato'}));
 await waitFor(()=>expect(calls.filter(c=>c.action==='pause')).toEqual([{action:'pause',id:1}]));
 const panel=within(screen.getByRole('complementary',{name:'Ficha do contato'}));
 await userEvent.click(panel.getByRole('button',{name:'Não contatar'}));
 expect(await screen.findByText(/não tem como desfazer/)).toBeTruthy();
 expect(calls.some(c=>c.action==='block')).toBe(false);
 const dialog=within(screen.getByRole('dialog'));
 await userEvent.click(dialog.getByRole('button',{name:'Não contatar'}));
 await waitFor(()=>expect(calls.filter(c=>c.action==='block')).toEqual([{action:'block',id:1}]));
});
it('ficha do contato mostra o que a Luiza registrou na conversa',async()=>{
 const {data}=setup();
 data.luiza_info={1:{facts:[{field:'difficulty',value:'Pouca indicação',created:data.now}],notes:[{text:'Luiza (voz): lead frio (1 de 8 informações).',created:data.now}]}};
 render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 await userEvent.click(screen.getByRole('button',{name:'Novo contato'}));
 await userEvent.type(screen.getByLabelText('Nome',{exact:true}),'Ana');
 await userEvent.type(screen.getByLabelText('Telefone / contato'),'11987654321');
 await userEvent.click(screen.getByRole('button',{name:'Salvar contato'}));
 const panel=within(await screen.findByRole('complementary',{name:'Ficha do contato'}));
 expect(panel.getByRole('heading',{name:'Luiza (voz) IA'})).toBeTruthy();
 expect(panel.getByText('Inferido pela Luiza na ligação. Confirme com o cliente.')).toBeTruthy();
 expect(panel.getByText('Dificuldade')).toBeTruthy();
 expect(panel.getByText('Pouca indicação')).toBeTruthy();
 expect(panel.getByText(/lead frio/)).toBeTruthy();
});
it('não desliga a IA ao abrir e mostra o estado dela no topo',async()=>{
 const {data,calls}=setup();
 (data as unknown as {commercial:unknown}).commercial={connections:{automation:{enabled:true}}};
 render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 expect(calls.some(c=>c.action==='gf_automation')).toBe(false);
 expect(screen.getByText('IA automática ligada')).toBeTruthy();
});

it('navegação acessível: pular conteúdo, título da aba, item atual e menu móvel',async()=>{
 setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 expect(screen.getByRole('link',{name:'Pular para o conteúdo'}).getAttribute('href')).toBe('#conteudo');
 expect(document.title).toBe('Visão geral · Grupo França');
 const nav=within(screen.getByRole('navigation',{name:'Menu principal'}));
 expect(nav.getByRole('button',{name:'Visão geral'}).getAttribute('aria-current')).toBe('page');
 const toggle=screen.getByRole('button',{name:'Abrir menu'});
 expect(toggle.getAttribute('aria-expanded')).toBe('false');
 fireEvent.click(toggle);expect(toggle.getAttribute('aria-expanded')).toBe('true');
 fireEvent.keyDown(window,{key:'Escape'});expect(toggle.getAttribute('aria-expanded')).toBe('false');
});
it('não atualiza com a aba escondida e avisa quando perde a conexão',async()=>{
 vi.useFakeTimers({shouldAdvanceTime:true});
 try{
  setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
  const fetch=globalThis.fetch as unknown as ReturnType<typeof vi.fn>;
  Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});
  const before=fetch.mock.calls.length;
  await act(async()=>{vi.advanceTimersByTime(16000)});
  expect(fetch.mock.calls.length).toBe(before);
  Object.defineProperty(document,'hidden',{configurable:true,get:()=>false});
  fetch.mockImplementation(async()=>{throw new TypeError('offline')});
  await act(async()=>{vi.advanceTimersByTime(16000)});
  await act(async()=>{vi.advanceTimersByTime(16000)});
  expect(screen.getByText(/Sem conexão/)).toBeTruthy();
 }finally{vi.useRealTimers();Object.defineProperty(document,'hidden',{configurable:true,get:()=>false});}
});

it('explica quando a sessão expira',async()=>{
 const {data}=setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 data.user=undefined as unknown as typeof data.user;
 const fetch=globalThis.fetch as unknown as ReturnType<typeof vi.fn>;const real=fetch.getMockImplementation() as (p:string,o?:RequestInit)=>Promise<unknown>;
 fetch.mockImplementation(async(path:string,o?:RequestInit)=>path==='/api/session'?{ok:true,json:async()=>({token:'t',setup_required:false,user:null})}:real(path,o));
 await act(async()=>{window.dispatchEvent(new Event('gf-session-expired'))});
 expect(await screen.findByText('Sua sessão expirou. Entre de novo.')).toBeTruthy();
});

it('ficha do contato recebe o foco ao abrir',async()=>{
 setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 await userEvent.click(screen.getByRole('button',{name:'Novo contato'}));
 await userEvent.type(screen.getByLabelText('Nome',{exact:true}),'Ana');
 await userEvent.type(screen.getByLabelText('Telefone / contato'),'11987654321');
 await userEvent.click(screen.getByRole('button',{name:'Salvar contato'}));
 const panel=await screen.findByRole('complementary',{name:'Ficha do contato'});
 await waitFor(()=>expect(panel.contains(document.activeElement)).toBe(true));
});
it('em telas até 1180 px a ficha fica por cima e o fundo fica inerte',async()=>{
 vi.stubGlobal('matchMedia',(q:string)=>({matches:q==='(max-width: 1180px)',media:q,addEventListener(){},removeEventListener(){}}));
 setup();render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 await userEvent.click(screen.getByRole('button',{name:'Novo contato'}));
 await userEvent.type(screen.getByLabelText('Nome',{exact:true}),'Ana');
 await userEvent.type(screen.getByLabelText('Telefone / contato'),'11987654321');
 await userEvent.click(screen.getByRole('button',{name:'Salvar contato'}));
 await screen.findByRole('heading',{name:'Ana'});
 expect(document.querySelector('.main-shell')?.hasAttribute('inert')).toBe(true);
});
it('com telefonia desligada, Retornos não mostra a seção de voz nem consulta a API de voz; contador vencido tem rótulo',async()=>{
 const {data}=setup();
 (data as State&{telephony_hold?:boolean}).telephony_hold=true;
 data.leads.push({id:2,name:'Bia',company:'Loja',contact:'(81) 3333-4444',origin:'Outbound',target:'B2B',phase:'opening',need:'',notes:'',followup:'2026-10-28T09:00:00',paused:0,blocked:0,created:data.now,updated:data.now});
 render(<App/>);await screen.findByRole('heading',{name:'Visão geral'});
 expect(screen.getByLabelText('1 retorno vencido')).toBeTruthy();
 const nav=within(screen.getByRole('navigation',{name:'Menu principal'}));
 await userEvent.click(nav.getByRole('button',{name:/Retornos/}));
 expect(await screen.findByRole('heading',{name:'Retornos'})).toBeTruthy();
 expect(screen.queryByText(/Retornos de voz/)).toBeNull();
 const fetched=(globalThis.fetch as unknown as {mock:{calls:[string][]}}).mock.calls.map(c=>String(c[0]));
 expect(fetched.some(p=>p.startsWith('/api/voice'))).toBe(false);
});
