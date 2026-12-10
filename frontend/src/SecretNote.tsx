import { useEffect, useState, type FormEvent } from "react";
import { IconLock as Lock } from "@tabler/icons-react";
import { Button } from "./components";
import { createVault, currentKey, lock, noteAad, open, seal, supported, unlock } from "./secretNotes";
import type { Action, Lead, State } from "./types";

/** Nota confidencial do contato: cifrada aqui no navegador; o servidor e a IA só veem texto embaralhado. */
export function SecretNote({ lead, state, act, busy }: { lead: Lead; state: State; act: Action; busy: boolean }) {
  const vault = state.secret_vault, sealed = state.secret_notes?.[lead.id] ?? "";
  const manager = state.user?.role === "manager";
  const [key, setKey] = useState(currentKey()), [text, setText] = useState<string | null>(null);
  const [error, setError] = useState(""), [working, setWorking] = useState(false), [forget, setForget] = useState(false);
  useEffect(() => {
    if (!key) return setText(null);
    if (!sealed) return setText("");
    let live = true;
    open(key, sealed, noteAad(lead.id)).then((t) => live && setText(t),
      () => live && setError("A frase desbloqueada não abre esta nota."));
    return () => { live = false; };
  }, [key, sealed, lead.id]);

  async function run(e: FormEvent<HTMLFormElement>, task: (form: Record<string, string>) => Promise<void>) {
    e.preventDefault(); setError(""); setWorking(true);
    try { await task(Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>); }
    catch (err) { setError(err instanceof Error ? err.message : "Não foi possível concluir."); }
    finally { setWorking(false); }
  }
  const create = (e: FormEvent<HTMLFormElement>) => run(e, async ({ phrase, confirm }) => {
    if (phrase !== confirm) throw new Error("As frases precisam ser iguais.");
    const made = await createVault(phrase);
    if (await act({ action: "gf_secret_setup", salt: made.salt, check: made.check })) setKey(await unlock(phrase, made));
  });
  const enter = (e: FormEvent<HTMLFormElement>) => run(e, async ({ phrase }) => {
    if (vault) setKey(await unlock(phrase, vault));
  });
  const save = (e: FormEvent<HTMLFormElement>) => run(e, async () => {
    if (!key || text === null) return;
    await act({ action: "gf_secret_note", id: lead.id, ct: text ? await seal(key, text, noteAad(lead.id)) : "" });
  });
  const disabled = busy || working;

  let body;
  if (!supported()) body = <p>Disponível só em conexão segura (HTTPS ou no próprio computador).</p>;
  else if (!vault && !manager) body = <p>O gerente ainda não criou a frase secreta.</p>;
  else if (!vault) body = <form onSubmit={create}>
    <p>Crie a frase secreta da equipe. Compartilhe só com quem pode ler as notas confidenciais. Sem ela, as notas não podem ser recuperadas por ninguém.</p>
    <label>Frase secreta<input name="phrase" type="password" required minLength={12} maxLength={200} autoComplete="new-password"/></label>
    <label>Repita a frase<input name="confirm" type="password" required minLength={12} maxLength={200} autoComplete="new-password"/></label>
    <div className="modal-actions"><Button type="submit" variant="primary" disabled={disabled}>Criar frase secreta</Button></div>
  </form>;
  else if (!key) body = <form onSubmit={enter}>
    <p>{sealed ? "Existe uma nota confidencial." : "Sem nota confidencial."} Digite a frase secreta para ler ou escrever.</p>
    <label>Frase secreta<input name="phrase" type="password" required maxLength={200} autoComplete="current-password"/></label>
    <div className="modal-actions"><Button type="submit" disabled={disabled}>{working ? "Abrindo…" : "Desbloquear"}</Button></div>
    {manager && (forget
      ? <div role="alert"><p>Isso apaga as notas confidenciais de todos os contatos e não pode ser desfeito. Só continue se ninguém da equipe lembrar a frase.</p>
          <div className="modal-actions"><Button onClick={() => setForget(false)}>Voltar</Button><Button variant="danger-text" disabled={disabled} onClick={async () => { if (await act({ action: "gf_secret_reset", confirm: true })) setForget(false); }}>Apagar todas as notas confidenciais</Button></div></div>
      : <Button variant="text" onClick={() => setForget(true)}>Esqueci a frase</Button>)}
  </form>;
  else body = <form onSubmit={save}>
    <label>Texto (cifrado no seu navegador)<textarea value={text ?? ""} disabled={text === null} onChange={(e) => setText(e.target.value)} maxLength={20000} rows={4}/></label>
    <div className="modal-actions">
      <Button onClick={() => { lock(); setKey(null); }}>Bloquear</Button>
      <Button type="submit" variant="primary" disabled={disabled || text === null}>Salvar nota confidencial</Button>
    </div>
  </form>;
  return <section aria-label="Nota confidencial"><h3><Lock size={14}/> Nota confidencial</h3>{body}{error && <p role="alert">{error}</p>}</section>;
}
