// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { LeadPanel } from "./LeadPanel";
import type { Lead, State } from "./types";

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
