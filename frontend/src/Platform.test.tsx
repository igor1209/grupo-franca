// @vitest-environment jsdom
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { ContactForm, Contacts, FrancaAI, Growth, Integrations } from "./Platform";
import type { State } from "./types";
import * as api from "./api";

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute("open", "");
  };
  HTMLDialogElement.prototype.close = function () {
    this.removeAttribute("open");
  };
});
afterEach(cleanup);
function fixture() {
  const lead = {
    id: 1,
    name: "Ana",
    company: "Empresa",
    contact: "ana@example.test",
    origin: "Outbound",
    target: "B2B",
    phase: "need",
    need: "",
    notes: "",
    followup: "",
    paused: 0,
    blocked: 0,
    created: "2030-11-01T09:00:00",
    updated: "2030-11-01T09:00:00",
  };
  const commercial = {
    profiles: {
      "1": {
        email: lead.contact,
        segment: "Tecnologia",
        source: "Mapa",
        goal: "",
        timing: "",
        qualified: 0,
        outcome: "open",
        reason: "",
      },
    },
    mail: [],
    calendar: [],
    knowledge: [],
    examples: [],
    model: null,
    connections: {
      values: {},
      configured: { smtp: true, imap: true, google: true },
      checked: {},
    },
  };
  return {
    leads: [lead],
    meetings: [],
    phases: { need: "Entender relato" },
    config: { provider: "Regras (teste)" },
    now: lead.created,
    key_ready: false,
    workspace: { meta: {}, history: [], cadences: [], runs: [], usage: [] },
    commercial,
  } as unknown as State;
}
function props() {
  return {
    busy: false,
    notify: vi.fn(),
    open: vi.fn(),
    confirm: vi.fn(),
    edit: vi.fn(),
    newContact: vi.fn(),
  };
}
it("requires a fresh import preview after changing column mapping", async () => {
  const preview = {
    batch: "batch",
    headers: ["Nome", "Empresa"],
    mapping: { name: "Nome", company: "Empresa" },
    rows: [
      {
        line: 2,
        row: { name: "Bia", company: "Clínica" },
        status: "ready",
        reason: "",
      },
    ],
  };
  const act = vi.fn(
    async (_data: Record<string, unknown>) =>
      preview as unknown as Record<string, unknown>,
  );
  render(<Contacts {...props()} state={fixture()} act={act} />);
  fireEvent.click(screen.getByRole("button", { name: "Importar CSV" }));
  const bytes = new TextEncoder().encode("Nome;Empresa\nBia;Clínica");
  fireEvent.change(screen.getByLabelText(/Arquivo CSV/), {
    target: {
      files: [{ size: bytes.length, arrayBuffer: async () => bytes.buffer }],
    },
  });
  const confirm = await screen.findByRole("button", {
    name: "Confirmar importação",
  });
  expect((confirm as HTMLButtonElement).disabled).toBe(false);
  expect(screen.getByLabelText("Notas", { exact: true }).tagName).toBe("SELECT");
  fireEvent.change(screen.getByLabelText("Nome", { exact: true }), {
    target: { value: "Empresa" },
  });
  expect((confirm as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(
    screen.getByRole("button", {
      name: "Reanalisar com o mapeamento escolhido",
    }),
  );
  await waitFor(() =>
    expect(
      (
        screen.getByRole("button", {
          name: "Confirmar importação",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false),
  );
  expect(
    act.mock.calls.every(
      ([data]) => !data || data.action !== "gf_import_commit",
    ),
  ).toBe(true);
});
it("reviews recipient and body before invoking a real email send", async () => {
  const state = fixture() as State & { commercial: { mail: unknown[] } };
  state.commercial.mail = [
    {
      id: "out1",
      lead_id: 1,
      direction: "out",
      recipient: "ana@example.test",
      subject: "Abordagem",
      body: "Olá Ana, podemos conversar?",
      mode: "manual",
      status: "draft",
      error: "",
      created: state.now,
    },
  ];
  const act = vi.fn(async (_data: Record<string, unknown>) => ({
    status: "sent",
  }));
  render(<Integrations {...props()} state={state} act={act} />);
  fireEvent.click(screen.getByRole("button", { name: "Revisar e enviar" }));
  expect(act).not.toHaveBeenCalled();
  expect(
    screen.getByRole("heading", { name: "Confirmar envio real" }),
  ).toBeTruthy();
  fireEvent.click(
    screen.getByRole("button", { name: "Enviar para este contato" }),
  );
  await waitFor(() =>
    expect(act).toHaveBeenCalledWith({
      action: "gf_mail_send",
      mail: "out1",
      confirmed: true,
    }),
  );
});
it("offers explicit example approval and training for the own AI", async () => {
  const act = vi.fn(async (_data: Record<string, unknown>) => ({ ok: true }));
  render(<FrancaAI {...props()} state={fixture()} act={act} />);
  fireEvent.change(screen.getByLabelText("Mensagem de exemplo"), {
    target: { value: "Precisamos organizar as vendas" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Aprovar exemplo" }));
  await waitFor(() =>
    expect(act).toHaveBeenCalledWith({
      action: "gf_example",
      text: "Precisamos organizar as vendas",
      label: "statement",
    }),
  );
  expect(act.mock.calls.some(([data]) => data.action === "gf_train")).toBe(
    false,
  );
});
it("requests real metrics by period and source without an update loop", async () => {
  const report = {
    counts: { sent: 3, received: 1, qualified: 1, meeting_booked: 0, won: 0 },
    cohort: { received: 1 },
    approached: 3,
    daily: {},
    sources: ["Mapa"],
    failures: 0,
  };
  const act = vi.fn(async (_data: Record<string, unknown>) => report);
  render(<Growth {...props()} state={fixture()} act={act} />);
  await screen.findByText("Contatos com envio real");
  expect(act).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText("Fonte"), {
    target: { value: "Mapa" },
  });
  await waitFor(() => expect(act).toHaveBeenCalledTimes(2));
  expect(act.mock.calls[1][0].source).toBe("Mapa");
});
it('requires explicit activation before enabling automatic real replies',async()=>{
  const act=vi.fn(async(_data:Record<string,unknown>)=>({ok:true}));
  render(<Integrations {...props()} state={fixture()} act={act}/>);
  fireEvent.click(screen.getByRole('button',{name:'Ativar atendimento automático'}));
  expect(act).not.toHaveBeenCalled();
  expect(screen.getByRole('heading',{name:'Ativar respostas automáticas reais'})).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Confirmar ativação automática'}));
  await waitFor(()=>expect(act).toHaveBeenCalledWith({action:'gf_automation',enabled:true,limit:40,calendar:false}));
});
it("mostra o selo de temperatura do contato na tabela de Contatos", () => {
  const state = { ...fixture(), lead_temperature: { 1: "morno" } } as unknown as ReturnType<typeof fixture>;
  render(<Contacts {...props()} state={state} act={vi.fn()} />);
  expect(screen.getByText("Morno")).toBeTruthy();
});
it("não mostra selo de temperatura quando o contato não tem classificação", () => {
  render(<Contacts {...props()} state={fixture()} act={vi.fn()} />);
  expect(screen.queryByText("Morno")).toBeNull();
});
it("avisa o sucesso ao criar e ao editar um contato", async () => {
  const notify = vi.fn();
  const act = vi.fn(async () => ({ id: 7 }));
  const state = fixture();
  const { unmount } = render(
    <ContactForm state={state} lead={null} busy={false} act={act} close={vi.fn()} created={vi.fn()} notify={notify} />,
  );
  fireEvent.change(document.querySelector("input[name=name]")!, { target: { value: "Bia" } });
  fireEvent.click(screen.getByRole("button", { name: "Salvar contato" }));
  await waitFor(() => expect(notify).toHaveBeenCalledWith("Contato criado."));
  unmount();
  render(
    <ContactForm state={state} lead={state.leads[0]} busy={false} act={act} close={vi.fn()} created={vi.fn()} notify={notify} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Salvar contato" }));
  await waitFor(() => expect(notify).toHaveBeenCalledWith("Contato atualizado."));
});
it("mostra carregamento e oferece tentar de novo quando a análise falha", async () => {
  const report = { counts: {}, cohort: {}, approached: 0, daily: {}, sources: [], failures: 0 };
  const act = vi.fn(async (_data: Record<string, unknown>) => null as Record<string, unknown> | null);
  render(<Growth {...props()} state={fixture()} act={act} />);
  expect(screen.getByText("Carregando análise…")).toBeTruthy();
  const retry = await screen.findByRole("button", { name: "Tentar de novo" });
  act.mockResolvedValueOnce(report);
  fireEvent.click(retry);
  await screen.findByText("Contatos com envio real");
  expect(screen.queryByRole("button", { name: "Tentar de novo" })).toBeNull();
});
it("pede confirmação antes de cancelar rascunho e remover resposta aprovada", async () => {
  const state = fixture() as State & { commercial: { mail: unknown[]; knowledge: unknown[] } };
  state.commercial.mail = [{ id: "out1", lead_id: 1, direction: "out", recipient: "ana@example.test", subject: "A", body: "B", mode: "manual", status: "draft", error: "", created: state.now }];
  state.commercial.knowledge = [{ id: 3, question: "Preço?", answer: "Depende do escopo." }];
  const act = vi.fn(async (_data: Record<string, unknown>) => ({ ok: true }));
  const mail = render(<Integrations {...props()} state={state} act={act} />);
  fireEvent.click(screen.getByRole("button", { name: "Cancelar rascunho" }));
  expect(screen.getByText(/Ele não será enviado/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Voltar" }));
  mail.unmount();
  render(<FrancaAI {...props()} state={state} act={act} />);
  fireEvent.click(screen.getByRole("button", { name: "Remover resposta aprovada" }));
  expect(act.mock.calls.some(([d]) => d.action === "gf_mail_cancel" || d.remove)).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Remover" }));
  await waitFor(() => expect(act).toHaveBeenCalledWith({ action: "gf_knowledge", remove: 3 }));
});
it("conecta o Google só pela Agenda, sem token manual em Integrações", () => {
  render(<Integrations {...props()} state={fixture()} act={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Configurar conexões" }));
  expect(screen.getByLabelText(/ID da agenda/)).toBeTruthy();
  expect(screen.queryByLabelText(/Refresh token/)).toBeNull();
  expect(screen.queryByLabelText(/Client secret/)).toBeNull();
  expect(screen.queryByRole("button", { name: "Preparar autorização Google" })).toBeNull();
  expect(screen.getByText(/Agenda → Configurações/)).toBeTruthy();
});

it("busca de contatos fica à vista e o filtro Sem responsável encontra contatos sem dono", () => {
  const state = fixture();
  render(<Contacts state={state} act={vi.fn(async () => ({ ok: true }))} busy={false} open={() => {}} edit={() => {}} newContact={() => {}} />);
  const search = screen.getByRole("textbox", { name: "Buscar contato ou empresa…" });
  expect(search.closest("details")).toBeNull();
  const select = screen.getByLabelText("Responsável") as HTMLSelectElement;
  fireEvent.change(select, { target: { value: "Sem responsável" } });
  expect(screen.queryByText("Nenhum contato neste filtro")).toBeNull();
});

it("origem aparece em português, mas grava o mesmo valor", () => {
  render(<Contacts {...props()} state={fixture()} act={vi.fn()} />);
  const select = screen.getByLabelText("Origem") as HTMLSelectElement;
  expect([...select.options].map((o) => o.textContent)).toEqual(["Todas as origens", "Contato recebido", "Prospecção ativa"]);
  expect([...select.options].map((o) => o.value)).toEqual(["", "Inbound", "Outbound"]);
});
it("não envia contato sem nome nem empresa e o telefone abre teclado numérico", async () => {
  const act = vi.fn(async () => ({ id: 7 }));
  render(<ContactForm state={fixture()} lead={null} busy={false} act={act} close={vi.fn()} created={vi.fn()} />);
  expect(document.querySelector("input[name=contact]")!.getAttribute("inputmode")).toBe("tel");
  fireEvent.click(screen.getByRole("button", { name: "Salvar contato" }));
  expect((await screen.findByRole("alert")).textContent).toBe("Informe o nome ou a empresa.");
  expect(act).not.toHaveBeenCalled();
});
it("resultado Perdido exige motivo no modal de Contatos", async () => {
  const act = vi.fn(async () => ({ ok: true }));
  render(<Contacts {...props()} state={fixture()} act={act} />);
  fireEvent.click(screen.getByRole("button", { name: "Registrar resultado de Empresa" }));
  const reason = screen.getByLabelText(/Motivo/) as HTMLTextAreaElement;
  expect(reason.required).toBe(false);
  fireEvent.change(screen.getByLabelText("Resultado"), { target: { value: "lost" } });
  expect(reason.required).toBe(true);
  expect(reason.minLength).toBe(3);
});
it("exporta Notas, Retorno e Motivo alinhados ao cabeçalho", () => {
  const state = fixture();
  state.leads[0].notes = "Linha 1\nLinha 2";
  state.leads[0].followup = "2030-11-05T09:00";
  const csvSpy = vi.spyOn(api, "csv").mockImplementation(() => {});
  render(<Contacts {...props()} state={state} act={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: /Exportar CSV/ }));
  const [, header, rows] = csvSpy.mock.calls[0] as [string, string[], unknown[][]];
  expect(rows[0][header.indexOf("Notas")]).toBe("Linha 1\nLinha 2");
  expect(rows[0][header.indexOf("Retorno")]).toBe("2030-11-05T09:00");
  expect(header).toContain("Motivo");
  expect(header.length).toBe(rows[0].length);
});
it("filtra contatos por retorno: vencido, hoje, próximos 7 dias e sem retorno", () => {
  const state = fixture();
  state.now = "2030-11-10T10:00:00";
  const base = state.leads[0];
  state.leads = [
    { ...base, id: 1, name: "Vencido", company: "Vencido", followup: "2030-11-09T09:00:00" },
    { ...base, id: 2, name: "Hoje", company: "Hoje", followup: "2030-11-10T15:00:00" },
    { ...base, id: 3, name: "Semana", company: "Semana", followup: "2030-11-14T09:00:00" },
    { ...base, id: 4, name: "Nenhum", company: "Nenhum", followup: "" },
  ];
  render(<Contacts {...props()} state={state} act={vi.fn()} />);
  const select = screen.getByLabelText("Retorno") as HTMLSelectElement;
  const names = () => screen.getAllByRole("row").slice(1).map((r) => r.textContent || "");
  fireEvent.change(select, { target: { value: "overdue" } });
  expect(names()).toHaveLength(1);
  expect(names()[0]).toContain("Vencido");
  fireEvent.change(select, { target: { value: "today" } });
  expect(names()[0]).toContain("Hoje");
  fireEvent.change(select, { target: { value: "week" } });
  expect(names().map((n) => n.includes("Hoje") || n.includes("Semana"))).toEqual([true, true]);
  fireEvent.change(select, { target: { value: "none" } });
  expect(names()).toHaveLength(1);
  expect(screen.getByText(/Filtros \(1 ativos\)/)).toBeTruthy();
});
it("ações de cada linha de Contatos têm nome acessível com o contato", () => {
  render(<Contacts {...props()} state={fixture()} act={vi.fn()} />);
  expect(screen.getAllByRole("button", { name: "Registrar resultado de Empresa" })).toHaveLength(1);
  expect(screen.getAllByRole("button", { name: "Editar contato Empresa" })).toHaveLength(1);
  expect(screen.getAllByRole("button", { name: "Abrir ficha de Empresa" })).toHaveLength(1);
});
it("busca encontra texto das notas e Limpar filtros restaura a lista", () => {
  const state = fixture();
  state.leads[0].notes = "Pesquisa: atende só pelo Instagram";
  render(<Contacts {...props()} state={state} act={vi.fn()} />);
  const search = screen.getByRole("textbox", { name: "Buscar contato ou empresa…" });
  fireEvent.change(search, { target: { value: "instagram" } });
  expect(screen.queryByText("Nenhum contato neste filtro")).toBeNull();
  fireEvent.change(search, { target: { value: "zzz" } });
  fireEvent.change(screen.getByLabelText("Retorno"), { target: { value: "overdue" } });
  fireEvent.click(screen.getByRole("button", { name: "Limpar filtros" }));
  expect(screen.queryByText("Nenhum contato neste filtro")).toBeNull();
  expect((screen.getByLabelText("Retorno") as HTMLSelectElement).value).toBe("");
});
