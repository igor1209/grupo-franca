import { expect, it } from "vitest";
import { createVault, currentKey, lock, noteAad, open, seal, unlock } from "./secretNotes";

it("encrypts in the browser, opens only with the right phrase and place", async () => {
  const vault = await createVault("frase longa de teste 2030");
  const sealed = await seal(vault.key, "cliente pediu sigilo", noteAad(7));
  expect(atob(sealed)).not.toContain("sigilo");
  expect(await seal(vault.key, "cliente pediu sigilo", noteAad(7))).not.toBe(sealed);

  await expect(unlock("frase errada", vault)).rejects.toThrow("Frase incorreta.");
  expect(currentKey()).toBeNull();
  const key = await unlock("frase longa de teste 2030", vault);
  expect(currentKey()).toBe(key);
  expect(await open(key, sealed, noteAad(7))).toBe("cliente pediu sigilo");
  await expect(open(key, sealed, noteAad(8))).rejects.toThrow();
  const long = "ç€".repeat(10000);
  expect(await open(key, await seal(key, long, noteAad(7)), noteAad(7))).toBe(long);
  lock();
  expect(currentKey()).toBeNull();
}, 20000);
