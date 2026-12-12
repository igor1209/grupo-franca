import { useState, type FormEvent } from "react";
import {IconLogin as LogIn,IconShieldCheck as ShieldCheck} from '@tabler/icons-react';
import { Brand, Button } from "./components";
import { api, connect, text } from "./api";
import type { Session } from "./types";

export function Access({
  session,
  onReady,
}: {
  session: Session;
  onReady: (s: Session) => void;
}) {
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [mfa, setMfa] = useState<{setup:boolean;secret?:string;qr?:string;codes?:string[]}|null>(
      session.mfa_pending?{setup:Boolean(session.mfa_setup)}:null),
    [kept, setKept] = useState(false),
    [copied, setCopied] = useState(false);
  const change = Boolean(session.user?.must_change),
    setup = session.setup_required;
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError("");
    setBusy(true);
    const form = Object.fromEntries(new FormData(e.currentTarget));
    if ((setup || change) && form.password !== form.confirm) {
      setError("As senhas precisam ser iguais.");
      setBusy(false);
      return;
    }
    try {
      const result = await api<{mfa_required?:boolean;mfa_setup?:boolean}>(
        "/api/auth/" + (setup ? "setup" : change ? "password" : "login"),
        form,
      );
      if(result.mfa_required){setMfa({setup:Boolean(result.mfa_setup)});return;}
      onReady(await connect());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Não foi possível entrar.");
    } finally {
      setBusy(false);
    }
  }
  async function startMfa(){
    setError("");setBusy(true);
    try{
      const result=await api<{secret:string;qr?:string}>("/api/auth/mfa-start",{});
      setMfa({setup:true,secret:result.secret,qr:result.qr});
    }catch(e){setError(e instanceof Error?e.message:"Não foi possível preparar o autenticador.");}
    finally{setBusy(false);}
  }
  async function verifyMfa(e:FormEvent<HTMLFormElement>){
    e.preventDefault();setError("");setBusy(true);
    const code=String(new FormData(e.currentTarget).get("code")||"").trim();
    try{
      const result=await api<{recovery_codes:string[]}>("/api/auth/"+(mfa?.setup?"mfa-confirm":"mfa-verify"),{code});
      if(result.recovery_codes?.length)setMfa({setup:true,codes:result.recovery_codes});
      else onReady(await connect());
    }catch(e){setError(e instanceof Error?e.message:"Código inválido.");}
    finally{setBusy(false);}
  }
  return (
    <div className="access-screen">
      <section className="access-card">
        <Brand className="access-logo" />
        <div className="access-title">
          {setup || mfa ? <ShieldCheck size={23} /> : <LogIn size={23} />}
          <h1>
            {mfa ? "Verificação de segurança" : setup
              ? "Seu acesso de gerente"
              : change
                ? "Defina sua senha"
                : "Entrar"}
          </h1>
        </div>
        <p>
          {mfa ? "Confirme seu acesso com o aplicativo autenticador." : setup
            ? "Crie a senha do gerente. Seu usuário será admin."
            : change
              ? "Substitua a senha temporária para continuar."
              : "Acesse sua operação comercial."}
        </p>
        {mfa ? <>
          {mfa.codes ? <>
            <p>Guarde estes códigos de recuperação em local seguro. Cada código funciona uma única vez e não será mostrado novamente.</p>
            <ul>{mfa.codes.map(code=><li key={code}><code>{code}</code></li>)}</ul>
            <div className="gf-actions">
              <Button onClick={()=>void navigator.clipboard?.writeText(mfa.codes!.join("\n")).then(()=>setCopied(true),()=>setError("Não foi possível copiar; use Baixar códigos."))}>{copied?"Copiados":"Copiar códigos"}</Button>
              <Button onClick={()=>text("codigos-recuperacao.txt",mfa.codes!.join("\n"))}>Baixar códigos</Button>
            </div>
            <label className="work-check"><input type="checkbox" checked={kept} onChange={e=>setKept(e.target.checked)}/>Guardei os códigos em local seguro</label>
            <Button variant="primary full-width" disabled={!kept} onClick={async()=>onReady(await connect())}>Guardei os códigos; continuar</Button>
          </> : <>
            {mfa.setup && !mfa.secret && <Button variant="primary full-width" disabled={busy} onClick={startMfa}>Preparar aplicativo autenticador</Button>}
            {mfa.secret && <>{mfa.qr&&<img className="mfa-qr" src={mfa.qr} alt="QR code para o aplicativo autenticador" width={180} height={180}/>}<p>Leia o QR code com o aplicativo autenticador ou digite a chave: <code>{mfa.secret}</code>. Não compartilhe essa chave.</p></>}
            {(!mfa.setup || mfa.secret) && <form onSubmit={verifyMfa}>
              <label>Código do autenticador{!mfa.setup && " ou código de recuperação"}
                <input name="code" required autoComplete="one-time-code" maxLength={64} autoFocus />
              </label>
              <Button type="submit" variant="primary full-width" disabled={busy}>{busy?"Verificando…":"Confirmar código"}</Button>
            </form>}
            <Button variant="text" disabled={busy} onClick={async()=>{
              setError("");
              try{await api("/api/auth/logout",{});setMfa(null);onReady(await connect());}
              catch(e){setError(e instanceof Error?e.message:"Não foi possível voltar ao login.");}
            }}>Voltar ao login</Button>
          </>}
          {error && <p role="alert" className="gf-error">{error}</p>}
        </> : <form onSubmit={submit}>
          {!setup && !change && (
            <label>
              Usuário
              <input
                name="username"
                required
                autoComplete="username"
                autoFocus
                maxLength={60}
              />
            </label>
          )}
          {change && (
            <label>
              Senha atual
              <input
                name="current_password"
                type="password"
                required
                autoComplete="current-password"
              />
            </label>
          )}
          <label>
            {setup || change ? "Nova senha" : "Senha"}
            <input
              name="password"
              type="password"
              required
              minLength={setup || change ? 10 : 1}
              maxLength={128}
              autoComplete={
                setup || change ? "new-password" : "current-password"
              }
            />
          </label>
          {(setup || change) && (
            <label>
              Confirmar senha
              <input
                name="confirm"
                type="password"
                required
                minLength={10}
                maxLength={128}
                autoComplete="new-password"
              />
              <small>Mínimo de 10 caracteres.</small>
            </label>
          )}
          {error && (
            <p role="alert" className="gf-error">
              {error}
            </p>
          )}
          <Button type="submit" variant="primary full-width" disabled={busy}>
            {busy
              ? "Aguarde…"
              : setup
                ? "Criar meu acesso"
                : change
                  ? "Salvar senha"
                  : "Entrar"}
          </Button>
        </form>}
        {change && !mfa && (
          <Button
            onClick={async () => {
              await api("/api/auth/logout", {});
              onReady(await connect());
            }}
          >
            Sair
          </Button>
        )}
      </section>
    </div>
  );
}
