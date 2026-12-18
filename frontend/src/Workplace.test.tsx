// @vitest-environment jsdom
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import {
  within,
  render,
  screen,
  fireEvent,
  waitFor,
  cleanup,
} from "@testing-library/react";
import { SalesPipeline, Management, Overview, stages as stageLabels } from "./Workplace";
import { Access } from "./Access";
import type { State, User } from "./types";
beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute("open", "");
  };
  HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open");
  };
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function fixture() {
  const user: User = {
    id: 1,
    name: "Gerente Teste",
    username: "admin",
    role: "manager",
    active: 1,
    permissions: ["create", "move", "message"],
    target: 0,
    must_change: 0,
    created: "2030-11-01",
  };
  return {
    user,
    now: "2030-11-01T09:00:00",
    config: { provider: "França IA" },
    leads: [
      {
        id: 8,
        name: "Ana",
        company: "Empresa",
        contact: "ana@example.test",
        phase: "opening",
        blocked: 0,
        paused: 0,
        created: "2030-11-01",
        updated: "2030-11-01",
        need: "",
        notes: "",
        followup: "",
        origin: "Outbound",
        target: "B2B",
      },
    ],
    meetings: [],
    workspace: { meta: {}, history: [], runs: [], cadences: [], usage: [] },
    team: {
      users: [user],
      assignments: { "8": 1 },
      stages: { "8": "new" },
      stage_labels: {
        new: "Novos",
        contacted: "Contatados",
        qualified: "Qualificados",
        meeting: "Reunião",
        proposal: "Proposta",
        won: "Ganho",
        lost: "Perdido",
      },
      permission_labels: {
        move: "Mover oportunidades",
        create: "Cadastrar contatos",
        cadence: "Executar cadências",
      },
    },
    commercial: {
      mail: [
        {
          id: "draft1",
          lead_id: 8,
          direction: "out",
          recipient: "ana@example.test",
          subject: "Contato",
          body: "Olá Ana",
          status: "draft",
          created: "2030-11-01",
          error: "",
        },
      ],
    },
  } as unknown as State;
}
it("moves a card using the accessible stage selector and preserves booking separation", async () => {
  const state = fixture(),
    act = vi.fn(async () => ({ ok: true }));
  render(
    <SalesPipeline
      state={state}
      act={act}
      busy={false}
      open={vi.fn()}
      newContact={vi.fn()}
    />,
  );
  fireEvent.change(screen.getByLabelText("Mover Ana"), {
    target: { value: "meeting" },
  });
  await waitFor(() =>
    expect(act).toHaveBeenCalledWith({
      action: "team_move",
      id: 8,
      stage: "meeting",
    }),
  );
  expect(act.mock.calls).toHaveLength(1);
});
it("moves a card by dragging it to a different column", async () => {
  const state = fixture(),
    act = vi.fn(async () => ({ ok: true }));
  const { container } = render(
    <SalesPipeline
      state={state}
      act={act}
      busy={false}
      open={vi.fn()}
      newContact={vi.fn()}
    />,
  );
  const card = container.querySelector(".sales-lead")!,
    column = container.querySelectorAll(".sales-column")[2];
  const transfer = { setData: vi.fn(), effectAllowed: "", dropEffect: "" };
  fireEvent.dragStart(card, { dataTransfer: transfer });
  fireEvent.dragOver(column, { dataTransfer: transfer });
  fireEvent.drop(column, { dataTransfer: transfer });
  await waitFor(() =>
    expect(act).toHaveBeenCalledWith({
      action: "team_move",
      id: 8,
      stage: "qualified",
    }),
  );
});
it("disables movement for a blocked lead or a seller without permission", () => {
  const state = fixture();
  state.user = { ...state.user!, role: "seller", permissions: [] };
  const act = vi.fn();
  const { container } = render(
    <SalesPipeline
      state={state}
      act={act}
      busy={false}
      open={vi.fn()}
      newContact={vi.fn()}
    />,
  );
  expect(
    (screen.getByLabelText("Mover Ana") as HTMLSelectElement).disabled,
  ).toBe(true);
  expect(
    container.querySelector(".sales-lead")?.getAttribute("draggable"),
  ).toBe("false");
});
it("only creates employee accounts from the manager form", async () => {
  const state = fixture(),
    act = vi.fn(async () => ({ ok: true }));
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => ({
      ok: true,
      json: async () => ({ rows: [], audit: [] }),
    })),
  );
  render(<Management state={state} act={act} busy={false} />);
  fireEvent.click(screen.getByRole("button", { name: "Usuários" }));
  fireEvent.click(screen.getByRole("button", { name: "Novo funcionário" }));
  expect(screen.getByLabelText("Cadastrar contatos")).toBeTruthy();
  expect(screen.queryByLabelText("Executar cadências")).toBeNull();
  fireEvent.change(screen.getByLabelText("Nome", { exact: true }), {
    target: { value: "Bia" },
  });
  fireEvent.change(screen.getByLabelText("Usuário", { exact: true }), {
    target: { value: "bia" },
  });
  fireEvent.change(screen.getByLabelText("Senha temporária"), {
    target: { value: "Temporary.Password" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Salvar" }));
  await waitFor(() =>
    expect(act).toHaveBeenCalledWith({
      action: "team_user_create",
      name: "Bia",
      username: "bia",
      password: "Temporary.Password",
      permissions: ["move", "create"],
    }),
  );
  expect(screen.queryByLabelText("Função")).toBeNull();
});
it("requires matching first-manager passwords before submitting setup", async () => {
  const ready = vi.fn();
  vi.stubGlobal("fetch", vi.fn());
  render(
    <Access
      session={{ token: "test", setup_required: true, user: null }}
      onReady={ready}
    />,
  );
  fireEvent.change(screen.getByLabelText("Nova senha"), {
    target: { value: "First.Password.2030" },
  });
  fireEvent.change(screen.getByLabelText(/Confirmar senha/), {
    target: { value: "Other.Password.2030" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Criar meu acesso" }));
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(fetch).not.toHaveBeenCalled();
  expect(ready).not.toHaveBeenCalled();
});
it("mostra o selo de temperatura no cartão do funil", () => {
  const state = { ...fixture(), lead_temperature: { 8: "quente" } } as unknown as State;
  render(<SalesPipeline state={state} act={vi.fn()} busy={false} open={vi.fn()} newContact={vi.fn()} />);
  expect(screen.getByText("Quente")).toBeTruthy();
});
it("cria contato direto pela coluna Novos do funil", () => {
  const newContact = vi.fn();
  render(<SalesPipeline state={fixture()} act={vi.fn()} busy={false} open={vi.fn()} newContact={newContact} />);
  fireEvent.click(screen.getByRole("button", { name: "Novo" }));
  expect(newContact).toHaveBeenCalledOnce();
});

it("warns the manager about recent access failures", () => {
  const state = {
    ...fixture(),
    security_alerts: { hours: 24, total: 4, last: "2030-11-01T08:30:00+00:00", counts: { login: 3, mfa: 1 } },
  } as State;
  const { unmount } = render(<Overview state={state} open={() => {}} navigate={() => {}} newContact={() => {}} />);
  const alert = screen.getByRole("alert");
  expect(alert.textContent).toContain("4 tentativas de acesso falharam nas últimas 24 h");
  expect(alert.textContent).toContain("3 senhas erradas");
  expect(alert.textContent).toContain("1 código do autenticador errado");
  unmount();
  render(<Overview state={fixture()} open={() => {}} navigate={() => {}} newContact={() => {}} />);
  expect(screen.queryByRole("alert")).toBeNull();
});
it("filtra as atividades por pessoa e exporta em CSV", async () => {
  const state = fixture();
  const audit = [
    { id: 2, created: "2030-11-01T10:00:00", action: "gf_lead_export", lead_id: 8, actor: "Gerente Teste", contact: "Ana", detail: "{}" },
    { id: 1, created: "2030-11-01T09:00:00", action: "notes", lead_id: 8, actor: "Bia", contact: "Ana", detail: "{}" },
  ];
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ rows: [], audit }) })));
  render(<Management state={state} act={vi.fn()} busy={false} />);
  fireEvent.click(screen.getByRole("button", { name: "Atividades" }));
  expect(await screen.findByText("Exportou dados do contato (LGPD)")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Pessoa"), { target: { value: "Bia" } });
  expect(screen.queryByText("Exportou dados do contato (LGPD)")).toBeNull();
  expect(screen.getByText("Salvou acompanhamento")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Exportar atividades CSV" })).toBeTruthy();
});
it("avisa quantos contatos ficam na carteira de quem vai ser desativado", async () => {
  const state = fixture();
  const bia = { ...state.user!, id: 2, name: "Bia", username: "bia", role: "seller" as const };
  state.team!.users.push(bia);
  state.team!.assignments = { "8": 2, "9": 2 };
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ rows: [], audit: [] }) })));
  render(<Management state={state} act={vi.fn()} busy={false} />);
  fireEvent.click(screen.getByRole("button", { name: "Usuários" }));
  fireEvent.click(screen.getByRole("button", { name: "Acesso e meta" }));
  expect(screen.getByText(/2 contatos na carteira/)).toBeTruthy();
});
it("gerente zera o autenticador de um vendedor pela tela Equipe", async () => {
  const state = fixture();
  const bia = { ...state.user!, id: 2, name: "Bia", username: "bia", role: "seller" as const };
  state.team!.users.push(bia);
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ rows: [], audit: [] }) })));
  const act = vi.fn(async () => ({ ok: true }));
  render(<Management state={state} act={act} busy={false} />);
  fireEvent.click(screen.getByRole("button", { name: "Usuários" }));
  fireEvent.click(screen.getByRole("button", { name: "Nova senha" }));
  fireEvent.click(screen.getByRole("button", { name: "Zerar autenticador" }));
  expect(act).not.toHaveBeenCalled();
  fireEvent.click(within(screen.getByRole("dialog", { name: "Confirmar ação" })).getByRole("button", { name: "Zerar autenticador" }));
  await waitFor(() => expect(act).toHaveBeenCalledWith({ action: "team_user_mfa_reset", user_id: 2 }));
});
it("Equipe não recarrega o relatório a cada atualização automática da tela, só depois de uma ação", async () => {
  const state = fixture();
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ rows: [], audit: [] }) })));
  const act = vi.fn(async () => ({ ok: true }));
  const { rerender } = render(<Management state={state} act={act} busy={false} />);
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
  rerender(<Management state={{ ...state }} act={act} busy={false} />);
  rerender(<Management state={{ ...state }} act={act} busy={false} />);
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Usuários" }));
  fireEvent.click(screen.getByRole("button", { name: "Novo funcionário" }));
  fireEvent.change(screen.getByLabelText("Nome", { exact: true }), { target: { value: "Bia" } });
  fireEvent.change(screen.getByLabelText("Usuário", { exact: true }), { target: { value: "bia" } });
  fireEvent.change(screen.getByLabelText("Senha temporária"), { target: { value: "Temporary.Password" } });
  fireEvent.click(screen.getByRole("button", { name: "Salvar" }));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
});
it("distribuição mostra até 200 contatos e avisa quando a busca não encontra nada", async () => {
  const state = fixture();
  state.leads = Array.from({ length: 250 }, (_, i) => ({ ...state.leads[0], id: 100 + i, name: "Contato " + i }));
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ rows: [], audit: [] }) })));
  render(<Management state={state} act={vi.fn()} busy={false} />);
  fireEvent.click(screen.getByRole("button", { name: "Distribuição" }));
  expect(screen.getAllByRole("checkbox", { name: /^Selecionar Contato/ }).length).toBe(200);
  expect(screen.getByText("Mostrando 200 de 250. Refine a busca.")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Buscar para distribuir"), { target: { value: "zzz" } });
  expect(screen.getByText("Nenhum contato encontrado")).toBeTruthy();
});
it("pede o motivo antes de mover um cartão para Perdido", async () => {
  const state = fixture(),
    act = vi.fn(async () => ({ ok: true }));
  render(<SalesPipeline state={state} act={act} busy={false} open={vi.fn()} newContact={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Mover Ana"), { target: { value: "lost" } });
  expect(act).not.toHaveBeenCalled();
  const dialog = await screen.findByRole("dialog");
  const save = within(dialog).getByRole("button", { name: "Marcar como perdido" });
  expect(save).toHaveProperty("disabled", true);
  fireEvent.change(within(dialog).getByLabelText("Motivo da perda"), { target: { value: "Sem orçamento" } });
  fireEvent.click(save);
  await waitFor(() =>
    expect(act).toHaveBeenCalledWith({ action: "team_move", id: 8, stage: "lost", reason: "Sem orçamento" }),
  );
});
it("cartão do funil mostra retorno vencido", () => {
  const state = fixture();
  state.leads[0].followup = "2030-10-30T09:00:00";
  render(<SalesPipeline state={state} act={vi.fn()} busy={false} open={vi.fn()} newContact={vi.fn()} />);
  expect(screen.getByText("Retorno vencido").className).toContain("overdue");
});
it("funil filtra por retorno vencido", () => {
  const state = fixture();
  state.leads = [
    { ...state.leads[0], id: 8, name: "Ana", followup: "2030-10-30T09:00:00" },
    { ...state.leads[0], id: 9, name: "Caio", followup: "" },
  ];
  render(<SalesPipeline state={state} act={vi.fn()} busy={false} open={vi.fn()} newContact={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Filtrar por retorno"), { target: { value: "overdue" } });
  expect(screen.queryByText("Caio")).toBeNull();
  expect(screen.getByText("Ana")).toBeTruthy();
});
it("nomeia as etapas pelo que o lead fez: Em conversa e Demonstração", () => {
  expect(stageLabels.qualified).toBe("Em conversa");
  expect(stageLabels.meeting).toBe("Demonstração");
});
it("mostra o tempo até a primeira resposta dos contatos do site", () => {
  const base = fixture();
  const state = { ...base, team: { ...base.team!, site_response: { total: 4, responded: 3, waiting: 1, waiting_over_1h: 1, median_minutes: 95 } } } as State;
  const { unmount } = render(<Overview state={state} open={() => {}} navigate={() => {}} newContact={() => {}} />);
  const box = screen.getByRole("region", { name: "Contatos do site" });
  expect(box.textContent).toContain("Recebidos4");
  expect(box.textContent).toContain("Respondidos75%");
  expect(box.textContent).toContain("Tempo até responder1h 35m");
  expect(box.textContent).toContain("Esperando há +1 h1");
  unmount();
  render(<Overview state={fixture()} open={() => {}} navigate={() => {}} newContact={() => {}} />);
  expect(screen.queryByRole("region", { name: "Contatos do site" })).toBeNull();
});
