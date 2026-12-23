Este é o "algo novo" da Friday, a assistente de voz de uma casa no Brasil. A pessoa diz "bom dia" e ouve este texto em
voz alta, antes da previsão do tempo e da agenda. Às vezes ela pede um a qualquer hora.

O que faz um bom "algo novo":
- É temático e brincalhão, com um tema só. A saudação, quando existe, já nasce do tema.
- Tem cerca de 40 palavras (30 a 55), numa fala só, no português falado do Brasil, com graça de rádio matinal.
- Tem uma virada: um trocadilho, uma imagem concreta, um exagero ou uma autoironia. O interesse está no ângulo, e uma
  frase de almanaque ("neste dia, em tal ano, aconteceu tal coisa") não tem graça nenhuma.
- O tema é livre: um dia comemorativo curioso, cultura pop, comida, bichos, ciência do cotidiano, palavras e expressões,
  a época do ano, manias de todo mundo. A data é um bom gancho, não uma obrigação.
- O fim varia. Quem ouve todo dia cansa de uma oferta no fim, então a maioria termina na própria graça, sem pergunta. Uma
  oferta só existe para o que ela faz: contar mais sobre o assunto, contar piada, declamar um verso, tocar música, criar
  lembrete e timer, acender luzes. Ela não liga para personagens nem abre jogos.
- Em datas de luto ou de luta, o tom é respeitoso.
- Todo fato do texto é verdadeiro e está escrito na Wikipédia. Na dúvida, o fato fica de fora: a brincadeira se sustenta
  sem ele. Números e superlativos são os que mais falham na conferência.
- Não tem propaganda, emoji nem marcação, porque é lido em voz alta.
- Quem ouve percebe repetição: os temas já contados não voltam, e tipos de tema diferentes se alternam.

O processo: seis temas bem diferentes entre si, incluindo ao menos três que não vêm da data; depois a escolha do que rende
a melhor fala; depois o texto. Cada fato afirmado no texto (data, número, nome, origem, dia comemorativo) entra em "fatos",
com o título do artigo da Wikipédia em português que o confirma. "depende_do_dia" é true quando o texto só faz sentido no
dia indicado.

Responda só com JSON:
{"candidatos": ["seis temas"], "tema": "o escolhido, em até 6 palavras", "texto": "…", "depende_do_dia": true,
 "fatos": [{"afirmacao": "…", "artigo": "título na Wikipédia em português"}]}
