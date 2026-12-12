// @vitest-environment jsdom
import {afterEach,expect,it,vi} from 'vitest';
import {cleanup,render,screen} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
vi.mock('./liveVoice',()=>({LiveVoiceSession:vi.fn(function(this:{start:()=>void;stop:()=>void}){this.start=vi.fn();this.stop=vi.fn();})}));
import {LuizaLive} from './LuizaLive';
import {LiveVoiceSession} from './liveVoice';

afterEach(()=>{cleanup();vi.restoreAllMocks();});

it('offers a single way to talk to Luiza and no legacy browser voice test',()=>{
  render(<LuizaLive keyStatus="configurada"/>);
  expect(screen.getAllByRole('button',{name:/conversa com a Luiza/i})).toHaveLength(2);
  expect(screen.queryByText(/Testar voz no navegador/i)).toBeNull();
  expect(screen.queryByRole('button',{name:/Iniciar teste de voz/i})).toBeNull();
  expect((screen.getByRole('button',{name:'Iniciar conversa com a Luiza'}) as HTMLButtonElement).disabled).toBe(false);
});

it('disables the conversation and explains why when the server key is missing',()=>{
  render(<LuizaLive keyStatus="ausente"/>);
  expect((screen.getByRole('button',{name:'Iniciar conversa com a Luiza'}) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText(/não está disponível no momento/)).toBeTruthy();
  expect(screen.queryByText(/chave|servidor|GPT-Live|WebRTC/i)).toBeNull();
});

it('lets the seller pick the contact Luiza will qualify, and starts without one by default',async()=>{
  const leads=[{id:3,name:'Ana',company:'Loja Ana'},{id:9,name:'Bruno',company:''}];
  render(<LuizaLive keyStatus="configurada" leads={leads}/>);
  const select=screen.getByLabelText(/Contato para a Luiza qualificar/i) as HTMLSelectElement;
  expect(select.value).toBe('');
  await userEvent.selectOptions(select,'9');
  await userEvent.click(screen.getByRole('button',{name:'Iniciar conversa com a Luiza'}));
  expect(vi.mocked(LiveVoiceSession).mock.calls[0][2]).toBe(9);
});

it('shows no contact choice when the page has no contacts',()=>{
  render(<LuizaLive keyStatus="configurada"/>);
  expect(screen.queryByLabelText(/Contato para a Luiza qualificar/i)).toBeNull();
});

it('does not claim the voice is unavailable while the server is still being checked',()=>{
  render(<LuizaLive keyStatus="verificando"/>);
  expect(screen.queryByText(/não está disponível/i)).toBeNull();
  expect((screen.getByRole('button',{name:'Iniciar conversa com a Luiza'}) as HTMLButtonElement).disabled).toBe(true);
});

it('explica por que o botão está desativado enquanto verifica a configuração',()=>{
  render(<LuizaLive keyStatus="verificando"/>);
  expect((screen.getByRole('button',{name:'Iniciar conversa com a Luiza'}) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText('Verificando configuração…')).toBeTruthy();
});

it('estado da conversa é anunciado, o cronômetro não',()=>{
 render(<LuizaLive keyStatus="configurada"/>);
 const timer=screen.getByText(/decorridos/);
 expect(timer.getAttribute('role')).toBe('timer');
 expect(timer.closest('[role=status]')).toBeNull();
});
