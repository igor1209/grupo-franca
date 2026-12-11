// @vitest-environment jsdom
import {afterEach,expect,it,vi} from 'vitest';

vi.mock('./api',()=>({api:vi.fn(async(path:string)=>
  path==='/api/voice-live/session'?{sdp:'v=0 answer',max_seconds:900}:{ok:true}),farewell:vi.fn()}));
import {api,farewell} from './api';
import {LiveVoiceSession} from './liveVoice';

afterEach(()=>{vi.unstubAllGlobals();vi.restoreAllMocks();});

function env(){
  const track={stop:vi.fn()};
  const stream={getTracks:()=>[track]};
  const channels:{onmessage:((e:{data:string})=>void)|null;close:ReturnType<typeof vi.fn>}[]=[];
  const pcs:FakePc[]=[];
  class FakePc{
    iceGatheringState='complete';connectionState='new';localDescription={sdp:'v=0 offer'};
    ontrack:unknown=null;onconnectionstatechange:(()=>void)|null=null;
    remote?:unknown;close=vi.fn();addTrack=vi.fn();
    addEventListener=vi.fn();removeEventListener=vi.fn();
    createDataChannel=vi.fn(()=>{const c={onmessage:null,close:vi.fn()};channels.push(c);return c;});
    createOffer=vi.fn(async()=>({type:'offer',sdp:'v=0 offer'}));
    setLocalDescription=vi.fn(async()=>{});
    setRemoteDescription=vi.fn(async(d:unknown)=>{this.remote=d;});
    constructor(){pcs.push(this);}
  }
  const getUserMedia=vi.fn(async()=>stream);
  vi.stubGlobal('RTCPeerConnection',FakePc);
  Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia},configurable:true});
  return {track,channels,pcs,getUserMedia};
}

it('sends the SDP offer to the local server only and applies the answer',async()=>{
  const e=env();const notices:string[]=[];
  const s=new LiveVoiceSession(n=>notices.push(n.status),()=>{});
  await s.start();
  expect(api).toHaveBeenCalledWith('/api/voice-live/session',{sdp:'v=0 offer'});
  expect(e.pcs[0].remote).toEqual({type:'answer',sdp:'v=0 answer'});
  expect(e.pcs[0].createDataChannel).toHaveBeenCalledWith('oai-events');
  expect(notices).toContain('Conversando com a Luiza');
  await s.stop();
  expect(e.track.stop).toHaveBeenCalled();
  expect(e.pcs[0].close).toHaveBeenCalled();
  expect(api).toHaveBeenCalledWith('/api/voice-live/stop',expect.objectContaining({latency_ms:[]}));
});

it('reports microphone refusal without opening a connection',async()=>{
  const e=env();
  e.getUserMedia.mockRejectedValueOnce(new Error('Permission denied'));
  const notices:string[]=[];let closed=0;
  await new LiveVoiceSession(n=>notices.push(n.status),()=>{closed++;}).start();
  expect(notices.at(-1)).toBe('Permission denied');
  expect(e.pcs.length).toBe(0);
  expect(closed).toBe(1);
});

it('ends the conversation on a provider error event and on server failure',async()=>{
  const e=env();const notices:string[]=[];let closed=0;
  const s=new LiveVoiceSession(n=>notices.push(n.status),()=>{closed++;});
  await s.start();
  e.channels[0].onmessage?.({data:JSON.stringify({type:'error'})});
  await vi.waitFor(()=>expect(closed).toBe(1));
  expect(notices.at(-1)).toMatch(/erro/);
  (api as unknown as ReturnType<typeof vi.fn>).mockRejectedValueOnce(new Error('Já existe um teste de voz em andamento.'));
  const e2=env();const n2:string[]=[];
  await new LiveVoiceSession(n=>n2.push(n.status),()=>{}).start();
  expect(n2.at(-1)).toMatch(/Já existe/);
  expect(e2.track.stop).toHaveBeenCalled();
});

import {SLOW_MS,STALL_MS} from './liveVoice';

it('answers a delegation request instead of leaving the model waiting, and logs only event types',async()=>{
  const e=env();
  (api as unknown as ReturnType<typeof vi.fn>).mockImplementation(async(path:string)=>
    path==='/api/voice-live/session'?{sdp:'v=0 answer',max_seconds:900,cid:'abcdef012345'}:{ok:true});
  const s=new LiveVoiceSession(()=>{},()=>{});
  await s.start();
  const send=vi.fn();
  (e.channels[0] as unknown as {send:unknown}).send=send;
  e.channels[0].onmessage?.({data:JSON.stringify({type:'session.delegation.created',delegation:{id:'d1'}})});
  expect(send).toHaveBeenCalledTimes(1);
  const sent=JSON.parse(send.mock.calls[0][0]);
  expect(sent.type).toBe('session.thinking.append');
  expect(sent.delegation_id).toBe('d1');
  e.channels[0].onmessage?.({data:JSON.stringify({type:'session.input_transcript.delta',delta:'segredo falado'})});
  await s.stop();
  const call=(api as unknown as ReturnType<typeof vi.fn>).mock.calls.find(c=>c[0]==='/api/voice-live/stop')!;
  expect(call[1].cid).toBe('abcdef012345');
  expect(call[1].answered_delegations).toBe(1);
  const types=call[1].events.map((x:[number,string])=>x[1]);
  expect(types).toContain('session.delegation.created');
  expect(JSON.stringify(call[1])).not.toContain('segredo');
});

it('flags a slow reply after SLOW_MS and stops the session at STALL_MS to avoid silent cost',async()=>{
  vi.useFakeTimers();
  const e=env();const notices:string[]=[];let closed=0;
  const s=new LiveVoiceSession(n=>notices.push(n.status),()=>{closed++;});
  await s.start();
  e.channels[0].onmessage?.({data:JSON.stringify({type:'session.input_transcript.delta',delta:'x'})});
  await vi.advanceTimersByTimeAsync(SLOW_MS+1500);
  expect(notices.some(n=>/demorando/.test(n))).toBe(true);
  expect(closed).toBe(0);
  await vi.advanceTimersByTimeAsync(STALL_MS);
  expect(closed).toBe(1);
  expect(notices.at(-1)).toMatch(/não respondeu/);
  vi.useRealTimers();
});

it('sends the selected contact with the offer, and nothing extra without one',async()=>{
  env();
  await new LiveVoiceSession(()=>{},()=>{},7).start();
  expect(api).toHaveBeenCalledWith('/api/voice-live/session',{sdp:'v=0 offer',lead_id:7});
  vi.mocked(api).mockClear();
  await new LiveVoiceSession(()=>{},()=>{}).start();
  expect(api).toHaveBeenCalledWith('/api/voice-live/session',{sdp:'v=0 offer'});
});

it('leaves delegations to the server when the server runs the tools',async()=>{
  const e=env();
  (api as unknown as ReturnType<typeof vi.fn>).mockImplementation(async(path:string)=>
    path==='/api/voice-live/session'?{sdp:'v=0 answer',max_seconds:900,cid:'abcdef012345',tools:true}:{ok:true});
  const s=new LiveVoiceSession(()=>{},()=>{},3);
  await s.start();
  const send=vi.fn();
  (e.channels[0] as unknown as {send:unknown}).send=send;
  e.channels[0].onmessage?.({data:JSON.stringify({type:'session.delegation.created',delegation:{id:'d1'}})});
  expect(send).not.toHaveBeenCalled();
  await s.stop();
});

it('measures the delay of every turn even when the reply transcript arrives before the audio is audible',async()=>{
  vi.useFakeTimers();
  try{
    const e=env();let loud=false;
    vi.stubGlobal('Audio',class{autoplay=false;srcObject:unknown=null;play=async()=>{};});
    vi.stubGlobal('AudioContext',class{
      createAnalyser(){return {fftSize:512,getByteTimeDomainData:(a:Uint8Array)=>a.fill(loud?230:128)};}
      createMediaStreamSource(){return {connect(){}};}
      close=async()=>{};
    });
    const s=new LiveVoiceSession(()=>{},()=>{});
    await s.start();
    (e.pcs[0].ontrack as (x:unknown)=>void)({streams:[{}]});
    const say=(type:string)=>e.channels[0].onmessage?.({data:JSON.stringify({type,delta:'x'})});
    for(let turn=0;turn<2;turn++){
      loud=false;
      say('session.input_transcript.delta');
      await vi.advanceTimersByTimeAsync(400);
      say('session.output_transcript.delta');   // text arrives first...
      await vi.advanceTimersByTimeAsync(400);
      loud=true;                                  // ...then the sound
      await vi.advanceTimersByTimeAsync(100);
      loud=false;
      await vi.advanceTimersByTimeAsync(200);
    }
    await s.stop();
    const stop=(api as unknown as ReturnType<typeof vi.fn>).mock.calls.filter(c=>c[0]==='/api/voice-live/stop').pop()!;
    expect(stop[1].latency_ms).toHaveLength(2);
    expect(stop[1].latency_ms[0]).toBeGreaterThanOrEqual(800);
  }finally{vi.useRealTimers();}
});

it('encerra no servidor a sessão que só abriu depois de o usuário clicar em Encerrar',async()=>{
  env();
  let answer:(v:unknown)=>void=()=>{};
  (api as unknown as ReturnType<typeof vi.fn>).mockImplementationOnce(()=>new Promise(r=>{answer=r;}));
  const s=new LiveVoiceSession(()=>{},()=>{});
  const starting=s.start();
  await vi.waitFor(()=>expect(api).toHaveBeenCalledWith('/api/voice-live/session',expect.anything()));
  await s.stop();
  answer({sdp:'v=0 answer',max_seconds:900,cid:'abcdef123456'});
  await starting;
  expect(api).toHaveBeenCalledWith('/api/voice-live/stop',{cid:'abcdef123456'});
});

it('mantém o aviso de áudio bloqueado até o usuário liberar',async()=>{
  const e=env();
  const play=vi.fn().mockRejectedValueOnce(new Error('NotAllowedError')).mockResolvedValue(undefined);
  vi.stubGlobal('Audio',class{autoplay=false;srcObject:unknown=null;play=play;});
  vi.useFakeTimers();
  const notices:{status:string;audioBlocked?:boolean}[]=[];
  const s=new LiveVoiceSession(n=>notices.push(n),()=>{});
  await s.start();
  (e.pcs[0].ontrack as (ev:unknown)=>void)({streams:[{}]});
  await vi.advanceTimersByTimeAsync(1100);
  expect(notices.at(-1)).toMatchObject({audioBlocked:true});
  await s.unlockAudio();
  await vi.advanceTimersByTimeAsync(1100);
  expect(notices.at(-1)?.audioBlocked).toBeFalsy();
  expect(play).toHaveBeenCalledTimes(2);
  vi.useRealTimers();
  await s.stop();
});

it('fechar a aba avisa o servidor (keepalive) para não segurar a Luiza até o prazo máximo',async()=>{
  const e=env();
  vi.mocked(api).mockImplementationOnce(async()=>({sdp:'v=0 answer',max_seconds:900,cid:'fedcba654321'}));
  const s=new LiveVoiceSession(()=>{},()=>{});
  await s.start();
  vi.mocked(api).mockClear();
  window.dispatchEvent(new Event('pagehide'));
  expect(farewell).toHaveBeenCalledWith('/api/voice-live/stop',expect.objectContaining({cid:'fedcba654321'}));
  expect(api).not.toHaveBeenCalledWith('/api/voice-live/stop',expect.anything());
  expect(e.pcs[0].close).toHaveBeenCalled();
  vi.mocked(farewell).mockClear();
  await s.stop();
  window.dispatchEvent(new Event('pagehide'));
  expect(farewell).not.toHaveBeenCalled();
});
