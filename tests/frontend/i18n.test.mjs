import test from "node:test";
import assert from "node:assert/strict";
import { pickLanguage, translator } from "../../custom_components/friday/frontend/i18n.js";

test("Portuguese of any region is pt-BR, everything else is English", () => {
  for (const l of ["pt-BR", "pt", "pt-PT"]) assert.equal(pickLanguage(l), "pt-BR");
  for (const l of ["en", "en-GB", "de", "", undefined]) assert.equal(pickLanguage(l), "en");
});

test("a missing text falls back to English, then to the key", () => {
  const t = translator({ en: { a: "A {n}", b: "B" }, "pt-BR": { a: "Á {n}" } }, "pt");
  assert.equal(t("a", { n: 2 }), "Á 2");
  assert.equal(t("b"), "B");
  assert.equal(t("zzz"), "zzz");
});
