// @vitest-environment jsdom
import {afterEach,beforeAll,expect,it,vi} from 'vitest';
import {cleanup,fireEvent,render,screen,waitFor} from '@testing-library/react';
import {VoiceSelection,VoicePanel,VoiceSettings,voiceDate} from './Voice';
import {Contacts} from './Platform';
import type {State} from './types';

beforeAll(()=>{HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','')};HTMLDialogElement.prototype.close=function(){this.removeAttribute('open')};});
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
const policy={timezone:'America/Sao_Paulo',windows:[[540,720],[780,1080]],weekdays:[0,1,2,3,4],daily_attempts:2,weekly_attempts:4,ring_seconds:30,max_seconds:300,daily_calls:20,retention_days:90,daily_budget_cents:0,reserve_per_call_cents:0,currency:'BRL',budget_basis:'',budget_valid_until:'',exposure_verified:false,auto_classify:false};
const fixture=(manager=false,permissions=['voice'])=>({
  user:{id:1,name:'Ana',role:manager?'manager':'seller',permissions},
  leads:[{id:1,name:'Contato selecionado',company:'Empresa',contact:'11987654321',origin:'Outbound',target:'B2B',phase:'opening',blocked:0,paused:0,need:'',notes:'',followup:'',created:'2030-11-05T12:00:00Z',updated:'2030-11-05T12:00:00Z'}],
  meetings:[],phases:{opening:'Novos'},config:{},now:'2030-11-05T12:00:00Z',key_ready:false,
  workspace:{meta:{},history:[],cadences:[],runs:[],usage:[]},team:{users:[],stages:{'1':'new'},stage_labels:{new:'Novos',qualified:'Qualificados'},assignments:{'1':1},permission_labels:{}}
}) as unknown as State;
const snapshot={readiness:{state:'not_configured',missing:['Preencha as credenciais no servidor.'],test_verified:false,enabled:false,from_number:'',policy,version_id:null},tasks:[],calls:[],campaigns:[],metrics:{attempted:0},version:null,truncated:false};
const preview={preview_id:'selection',items:[{lead_id:1,name:'Contato selecionado',phone:'+5511987654321',owner:'Ana'}],rejected:[],policy,from_number:'+551130001000',version_id:1};

it('requires selection review and consent before enqueuing; does not call from render',async()=>{
  const fetch=vi.fn(async(path:string)=>new Response(JSON.stringify(path.endsWith('/preview')?preview:{ok:true})));
  vi.stubGlobal('fetch',fetch);
  const close=vi.fn();render(<VoiceSelection ids={[1]} close={close}/>);
  await screen.findByText(/Responsável: Ana/);
  const button=screen.getByRole('button',{name:'Confirmar inclusão na fila'}) as HTMLButtonElement;
  expect(button.disabled).toBe(true);
  expect(fetch.mock.calls.some(([path])=>path.endsWith('/enqueue'))).toBe(false);
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(button);
  await waitFor(()=>expect(close).toHaveBeenCalledOnce());
  expect(fetch.mock.calls.some(([path])=>path.endsWith('/enqueue'))).toBe(true);
});

it('keeps failed selections open and explains what happened',async()=>{
  vi.stubGlobal('fetch',vi.fn(async(path:string)=>new Response(JSON.stringify(path.endsWith('/preview')?preview:{error:'Carteira alterada. Revise novamente.'}),{status:path.endsWith('/preview')?200:409})));
  const close=vi.fn();render(<VoiceSelection ids={[1]} close={close}/>);
  await screen.findByText(/Responsável: Ana/);fireEvent.click(screen.getByRole('checkbox'));fireEvent.click(screen.getByRole('button',{name:'Confirmar inclusão na fila'}));
  expect(await screen.findByRole('alert')).toHaveProperty('textContent','Carteira alterada. Revise novamente.');
  expect(close).not.toHaveBeenCalled();
});

it('contacts remain unselected after import or initial rendering',async()=>{
  const fetch=vi.fn(async(_path:string)=>new Response(JSON.stringify(preview)));vi.stubGlobal('fetch',fetch);
  render(<Contacts state={fixture()} act={vi.fn()} busy={false} open={vi.fn()} edit={vi.fn()} newContact={vi.fn()}/>);
  expect((screen.getByRole('button',{name:'Adicionar à discagem (0)'}) as HTMLButtonElement).disabled).toBe(true);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText('Selecionar para discagem Contato selecionado'));
  fireEvent.click(screen.getByRole('button',{name:'Adicionar à discagem (1)'}));
  await screen.findByRole('heading',{name:'Revisar discagem'});
  await waitFor(()=>expect(fetch).toHaveBeenCalledOnce());
  expect(fetch.mock.calls[0][0]).toBe('/api/voice/preview');
});

it('permission denial hides both selection and voice configuration',()=>{
  const fetch=vi.fn();vi.stubGlobal('fetch',fetch);
  render(<><VoicePanel state={fixture(false,[])}/><VoiceSettings state={fixture(false,[])}/></>);
  expect(screen.getByText(/liberar a permissão de ligações/)).toBeTruthy();
  expect(screen.queryByRole('button',{name:'Ativar operação'})).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});

it('missing configuration never appears connected or active and cannot activate',async()=>{
  const fetch=vi.fn(async()=>new Response(JSON.stringify(snapshot)));vi.stubGlobal('fetch',fetch);
  render(<VoiceSettings state={fixture(true)}/>);
  await screen.findByRole('heading',{name:'Telefonia SDR · Não configurado'});
  expect((screen.getByRole('button',{name:'Ativar operação'}) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole('button',{name:'Revisar chamada de teste'}) as HTMLButtonElement).disabled).toBe(true);
  expect(fetch.mock.calls.length).toBe(1);
  expect(screen.queryByLabelText('Chave da IA')).toBeNull();
});

it('queue controls target only the selected pending item and do not imply hangup',async()=>{
  const tasks=[{id:'task1',campaign_id:'campaign',lead_id:1,owner_id:1,phone:'+5511987654321',status:'queued',due:'2030-11-05T12:00:00Z',priority:1,reason:''}];
  const fetch=vi.fn(async(path:string)=>new Response(JSON.stringify(path.startsWith('/api/voice?')?{...snapshot,tasks}:{ok:true})));vi.stubGlobal('fetch',fetch);
  render(<VoicePanel state={fixture()}/>);
  fireEvent.click(await screen.findByRole('button',{name:'Cancelar item'}));
  await waitFor(()=>expect(fetch.mock.calls.some(([path])=>path==='/api/voice/task')).toBe(true));
  expect(fetch.mock.calls.some(([path])=>path==='/api/voice/end-call')).toBe(false);
});

it('formats voice times in São Paulo independently of the browser timezone',()=>{
  expect(voiceDate('2030-11-05T12:00:00Z')).toContain('09:00');
});

it('campaign remains draft until explicit start and exposes pause after starting',async()=>{
  let status='draft';
  const fetch=vi.fn(async(path:string,init?:RequestInit)=>{
    if(path==='/api/voice/campaign')status=JSON.parse(String(init?.body)).operation==='start'?'active':'paused';
    return new Response(JSON.stringify(path.startsWith('/api/voice?')?{...snapshot,campaigns:[{id:'c1',name:'Campanha selecionada',status,is_test:0,can_control:true}]}:{ok:true}));
  });
  vi.stubGlobal('fetch',fetch);render(<VoicePanel state={fixture()} mode="campaigns"/>);
  const start=await screen.findByRole('button',{name:'Iniciar campanha'});
  expect(fetch.mock.calls.some(([p])=>p==='/api/voice/campaign')).toBe(false);
  fireEvent.click(start);
  fireEvent.click(await screen.findByRole('button',{name:'Pausar campanha'}));
  await screen.findByRole('button',{name:'Retomar campanha'});
  const operations=fetch.mock.calls.filter(([p])=>p==='/api/voice/campaign').map(([,init])=>JSON.parse(String(init?.body)));
  expect(operations).toEqual([{id:'c1',operation:'start'},{id:'c1',operation:'pause'}]);
  expect(fetch.mock.calls.some(([p])=>p==='/api/voice/end-call')).toBe(false);
});

it('com a telefonia desativada mostra só o status e o roteiro, sem instruções de servidor',async()=>{
  const held={...snapshot,telephony_hold:true,configuration_status:{GF_VOICE_OPENAI_API_KEY:'configurada'},readiness:{...snapshot.readiness,missing:['Preencha GF_VOICE_TWILIO_ACCOUNT_SID no servidor.']}};
  vi.stubGlobal('fetch',vi.fn(async()=>new Response(JSON.stringify(held))));
  render(<VoiceSettings state={fixture(true)}/>);
  await screen.findByRole('heading',{name:'Ligações por telefone'});
  expect(screen.getByRole('heading',{name:'Roteiro e base aprovados'})).toBeTruthy();
  expect(screen.queryByText(/GF_VOICE/)).toBeNull();
  expect(screen.queryByText(/Preencha/)).toBeNull();
  expect(screen.queryByRole('heading',{name:'Teste controlado'})).toBeNull();
  expect(screen.queryByText('Limites, orçamento e retenção')).toBeNull();
  expect(screen.queryByRole('button',{name:'Ativar operação'})).toBeNull();
});

it('com a telefonia desligada esconde discador e botão de discagem',async()=>{
  const held={...snapshot,telephony_hold:true};
  vi.stubGlobal('fetch',vi.fn(async()=>new Response(JSON.stringify(held))));
  render(<VoicePanel state={fixture()} mode="campaigns"/>);
  await screen.findByRole('heading',{name:/Fila persistente|Retornos combinados/});
  expect(screen.queryByRole('heading',{name:'Campanhas · Discador progressivo'})).toBeNull();
  expect(screen.queryByText(/Telefonia: desativada/)).toBeNull();
  cleanup();
  render(<Contacts state={{...fixture(),telephony_hold:true}} act={vi.fn()} busy={false} open={vi.fn()} edit={vi.fn()} newContact={vi.fn()}/>);
  expect(screen.queryByRole('button',{name:/Adicionar à discagem/})).toBeNull();
});
