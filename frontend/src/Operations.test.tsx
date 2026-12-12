// @vitest-environment jsdom
import {afterEach,expect,it,vi} from 'vitest';
import {cleanup,render,screen} from '@testing-library/react';
import {Cadences} from './Operations';
import type {State} from './types';
afterEach(cleanup);

const steps=JSON.stringify([{kind:'wait',hours:24,text:''},{kind:'task',hours:0,text:'Ligar'}]);
const state=(paused:number)=>({
  user:{id:1,role:'manager',name:'G',permissions:[]},now:'2030-01-01T10:00:00',phases:[],config:{},
  leads:[{id:1,name:'Ana',company:'Empresa A',blocked:0,paused,phase:'new',followup:''}],
  workspace:{cadences:[{id:1,name:'Cadência',steps,created:''}],runs:[{id:1,lead_id:1,cadence_id:1,step:0,due:'2030-01-02T10:00:00',status:'active'}],meta:{},history:[],usage:[]},
}) as unknown as State;

it('Concluir etapa desativado diz o motivo',()=>{
  render(<Cadences state={state(1)} act={vi.fn()} busy={false} open={vi.fn()} confirm={vi.fn()}/>);
  expect(screen.getByText('Contato pausado.')).toBeTruthy();
  cleanup();
  render(<Cadences state={state(0)} act={vi.fn()} busy={false} open={vi.fn()} confirm={vi.fn()}/>);
  expect(screen.getByText(/Disponível a partir de/)).toBeTruthy();
  expect(screen.getByText('Todos os contatos livres já estão em uma cadência.')).toBeTruthy();
});
