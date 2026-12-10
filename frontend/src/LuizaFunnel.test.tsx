// @vitest-environment jsdom
import {afterEach,expect,it} from 'vitest';
import {cleanup,render,screen,within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {LuizaConversations,LuizaFunnel} from './LuizaFunnel';
import {MiniTable} from './components';
import type {Lead,State} from './types';

afterEach(cleanup);

const week={conversations:10,over_30s:6,seconds_total:3900,seconds_avg:390,contacts:5,qualified:4,temperatures:{frio:2,morno:1,quente:1}};
const stats={7:week,30:{...week,conversations:40},90:{...week,conversations:90}};

it('shows the cards, the staircase funnel, the rates and the temperature of qualified contacts',()=>{
  render(<LuizaFunnel stats={stats}/>);
  expect(screen.getByLabelText('Conversas').textContent).toContain('10');
  expect(screen.getByLabelText('Tempo total').textContent).toContain('1h 5m');
  expect(screen.getByLabelText('Duração média').textContent).toContain('6m 30s');
  expect(screen.getByLabelText('Contatos qualificados').textContent).toContain('4');
  const funnel=within(screen.getByLabelText('Funil de resultados'));
  expect(funnel.getByText('Conversas +30 s').parentElement?.textContent).toContain('6');
  expect(screen.getByLabelText('Taxa de conversa +30 s').textContent).toContain('60%');
  expect(screen.getByLabelText('Taxa de qualificação').textContent).toContain('80%');
  expect(screen.getByLabelText('Frio').textContent).toContain('2');
  expect(screen.getByLabelText('Quente').textContent).toContain('1');
});

it('switches the period and never divides by zero',async()=>{
  const empty={conversations:0,over_30s:0,seconds_total:0,seconds_avg:0,contacts:0,qualified:0,temperatures:{frio:0,morno:0,quente:0}};
  render(<LuizaFunnel stats={{7:empty,30:week,90:empty}}/>);
  expect(screen.getByLabelText('Taxa de qualificação').textContent).toContain('0%');
  expect(screen.getByText(/Nenhuma conversa neste período/i)).toBeTruthy();
  await userEvent.selectOptions(screen.getByLabelText('Período'),'30');
  expect(screen.getByLabelText('Conversas').textContent).toContain('10');
  expect(screen.queryByText(/Nenhuma conversa neste período/i)).toBeNull();
});

it('lists the recent conversations with contact, duration and temperature',()=>{
  const rows=[{cid:'a'.repeat(12),created:'2026-11-25T16:29:45',seconds:111,lead_id:1,name:'Ana',company:'Loja Ana',known:3,temperature:'morno'},
    {cid:'b'.repeat(12),created:'2026-11-25T16:22:51',seconds:38,lead_id:null,name:'',company:'',known:0,temperature:''}];
  render(<LuizaConversations rows={rows}/>);
  const lines=screen.getAllByRole('row').slice(1);
  expect(lines[0].textContent).toContain('Loja Ana');
  expect(lines[0].textContent).toContain('1m 51s');
  expect(lines[0].textContent).toContain('Morno');
  expect(lines[1].textContent).toContain('Sem contato');
  expect(lines[1].textContent).toContain('38s');
});

it('says so when there are no conversations yet',()=>{
  render(<LuizaConversations rows={[]}/>);
  expect(screen.getByText(/Nenhuma conversa registrada/i)).toBeTruthy();
});

it('shows the temperature next to the stage of a contact, and nothing for an unknown one',()=>{
  const lead=(id:number)=>({id,name:'C'+id,company:'Empresa '+id,phase:'opening',blocked:0,paused:0}) as unknown as Lead;
  const state={phases:{opening:'Abertura'},lead_temperature:{1:'quente'}} as unknown as State;
  render(<MiniTable leads={[lead(1),lead(2)]} state={state} open={()=>{}}/>);
  const rows=screen.getAllByRole('row').slice(1);
  expect(rows[0].textContent).toContain('Quente');
  expect(rows[1].textContent).not.toMatch(/Frio|Morno|Quente/);
});
