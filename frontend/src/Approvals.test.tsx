// @vitest-environment jsdom
import {beforeAll,afterEach,expect,it,vi} from 'vitest';
import {cleanup,render,screen,within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {Approvals} from './Approvals';
import type {Proposal,State} from './types';

beforeAll(()=>{HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','')};HTMLDialogElement.prototype.close=function(){this.removeAttribute('open')}});
afterEach(cleanup);

const base: Proposal = {
  id: 7, lead_id: 2, name: 'Contato Teste', company: 'Empresa Exemplo', agent: 'classificador', tipo: 'temperatura',
  valor_proposto: 'morno', valor_base: 'quente', valor_anterior: null, fatos_contados: 6,
  justificativa: 'Prazo "mais pra frente" e pedido de encerrar.', evidencias: [{campo: 'timing', trecho: 'mais pra frente'}],
  status: 'pendente', created: '2026-11-27T02:21:47', decided_at: null, motivo: '',
};

const stateWith = (proposals: Proposal[]) => ({proposals}) as unknown as State;

it('shows the proposal with evidence and lets the manager approve it', async () => {
  const act = vi.fn(async () => ({ok: true}));
  render(<Approvals state={stateWith([base])} act={act} busy={false} />);
  expect(screen.getByText('Empresa Exemplo')).toBeTruthy();
  expect(within(screen.getByLabelText('Evidências')).getByText(/mais pra frente/)).toBeTruthy();
  await userEvent.click(screen.getByRole('button', {name: 'Aprovar'}));
  expect(act).not.toHaveBeenCalled();
  expect(screen.getByText(/Mudar a temperatura oficial de Quente para Morno\?/)).toBeTruthy();
  await userEvent.click(screen.getByRole('button', {name: 'Aprovar temperatura'}));
  expect(act).toHaveBeenCalledWith({action: 'gf_proposal_approve', proposal: 7, motivo: ''});
  expect(await screen.findByText('Temperatura de Empresa Exemplo atualizada para Morno.')).toBeTruthy();
});

it('sends the reason when the manager rejects', async () => {
  const act = vi.fn(async () => ({ok: true}));
  render(<Approvals state={stateWith([base])} act={act} busy={false} />);
  await userEvent.type(screen.getByLabelText(/Motivo/), 'Não concordo com o prazo');
  await userEvent.click(screen.getByRole('button', {name: 'Rejeitar'}));
  expect(act).toHaveBeenCalledWith({action: 'gf_proposal_reject', proposal: 7, motivo: 'Não concordo com o prazo'});
});

it('hides the decision buttons once a proposal is decided', () => {
  render(<Approvals state={stateWith([{...base, status: 'rejeitada', decided_at: '2026-11-27T03:00:00', motivo: 'prazo'}])} act={vi.fn()} busy={false} />);
  expect(screen.queryByRole('button', {name: 'Aprovar'})).toBeNull();
  expect(screen.getByText('Rejeitada')).toBeTruthy();
});

it('disables actions while the server is busy', () => {
  render(<Approvals state={stateWith([base])} act={vi.fn()} busy={true} />);
  expect((screen.getByRole('button', {name: 'Aprovar'}) as HTMLButtonElement).disabled).toBe(true);
});

it('uses the singular for a single fact', () => {
  render(<Approvals state={stateWith([{...base, fatos_contados: 1}])} act={vi.fn()} busy={false} />);
  expect(screen.getByText(/· 1 fato ·/)).toBeTruthy();
});

it('shows an empty state with no proposals', () => {
  render(<Approvals state={stateWith([])} act={vi.fn()} busy={false} />);
  expect(screen.getByText('Nenhuma proposta')).toBeTruthy();
});

it('pendentes primeiro, decididas recolhidas, campo e agente legíveis', () => {
  render(<Approvals state={stateWith([{...base, id: 8, status: 'aprovada', decided_at: '2026-11-27T03:00:00'}, base])} act={vi.fn()} busy={false} />);
  const items = screen.getAllByRole('listitem').filter(li => li.classList.contains('approval-item'));
  expect(items[0].getAttribute('aria-label')).toBe('Proposta 7 de Empresa Exemplo');
  expect(items[1].closest('details')?.querySelector('summary')?.textContent).toBe('Decididas (1)');
  expect(items[0].textContent).toContain('Sugerido pela IA');
  expect(items[0].textContent).not.toContain('classificador');
  expect(items[0].textContent).toContain('Prazo:');
});
