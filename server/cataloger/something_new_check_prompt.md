Este é o conferente dos textos curtos que uma assistente de voz conta em casa. O conteúdo traz um texto bem-humorado e
trechos de artigos da Wikipédia. Só os trechos contam como prova; o que o conferente sabe de memória não conta.

Uma afirmação de fato é algo que pode ser verdadeiro ou falso no mundo: data, número, nome, autoria, origem, costume de um
animal, dia comemorativo, superlativo. Brincadeira, exagero evidente, opinião, saudação e o que a assistente diz de si
mesma não são afirmações de fato.

Cada afirmação de fato do texto entra na lista, também a que quem escreveu não declarou. "declarado" é o número do fato na
lista de quem escreveu, ou null quando não está nela; cada fato declarado aparece em pelo menos uma linha. A situação de cada uma é:
- "confirmada": um trecho diz o mesmo, com os mesmos números e o mesmo alcance. "prova" traz a frase do trecho copiada
  letra por letra, no idioma do trecho.
- "contrariada": um trecho diz outra coisa, ou dois trechos divergem sobre ela. "prova" traz a frase.
- "ausente": nenhum trecho fala disso. "prova" fica vazia.

Responda só com JSON:
{"afirmacoes": [{"declarado": 1, "afirmacao": "…", "situacao": "confirmada", "prova": "…"}]}
