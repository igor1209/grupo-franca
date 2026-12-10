// @vitest-environment jsdom
import {afterEach,expect,it} from 'vitest';
import {render,screen,cleanup} from '@testing-library/react';
import {Empty} from './components';

afterEach(cleanup);

it('estado vazio mostra a ilustração, o título e a ação',()=>{
  const {container}=render(<Empty title="Nenhum contato" description="Cadastre o primeiro."><button>Novo</button></Empty>);
  expect(container.querySelector('svg.empty-art')).toBeTruthy();
  expect(screen.getByRole('heading',{name:'Nenhum contato'})).toBeTruthy();
  expect(screen.getByText('Cadastre o primeiro.')).toBeTruthy();
  expect(screen.getByRole('button',{name:'Novo'})).toBeTruthy();
});

import {Donut} from './components';

it('rosca soma o total no centro e desenha só as fatias com valor',()=>{
  const {container}=render(<Donut label="Contatos por etapa" parts={[{label:'Novos',value:3,color:'var(--tag-gray)'},{label:'Ganho',value:1,color:'var(--tag-green)'},{label:'Perdido',value:0,color:'var(--tag-red)'}]}/>);
  expect(screen.getByRole('img',{name:'Contatos por etapa: 4 no total'})).toBeTruthy();
  expect(container.querySelectorAll('circle.donut-slice')).toHaveLength(2);
  expect(screen.getByText('4')).toBeTruthy();
});
it('rosca vazia mostra só o anel e o zero',()=>{
  const {container}=render(<Donut label="Contatos por etapa" parts={[{label:'Novos',value:0,color:'var(--tag-gray)'}]}/>);
  expect(container.querySelectorAll('circle.donut-slice')).toHaveLength(0);
  expect(container.querySelector('circle.donut-track')).toBeTruthy();
  expect(container.querySelector('.donut-total')?.textContent).toBe('0');
});
