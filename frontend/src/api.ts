let token = "";
// Última resposta de cada GET com ETag: com 304 o servidor não manda corpo e reaproveitamos esta.
const cached = new Map<string, { tag: string; result: Record<string, unknown> }>();
// background: atualização automática da tela; o servidor não conta como uso (a sessão expira por inatividade).
export async function api<T>(path: string, data?: unknown, background = false): Promise<T> {
  let response: Response;
  // O servidor processa uma ação por vez; se a fila passar do tempo, responde 503 (ocupado).
  // Repete até 3 vezes em vez de mostrar erro. 409 é conflito de verdade (ex.: duplicado): não repete.
  for (let attempt = 1; ; attempt++) {
    try {
      response = await fetch(path, {
        method: data ? "POST" : "GET",
        headers: { "Content-Type": "application/json", "X-SDR-Token": token, ...(background ? { "X-SDR-Background": "1" } : {}),
                   ...(!data && cached.has(path) ? { "If-None-Match": cached.get(path)!.tag } : {}) },
        body: data ? JSON.stringify(data) : undefined,
      });
    } catch {
      throw new Error("Sem conexão com o servidor. Verifique se o sistema está em execução e tente novamente.");
    }
    if (response.status !== 503 || attempt >= 3) break;
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  if (response.status === 304 && cached.has(path)) {
    const now = response.headers?.get("X-SDR-Now");
    return { ...cached.get(path)!.result, ...(now ? { now } : {}) } as T;
  }
  let result;
  try {
    result = await response.json();
  } catch {
    throw new Error("Não foi possível falar com o servidor. Tente novamente em instantes.");
  }
  if ((response.status === 401 ||
       (response.status === 403 && result.error === "Sessão expirada. Atualize a página.")) &&
      !path.startsWith("/api/auth/"))
    window.dispatchEvent(new Event("gf-session-expired"));
  if (!response.ok)
    throw new Error(
      result.error ||
        result.detail?.[0]?.msg ||
        "Não foi possível concluir a operação.",
    );
  const tag = !data && response.headers?.get("ETag");
  if (tag) cached.set(path, { tag, result });
  return result;
}
/** Aviso ao fechar a aba: keepalive deixa a requisição sair mesmo com a página indo embora. */
export function farewell(path: string, data: unknown) {
  void fetch(path, {
    method: "POST", keepalive: true, body: JSON.stringify(data),
    headers: { "Content-Type": "application/json", "X-SDR-Token": token },
  }).catch(() => undefined);
}
export async function connect() {
  const session = await api<import("./types").Session>("/api/session");
  token = session.token;
  return session;
}
export function csv(name: string, headers: string[], rows: unknown[][]) {
  const safe = (value: unknown) => {
    let v = String(value ?? "");
    if (/^[=+@\-\t\r]/.test(v)) v = "'" + v;
    return '"' + v.replace(/"/g, '""') + '"';
  };
  save(
    name,
    new Blob(
      [
        "\ufeff" +
          [headers, ...rows].map((row) => row.map(safe).join(";")).join("\r\n"),
      ],
      { type: "text/csv;charset=utf-8" },
    ),
  );
}
export function json(name: string, data: unknown) {
  save(name, new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
}
export function text(name: string, content: string) {
  save(name, new Blob([content], { type: "text/plain;charset=utf-8" }));
}
function save(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export function date(value: string) {
  if (!value) return "Sem data";
  return new Date(value).toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
export function initials(value: string) {
  return (
    value
      .split(" ")
      .filter(Boolean)
      .slice(0, 2)
      .map((v) => v[0])
      .join("")
      .toUpperCase() || "GF"
  );
}
/** "1 contato" / "3 contatos" (em vez de "contato(s)"). */
export const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
