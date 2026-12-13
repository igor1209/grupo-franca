// @vitest-environment jsdom
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { LeadPanel } from "./LeadPanel";
import type { Lead, State } from "./types";

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function () { this.removeAttribute("open"); };
});
afterEach(cleanup);
function panelFixture(over: Partial<Lead> = {}, stage = "new") {
  const lead: Lead = {
    id: 3, name: "Bia", company: "Loja", contact: "(81) 3333-4444", origin: "Outbound", target: "B2B",
    phase: "opening", need: "", notes: "", followup: "", paused: 0, blocked: 0,
    created: "2030-11-01T09:00:00", updated: "2030-11-01T09:00:00", ...over,
  } as Lead;
  const state = {
    user: null, now: "2030-11-10T10:00:00", leads: [lead], phases: {}, meetings: [],
    config: {}, workspace: { meta: { "3": { tags: "", owner: "Gerente" } }, history: [], runs: [], cadences: [], usage: [] },
    team: { users: [], assignments: {}, stages: { "3": stage }, permission_labels: {},
      stage_labels: { new: "Novos", contacted: "Contatados", qualified: "Qualificados", meeting: "Reunião", proposal: "Proposta", won: "Ganho", lost: "Perdido" } },
    commercial: { profiles: { "3": { outcome: stage === "lost" ? "lost" : "open", reason: "Fechou com concorrente" } } },
  } as unknown as State;
  return { lead, state };
}
function renderPanel(lead: Lead, state: State, act = vi.fn(async () => ({ ok: true }))) {
  render(<LeadPanel lead={lead} state={state} manager act={act} busy={false} edit={vi.fn()} remove={vi.fn()} block={vi.fn()} close={vi.fn()} />);
  return act;
}
it("mostra o motivo da perda na ficha de contato perdido", () => {
  const { lead, state } = panelFixture({}, "lost");
  renderPanel(lead, state);
  expect(screen.getByText("Fechou com concorrente")).toBeTruthy();
  expect(screen.getByText("Motivo da perda")).toBeTruthy();
});
it("não mostra motivo da perda em contato aberto", () => {
  const { lead, state } = panelFixture();
  renderPanel(lead, state);
  expect(screen.queryByText("Motivo da perda")).toBeNull();
});
it("notas e necessidade mantêm as quebras de linha para quem só lê", () => {
  const { lead, state } = panelFixture({ notes: "a\nb\nc", need: "x\ny" });
  state.user = { id: 2, name: "V", username: "v", role: "seller", permissions: [], active: 1, target: 0, must_change: 0, created: "" };
  renderPanel(lead, state);
  expect(screen.getByText(/a\s+b\s+c/).className).toContain("note-view");
  expect(screen.getByText(/x\s+y/).className).toContain("note-view");
});
it("caixa de notas cresce com o texto", () => {
  const { lead, state } = panelFixture({ notes: Array.from({ length: 9 }, (_, i) => "linha " + i).join("\n") });
  renderPanel(lead, state);
  const box = screen.getByLabelText("Notas internas") as HTMLTextAreaElement;
  expect(box.rows).toBeGreaterThanOrEqual(10);
  expect(box.className).toContain("grow");
});
it("mostra o retorno e destaca o vencido na ficha", () => {
  const { lead, state } = panelFixture({ followup: "2030-11-08T09:00:00" });
  renderPanel(lead, state);
  const badge = screen.getByText(/Vencido há 2 dias/);
  expect(badge.className).toContain("overdue");
});
it("ficha sem retorno diz Sem retorno; bloqueado não mostra vencido", () => {
  const { lead, state } = panelFixture();
  renderPanel(lead, state);
  expect(screen.getByText("Sem retorno")).toBeTruthy();
  cleanup();
  const other = panelFixture({ followup: "2030-11-08T09:00:00", blocked: 1 });
  renderPanel(other.lead, other.state);
  expect(screen.queryByText(/Vencido/)).toBeNull();
});
it("mostra as tags como selos na ficha", () => {
  const { lead, state } = panelFixture();
  state.workspace.meta["3"] = { tags: "a; b ;c;;", owner: "Gerente" };
  renderPanel(lead, state);
  const tags = screen.getByLabelText("Tags").querySelectorAll(".tag");
  expect([...tags].map((t) => t.textContent)).toEqual(["a", "b", "c"]);
});
it("mostra só 6 tags e o restante como +N", () => {
  const { lead, state } = panelFixture();
  state.workspace.meta["3"] = { tags: "1;2;3;4;5;6;7;8", owner: "Gerente" };
  renderPanel(lead, state);
  expect(screen.getByText("+2")).toBeTruthy();
});
it("muda a etapa pela ficha", async () => {
  const { lead, state } = panelFixture();
  const act = renderPanel(lead, state);
  fireEvent.change(screen.getByLabelText("Etapa"), { target: { value: "contacted" } });
  await waitFor(() => expect(act).toHaveBeenCalledWith({ action: "team_move", id: 3, stage: "contacted" }));
});
it("Perdido pela ficha pede motivo", async () => {
  const { lead, state } = panelFixture();
  const act = renderPanel(lead, state);
  fireEvent.change(screen.getByLabelText("Etapa"), { target: { value: "lost" } });
  expect(act).not.toHaveBeenCalled();
  const dialog = await screen.findByRole("dialog");
  fireEvent.change(within(dialog).getByLabelText("Motivo da perda"), { target: { value: "Sem verba" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Marcar como perdido" }));
  await waitFor(() => expect(act).toHaveBeenCalledWith({ action: "team_move", id: 3, stage: "lost", reason: "Sem verba" }));
});
it("etapa fica travada sem permissão de mover ou com contato bloqueado", () => {
  const { lead, state } = panelFixture({ blocked: 1 });
  renderPanel(lead, state);
  expect(screen.queryByLabelText("Etapa")).toBeNull();
  cleanup();
  const other = panelFixture();
  other.state.user = { id: 2, name: "V", username: "v", role: "seller", permissions: ["edit"], active: 1, target: 0, must_change: 0, created: "" };
  renderPanel(other.lead, other.state);
  expect((screen.getByLabelText("Etapa") as HTMLSelectElement).disabled).toBe(true);
});
it("Esc dentro de um campo não fecha a ficha; fora dele fecha", () => {
  const { lead, state } = panelFixture();
  const close = vi.fn();
  render(<LeadPanel lead={lead} state={state} manager act={vi.fn(async () => ({ ok: true }))} busy={false} edit={vi.fn()} remove={vi.fn()} block={vi.fn()} close={close} />);
  fireEvent.keyDown(screen.getByLabelText("Notas internas"), { key: "Escape" });
  expect(close).not.toHaveBeenCalled();
  fireEvent.keyDown(screen.getByRole("heading", { name: "Bia" }), { key: "Escape" });
  expect(close).toHaveBeenCalledTimes(1);
});
it("atalhos de retorno preenchem a data e Remover retorno limpa", async () => {
  const { lead, state } = panelFixture({ followup: "2030-11-20T10:00:00" });
  const act = renderPanel(lead, state);
  const input = screen.getByLabelText("Próximo retorno") as HTMLInputElement;
  expect(input.min).toBe("2030-11-10T10:00");
  fireEvent.click(screen.getByRole("button", { name: "Em 3 dias" }));
  expect(input.value).toBe("2030-11-13T09:00");
  fireEvent.click(screen.getByRole("button", { name: "Remover retorno" }));
  expect(input.value).toBe("");
  fireEvent.click(screen.getByRole("button", { name: /Salvar ficha/ }));
  await waitFor(() => expect(act).toHaveBeenCalledWith(expect.objectContaining({ action: "notes", id: 3, followup: "" }), "Ficha salva."));
});
