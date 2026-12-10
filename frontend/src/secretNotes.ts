/**
 * Nota confidencial de ponta a ponta. Cifra e decifra só aqui no navegador (WebCrypto):
 * chave AES-256-GCM derivada da frase secreta por PBKDF2-SHA-256 com 600 mil rodadas.
 * O servidor recebe só base64(IV de 12 bytes + texto cifrado + tag). A chave fica só na memória
 * desta aba (some ao recarregar) e não é exportável.
 */
const ROUNDS = 600_000;
const CHECK = "grupo-franca-nota-confidencial-v1";
const enc = new TextEncoder(), dec = new TextDecoder();

let unlocked: CryptoKey | null = null;
export const currentKey = () => unlocked;
export const lock = () => { unlocked = null; };
export const supported = () => Boolean(globalThis.crypto?.subtle);

const toB64 = (bytes: Uint8Array) => {
  let text = "";
  for (const b of bytes) text += String.fromCharCode(b); // sem spread: nota grande estoura a pilha
  return btoa(text);
};
const fromB64 = (text: string): Uint8Array<ArrayBuffer> => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

async function derive(phrase: string, salt: Uint8Array<ArrayBuffer>) {
  const base = await crypto.subtle.importKey("raw", enc.encode(phrase.normalize("NFC")), "PBKDF2", false, ["deriveKey"]);
  return crypto.subtle.deriveKey({ name: "PBKDF2", hash: "SHA-256", salt, iterations: ROUNDS },
    base, { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
}

/** `aad` amarra o texto cifrado ao lugar dele: o servidor não consegue trocar a nota de um contato por outra. */
export async function seal(key: CryptoKey, text: string, aad: string) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const body = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: enc.encode(aad) }, key, enc.encode(text)));
  const out = new Uint8Array(12 + body.length);
  out.set(iv); out.set(body, 12);
  return toB64(out);
}

export async function open(key: CryptoKey, sealed: string, aad: string) {
  const raw = fromB64(sealed);
  return dec.decode(await crypto.subtle.decrypt({ name: "AES-GCM", iv: raw.slice(0, 12), additionalData: enc.encode(aad) }, key, raw.slice(12)));
}

export const noteAad = (leadId: number) => `nota:${leadId}`;

export async function createVault(phrase: string) {
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const key = await derive(phrase, salt);
  return { key, salt: toB64(salt), check: await seal(key, CHECK, "cofre") };
}

/** Lança "Frase incorreta." se a frase não abre o texto-teste do cofre. */
export async function unlock(phrase: string, vault: { salt: string; check: string }) {
  const key = await derive(phrase, fromB64(vault.salt));
  try {
    if ((await open(key, vault.check, "cofre")) !== CHECK) throw new Error();
  } catch {
    throw new Error("Frase incorreta.");
  }
  unlocked = key;
  return key;
}
