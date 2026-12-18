# Raw research: beam lock (DoA) against the literature

Date: 17/12/2026. Raw material, kept as found. The reviewed analysis is in [analysis.md](analysis.md).
The owner's question (17/12): DoA can help a lot (lock on the person, ignore the TV) or hurt as much (the TV speaks at
the wrong moment, the beam locks away from the person and captures the TV). "Being close to the literature's solution
does not mean being equal."

## 1. Searches

1. `amazon.science`: "beam selection wake word direction of arrival Echo far-field".
2. Web: "Amazon Alexa anchored speech detection beamforming interfering TV speech device-directed".
3. Web: "wake word triggered DOA estimation beam steering smart speaker TV interference localization paper".

## 2. Sources found, with the first notes (before the full reading)

| Source | URL | First note |
|---|---|---|
| SIR beam selector for Amazon Echo devices audio front-end (Zhang, Kristjansson, Hilmes, 2019) | https://www.amazon.science/publications/sir-beam-selector-for-amazon-echo-devices-audio-front-end | Picks the beam by subband signal-to-interference ratio. Counts how often each beam index is selected to learn source locations. Up to 46.20% lower WER, up to 39.18% better barge-in FRR (no baseline given). |
| The science behind Echo Show 10 | https://www.amazon.science/blog/the-science-behind-echo-show-10 | "Noises, multiple speakers, or sound reflections from walls and other surfaces can prevent these algorithms from selecting the beam that best represents the direction of the talker." Fuses sound source localization with computer vision. A customer-set range of motion makes the device ignore sounds outside it. Accuracy of traditional Echo beams: about ±30°. |
| How Alexa is learning to ignore TV, radio, and other media players (2018) | https://www.amazon.science/blog/how-alexa-is-learning-to-ignore-tv-radio-and-other-media-players | "That lets it distinguish moving sound sources, as people tend to be, from stationary ones, as media devices tend to be." Location adds 8% to 37% to media recognition. Seven-mic ring, 311 h of data. A media classifier, not a beam lock. |
| The science behind Amazon's spatial audio-processing technology (2022) | https://www.amazon.science/blog/the-science-behind-amazons-spatial-audio-processing-technology | Playback only (crosstalk cancellation, upmixing). Not relevant to beam selection. |
| Keyword-based speaker localization (Sivasankaran, Vincent, Fohr, Interspeech 2018) | https://www.isca-archive.org/interspeech_2018/sivasankaran18_interspeech.pdf, https://hal.science/hal-01817519 | Uses the wake word to find the direction of the person who said it, with an interfering talker. Plain DOA: about 50% gross error (over 5°). With identifiers from the keyword: lower. See the corrected numbers in analysis.md §2.4. |
| End-to-end anchored speech recognition (Wang et al., 2019) | https://arxiv.org/abs/1902.02383 | Uses the wake word segment as an anchor to suppress interfering speech. Up to 15% relative WER reduction on Alexa live data with background speech. Not a DOA method. |
| Implicit acoustic echo cancellation for keyword spotting and device-directed speech detection (Amazon) | https://cdn.amazon.science/e5/c8/47db462c4815b13397f0d7fcd186/implicit-acoustic-echo-cancellation-for-keyword-spotting-and-device-directed-speech-detection.pdf | A reference channel cuts false rejects by 56% during device playback. Not a DOA method. |
| Patents (USPTO 12185059, 10157611, 11227588) | https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/12185059 | Use the wake word detector per beam to decide which source spoke. They note that the source active during the word "could also be an interference" and that the chosen source could be the TV. Not read in full. |
| Steered response power for sound source localization: a tutorial review (2024) | https://arxiv.org/pdf/2405.02991 | Background on SRP. Not read in full. |

## 3. First synthesis given to the owner (17/12, before the measurement)

Kept as given, in Portuguese. Some points were wrong or incomplete and the analysis corrected them:

- "A trava dura só a primeira troca" was wrong for the MK2: in two-beam mode the lock lasts the whole conversation
  (analysis.md §0).
- The 15–26% error with the wake word (Sivasankaran) needs oracle clean speech for the lower end. The realistic case is
  26.5–29.4% (analysis.md §2.4).
- The TV sector was described as a protection. On the MK2 `tv_azimuth_deg` was null for the whole period, so it did
  nothing (analysis.md §0).

> Sua leitura dos dois cenários bate com o que encontrei. A literatura e a Amazon apoiam o desenho que já temos, com
> uma ressalva importante: travar na TV é um risco real quando ela fala junto com você.
>
> - Amazon, seletor de feixe por SIR: o Echo escolhe o feixe pela relação entre a voz e a interferência em cada faixa
>   de frequência. Segundo o resumo da busca, ele também conta quais feixes são escolhidos com mais frequência e usa
>   isso como pista. É a mesma ideia da nossa direção aprendida.
> - Amazon, Echo Show 10: admite que ruídos, várias pessoas falando ou reflexos nas paredes podem impedir a escolha do
>   feixe certo. A solução deles é uma zona que o usuário configura para o aparelho ignorar, parecida com o nosso setor
>   da TV, mais a câmera, que não temos.
> - Amazon, TV e rádio: eles separam TV de pessoas porque a TV fica parada e as pessoas se movem, o que melhorou o
>   reconhecimento de áudio de mídia em 8 a 37%. Nossa forma é mais simples: a direção da TV é fixa e configurada.
> - Sivasankaran et al., Interspeech 2018: com outra pessoa falando junto, a estimativa comum de direção erra por mais
>   de 5° em cerca de 50% das vezes. Quando se usa a própria palavra para identificar quem a disse, o erro cai para
>   15–26%.
> - Nenhuma fonte trava o feixe de forma rígida durante o pedido. A Amazon escolhe o feixe a cada fala.
>
> O que já nos protege hoje: a trava só acontece com 3 leituras ou mais e 70% delas a até 30° da média; uma direção no
> setor da TV leva a uma nova tentativa; a trava dura só a primeira troca.
>
> As brechas: a direção é medida em todo o último 1,5 s, não só nos trechos da palavra; o setor da TV só existe se
> `tv_azimuth_deg` estiver configurado; o reapontamento proposto precisa da mesma regra da trava inicial.
