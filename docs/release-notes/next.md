<!-- DRAFT opened 26/12/2026. The version is not decided: the release owner chooses it from all merged changes
     (docs/releasing.md), renames this file to vX.Y.Z.md and replaces each X.Y.Z.
     This draft covers #124.
     Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: requests heard from the first word, and one conversation per person (draft)

This release makes her hear the start of a request on the MK2, wake up better with music, and keep only one conversation with each person.

- On the MK2, a request said right after "Friday" keeps its first words, also with music.
- "Friday" works better over music on both boards.
- When you call another satellite, the conversation that you left open ends.
- She tells you the song that really plays.

## Behaviour changes

- **The start of a conversation on the MK2 uses the microphone channel that hears you.** Before, the start of a request said right after "Friday" was often lost. With music on the satellite, the complete conversation uses that channel. (#124)
- **The wake word on a second satellite ends the conversation left open on the first one.** From then on, the first one takes no new request, and it ends without a sound. Her speech, a tool or a request to the brain ends first. If two persons speak to two satellites at the same time, the second "Friday" ends the first conversation. (#124)
- **`Wake word tolerant to music` is now on by default on the MK2.** With music on the satellite, "Friday" with a high score opens the conversation without the voice verifier. A value that you set by hand stays. (#124)
- **On the MK1, a call with a low score that the voice verifier accepts now wakes her with music too.** The rule that it had with music stays. (#124)
- **She plays music with one tool only.** The voice no longer sees `media_player__search_media` and `media_player__play_media` when the house has the script `music_play`. Taught routines keep them. (#124)

## New features

None.

## Fixes

- **A request said right after "Friday" lost its start on the MK2.** The conversation channel is silent while the board moves its beams, up to 1.2 s after the word. Measured on 433 wake words: 9.8% of the speech in that time was lost, 21% with a beam lock and 32% with music. The other channel lost 0.1%. (#124)
- **"Friday" was refused with music on the MK2.** The voice verifier gives a low score to a real call with music. In 2.4 h of recorded sound with music, the new rule wakes her for 7 more calls and loses none. (#124)
- **She said "done" over a wrong song.** The play tool of Home Assistant answers "success" for any song. The script `music_play` tells what plays. (#124)
- **Two satellites could stay in conversation with the same person.** The one left behind answered the room, and sometimes did the request again. (#124)

## Changes by area

- **Satellite program:** it selects the microphone channel of the conversation for each frame, and writes the journal line `conversation_channel`. The wake word rule with music has two ways to pass. (#124)
- **Voice gateway (VM):** it ends the conversation left open on another satellite, and declares one tool to play music. (#124)
- **Migrations:** none.

## Known limits

- **Microphone channel:** how the voice model hears a complete conversation on the channel used with music is not measured. The voice check accepts as many wake words on both channels, but a TV voice on the new channel is not measured.
- A satellite that you left for another one shows its listening light for 2 s or more, and does not take requests in that time.
- The nightly measure of the wake word threshold does not count false wakes that skip the voice verifier with music.
- Two persons who talk to two satellites at the same time: the second "Friday" ends the conversation of the first person.
- The new rule of the wake word with music was proved on 2.4 h of recorded sound. That is not enough to know the rate of false wakes.

## House side

- tool media_player__search_media: no taught routine uses it. (#124)
- tool media_player__play_media: no taught routine uses it. (#124)
- Done: the script `music_play` of the house answers `artist_matches` since 26/12. It is a house package, not in this release. (#124)

## Promotion gate (stable)

- [ ] **The start of a request on the MK2.** Say "Friday" and a request in one breath, 10 times, 5 of them with music on that satellite. Pass: she does the 10 requests, and each `conversation_channel` line of the journal has `asr_s` of 0.9 or more, with `music` true in the 5 with music.
- [ ] **"Friday" with music on the MK2.** Say it 10 times over music on that satellite. Pass: 9 or more wake at the first try. Then let music play for 5 h in total with nobody calling. Pass: one false wake or none, in the lines `"music_relaxed": true` of `eventos_palavra.ndjson`.
- [ ] **One person, one conversation.** Open a conversation on one satellite, say nothing, and call the other one. Pass: the first one goes back to idle without a sound in about 2 s, and only the second one answers. Repeat it with a question that needs the brain on the first one. Pass: its answer is spoken.
- [ ] **One tool for music.** Ask for three songs with the artist. Pass: the record of each conversation has `script__music_play` and no `media_player__play_media`, and she tells the song that plays.

After promotion (stable satellites only):

- [ ] **"Friday" with music on the MK1.** Before the update, say it 10 times over music on that satellite and count the wakes at the first try. Do the same after the update. Pass: the count is not lower.

## All changes

- fix: requests lost right after the wake word and with music, two satellites in one conversation, and a wrong song told as done (#124)

**Full Changelog**: https://github.com/joseluiz98/ha-friday/compare/v0.5.2...vX.Y.Z
