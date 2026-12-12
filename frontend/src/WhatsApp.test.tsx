// @vitest-environment jsdom
import {afterEach,beforeAll,expect,it,vi} from 'vitest';
import {cleanup,fireEvent,render,screen} from '@testing-library/react';
import {WhatsAppIntegration} from './WhatsApp';
import type {State} from './types';
beforeAll(()=>{HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','')};HTMLDialogElement.prototype.close=function(){this.removeAttribute('open')}});
afterEach(()=>{cleanup();vi.unstubAllGlobals()});

const templates={confirmation:'Olá',scheduling:'',qualification:'',return:''};
const connection={id:'c1',name:'Comercial',owner_id:1,owner_name:'G',status:'disconnected',number:'5511999999999',error:'',qr_expires:0,templates,sends:[]};
const state={user:{id:1,role:'manager',name:'G',permissions:['message']},leads:[{id:1,name:'Ana',company:'A',blocked:0}],team:{users:[{id:1,role:'manager'}],assignments:{}}} as unknown as State;

it('Revisar envio desativado diz o motivo e o estado aparece em texto',async()=>{
  vi.stubGlobal('fetch',vi.fn(async()=>new Response(JSON.stringify({connections:[connection],error:''}))));
  render(<WhatsAppIntegration state={state}/>);
  expect(await screen.findByText('+5511999999999 · Desconectado')).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Mensagens'}));
  expect(screen.getByText('Conecte o WhatsApp para enviar.')).toBeTruthy();
});
