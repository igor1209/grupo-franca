// @vitest-environment jsdom
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { SecretNote } from "./SecretNote";
import { lock } from "./secretNotes";
import type { Lead, State } from "./types";

beforeAll(()=>{HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','')};HTMLDialogElement.prototype.close=function(){this.removeAttribute('open')}});
afterEach(() => { cleanup(); lock(); });
const lead = { id: 7 } as Lead;
const state = (role: string, extra = {}) => ({ user: { role }, ...extra }) as unknown as State;

it("seller waits for the manager's phrase", () => {
  render(<SecretNote lead={lead} state={state("seller")} act={vi.fn()} busy={false} />);
  expect(screen.getByText("O gerente ainda não criou a frase secreta.")).toBeTruthy();
});

it("manager creates the phrase and only ciphertext reaches the server", async () => {
  const act = vi.fn().mockResolvedValue({ ok: true });
  const view = render(<SecretNote lead={lead} state={state("manager")} act={act} busy={false} />);
  fireEvent.change(screen.getByLabelText("Frase secreta"), { target: { value: "frase longa de teste 2030" } });
  fireEvent.change(screen.getByLabelText("Repita a frase"), { target: { value: "frase longa de teste 2030" } });
  fireEvent.click(screen.getByText("Criar frase secreta"));
  await vi.waitFor(() => expect(act).toHaveBeenCalledTimes(1), { timeout: 15000 });
  const { action, salt, check } = act.mock.calls[0][0];
  expect(action).toBe("gf_secret_setup");
  // o app recarrega o estado depois da ação; aqui isso é feito à mão
  view.rerender(<SecretNote lead={lead} state={state("manager", { secret_vault: { salt, check } })} act={act} busy={false} />);
  const area = await screen.findByLabelText("Texto (cifrado no seu navegador)", {}, { timeout: 15000 });
  fireEvent.change(area, { target: { value: "cliente pediu sigilo" } });
  fireEvent.click(screen.getByText("Salvar nota confidencial"));
  await vi.waitFor(() => expect(act).toHaveBeenCalledTimes(2), { timeout: 5000 });
  const sent = act.mock.calls[1][0];
  expect(sent).toMatchObject({ action: "gf_secret_note", id: 7 });
  expect(JSON.stringify(sent)).not.toContain("sigilo");
}, 30000);

it("avisa que apagar as notas confidenciais não tem volta", () => {
  const act = vi.fn();
  render(<SecretNote lead={lead} state={state("manager", { secret_vault: { salt: "s", check: "c" } })} act={act} busy={false} />);
  fireEvent.click(screen.getByText("Esqueci a frase"));
  expect(screen.getByText(/não pode ser desfeit/)).toBeTruthy();
  fireEvent.click(screen.getByText("Voltar"));
  expect(screen.queryByText(/não pode ser desfeit/)).toBeNull();
  expect(act).not.toHaveBeenCalled();
});
