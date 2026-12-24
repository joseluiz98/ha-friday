// Language choice and text lookup, shared by the pages of the F.R.I.D.A.Y. integration (no page text lives here).

// Portuguese of any region is pt-BR; any other language is English.
export function pickLanguage(language) {
  return /^pt(-|$)/i.test(String(language ?? "")) ? "pt-BR" : "en";
}

// t(key, vars) in the language of the page: {name} in a text takes vars.name. A missing key falls back to English,
// then to the key itself, so a new text never shows an empty button.
export function translator(texts, language) {
  const lang = pickLanguage(language);
  return (key, vars = {}) => {
    const text = texts[lang]?.[key] ?? texts.en?.[key] ?? key;
    return text.replace(/\{(\w+)\}/g, (whole, name) => (name in vars ? String(vars[name]) : whole));
  };
}
