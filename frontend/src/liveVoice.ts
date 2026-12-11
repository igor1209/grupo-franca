import {api,farewell} from './api';

export type LiveNotice = {status:string;elapsed:number;heard?:string;latencyMs?:number;audioBlocked?:boolean};

const ICE_WAIT_MS = 3000;
const AUDIO_ON = 0.02;
/** After SLOW_MS without audible reply the delay is flagged; after STALL_MS the session is
 *  closed so a stuck model cannot keep billing in silence. Heuristic, tuned by test. */
export const SLOW_MS = 5000;
export const STALL_MS = 25000;
const AUDIO_BLOCKED = 'O navegador bloqueou o som da Luiza. Clique em "Liberar áudio".';
const DELEGATION_NOTE = 'Nenhuma consulta ao backend está disponível nesta versão. '
  + 'Responda agora, direto e em poucas palavras, com o que já sabe, sem prometer consulta ou registro.';

/** Luiza over GPT-Live/WebRTC. The browser only ever talks to this app's server:
 *  the SDP offer goes to /api/voice-live/session, which holds the OpenAI key. */
export class LiveVoiceSession {
  private pc?:RTCPeerConnection;
  private channel?:RTCDataChannel;
  private stream?:MediaStream;
  private audio?:HTMLAudioElement;
  private context?:AudioContext;
  private poll?:ReturnType<typeof setInterval>;
  private timer?:ReturnType<typeof setInterval>;
  private heard='';
  private lastInputAt:number|null=null;
  private speaking=false;
  private closed=false;
  private latencies:number[]=[];
  private started=0;
  private maxSeconds=900;
  private cid='';
  private events:[number,string][]=[];
  private answered=0;
  private slowFlagged=false;
  private serverTools=false;
  private replied=false;
  private audioBlocked=false;

  constructor(private notify:(n:LiveNotice)=>void,private onClosed:()=>void,private leadId?:number){}

  private say(status:string,extra:Partial<LiveNotice>={}){
    this.notify({status,elapsed:this.started?Math.round((Date.now()-this.started)/1000):0,...extra});
  }

  async start(){
    try{
      if(!navigator.mediaDevices?.getUserMedia||typeof RTCPeerConnection==='undefined')
        throw new Error('Este navegador não oferece microfone ou WebRTC.');
      this.say('Solicitando microfone');
      this.stream=await navigator.mediaDevices.getUserMedia({audio:{
        echoCancellation:true,noiseSuppression:true,autoGainControl:true}});
      const pc=this.pc=new RTCPeerConnection();
      this.channel=pc.createDataChannel('oai-events');
      this.channel.onmessage=event=>this.onEvent(event.data);
      pc.ontrack=event=>this.playRemote(event.streams[0]);
      pc.onconnectionstatechange=()=>{
        if(pc.connectionState==='failed'||pc.connectionState==='disconnected')
          void this.fail('A conexão de áudio caiu. Inicie a conversa novamente.');
      };
      this.stream.getTracks().forEach(track=>pc.addTrack(track,this.stream!));
      await pc.setLocalDescription(await pc.createOffer());
      await this.iceComplete(pc);
      this.say('Conectando à Luiza');
      const answer=await api<{sdp:string;max_seconds:number;cid?:string;tools?:boolean}>('/api/voice-live/session',{sdp:pc.localDescription?.sdp,...(this.leadId?{lead_id:this.leadId}:{})});
      this.cid=answer.cid||'';
      if(this.closed){
        // Encerrada enquanto a sessão abria: o stop() saiu sem o cid, então avisa agora (senão a OpenAI fica aberta).
        if(this.cid)await api('/api/voice-live/stop',{cid:this.cid}).catch(()=>undefined);
        return;
      }
      // Fechar a aba não roda o stop(): sem este aviso o servidor seguraria a Luiza até o prazo máximo.
      window.addEventListener('pagehide',this.leave);
      this.maxSeconds=answer.max_seconds||900;
      this.serverTools=Boolean(answer.tools);
      await pc.setRemoteDescription({type:'answer',sdp:answer.sdp});
      this.started=Date.now();
      this.mark('connected');
      this.timer=setInterval(()=>{
        if((Date.now()-this.started)/1000>=this.maxSeconds)void this.stop();
        else if(this.watchdog())return;
        else if(this.audioBlocked)this.say(AUDIO_BLOCKED,{audioBlocked:true});
        else this.say('Conversando com a Luiza',{heard:this.heard});
      },1000);
      this.say('Conversando com a Luiza');
    }catch(error){
      await this.fail(error instanceof Error?error.message:'Não foi possível iniciar a Luiza.');
    }
  }

  private mark(type:string){
    if(this.events.length<300)this.events.push([this.started?Date.now()-this.started:0,type]);
  }

  /** True when the session was stopped by the stall limit. */
  private watchdog(){
    if(this.lastInputAt===null||this.replied||this.speaking)return false;
    const waited=Date.now()-this.lastInputAt;
    if(waited>=STALL_MS){
      this.mark('stalled');
      void this.fail('A Luiza não respondeu a tempo; a conversa foi encerrada para evitar custo. Inicie novamente.');
      return true;
    }
    if(waited>=SLOW_MS&&!this.slowFlagged){
      this.slowFlagged=true;this.mark('slow_response');
      this.say('A Luiza está demorando para responder',{heard:this.heard});
    }
    return false;
  }

  private iceComplete(pc:RTCPeerConnection){
    return new Promise<void>(resolve=>{
      if(pc.iceGatheringState==='complete')return resolve();
      const done=()=>{if(pc.iceGatheringState==='complete'){pc.removeEventListener('icegatheringstatechange',done);resolve();}};
      pc.addEventListener('icegatheringstatechange',done);
      setTimeout(resolve,ICE_WAIT_MS);
    });
  }

  private playRemote(stream:MediaStream){
    const audio=this.audio=new Audio();
    audio.autoplay=true;audio.srcObject=stream;
    void audio.play().catch(()=>{this.audioBlocked=true;this.say(AUDIO_BLOCKED,{audioBlocked:true});});
    try{
      const context=this.context=new AudioContext();
      const analyser=context.createAnalyser();
      analyser.fftSize=512;
      context.createMediaStreamSource(stream).connect(analyser);
      const data=new Uint8Array(analyser.fftSize);
      this.poll=setInterval(()=>{
        analyser.getByteTimeDomainData(data);
        let peak=0;for(const v of data)peak=Math.max(peak,Math.abs(v-128)/128);
        const now=peak>AUDIO_ON;
        if(now&&!this.speaking&&this.lastInputAt!==null){
          // Approximate: last user transcript delta -> first audible reply sample.
          const ms=Math.round(Date.now()-this.lastInputAt);
          this.latencies.push(ms);this.lastInputAt=null;this.slowFlagged=false;this.mark('first_audio');
          this.say('Conversando com a Luiza',{heard:this.heard,latencyMs:ms});
        }
        this.speaking=now;
      },50);
    }catch{/* measurement is optional */}
  }

  private onEvent(raw:unknown){
    let event:{type?:string;delta?:string;delegation?:{id?:string}};
    try{event=JSON.parse(String(raw));}catch{return;}
    if(typeof event.type==='string'&&/^[a-z_]+(\.[a-z_]+){0,4}$/.test(event.type)&&event.type!=='session.input_transcript.delta'
      &&event.type!=='session.output_transcript.delta')this.mark(event.type);
    if(event.type==='session.input_transcript.delta'){
      this.heard=(this.heard+(event.delta||'')).slice(-300);
      if(this.lastInputAt===null)this.mark('input_speech');
      this.lastInputAt=Date.now();this.replied=false;
    }else if(event.type==='session.output_transcript.delta'){
      // The reply text can arrive before its sound: keep the instant of the user's last words until it is heard.
      this.heard='';this.replied=true;this.slowFlagged=false;
    }else if(event.type==='session.delegation.created'){
      // Without server tools nobody can run what the model asks, so answer truthfully and at once
      // instead of leaving it waiting (documented client delegation). With server tools the server answers.
      const id=event.delegation?.id;
      if(!this.serverTools&&id&&this.channel?.readyState!=='closed'){
        this.channel?.send(JSON.stringify({type:'session.thinking.append',delegation_id:id,content:DELEGATION_NOTE}));
        this.answered++;this.mark('delegation_answered');
      }
    }else if(event.type==='error'){
      void this.fail('A Luiza encontrou um erro e a conversa foi encerrada.');
    }else if(event.type==='session.closed'){
      void this.stop();
    }
  }

  /** O navegador bloqueou o som até um clique: chamado pelo botão "Liberar áudio". */
  async unlockAudio(){
    await this.audio?.play();
    this.audioBlocked=false;
    this.say('Conversando com a Luiza',{heard:this.heard});
  }

  private async fail(message:string){
    await this.stop(message);
  }

  private leave=()=>{void this.stop(undefined,true);};

  async stop(keep?:string,leaving=false){
    if(this.closed)return;
    this.closed=true;
    window.removeEventListener('pagehide',this.leave);
    clearInterval(this.timer);clearInterval(this.poll);
    this.channel?.close();this.pc?.close();
    this.stream?.getTracks().forEach(track=>track.stop());
    if(this.audio)this.audio.srcObject=null;
    void this.context?.close().catch(()=>undefined);
    const report={cid:this.cid,latency_ms:this.latencies,events:this.events,answered_delegations:this.answered};
    if(leaving)farewell('/api/voice-live/stop',report);
    else try{await api('/api/voice-live/stop',report);}catch{/* the server also expires the session */}
    this.say(keep||'Conversa encerrada');
    this.onClosed();
  }
}
