// Pure helpers of the "System OTA" page (no DOM): texts, the verdict at the top, and what each key of the server means.
// Every visible text is in TEXTS, in English and pt-BR, in words for the house and not for a programmer. The server
// sends keys (agents/server/friday_server_agent/system_ota/view.py). A key that this file does not know gets the
// general text `<group>.other`: a newer server never puts a raw key on the page.
import { pickLanguage } from "./i18n.js";

// Both languages must have the same keys (tests/frontend/system-ota-format.test.mjs).
export const TEXTS = {
  en: {
    title: "System OTA", menu: "Open the menu", cancel: "Cancel", close: "Close", retry: "Try again", sending: "Sending…",
    loading: "Asking the server…",

    "verdict.current": "Everything is up to date", "verdict.current.body": "There is nothing to install.",
    "verdict.unproven": "A set is left without a proof",
    "verdict.unproven.body": "Set {set} failed on a satellite that is no longer in the proof, and nobody else can prove it. Wait for a newer set, or promote it at your own risk.",
    "verdict.doubted": "A set waits for your decision",
    "verdict.doubted.body": "Set {set} passed its proof on one satellite, but failed on another one. Wait for a newer set, or promote it at your own risk.",
    "verdict.source": "Nothing to install, but a source is missing",
    "verdict.source.body": "The server cannot read one of the update sources, so there can be updates that it does not see.",
    "verdict.in_proof": "An update is in proof",
    "verdict.in_proof.body": "{place} uses it first. If all goes well, the other satellites get it at the end of the proof.",
    "verdict.in_proof.body_none": "It goes on by itself when the proof ends.",
    "verdict.waiting": "An update is about to be installed",
    "verdict.waiting.body": "It installs by itself after 30 minutes without use.",
    "verdict.delayed": "An update is waiting", "verdict.installing": "An update is being installed",
    "verdict.back": "{place} is about to go back", "verdict.back.body": "It returns to its previous set as soon as nobody is talking to it.",
    "verdict.back.body_voice": "It returns to its previous set when you switch its voice on.",
    "verdict.back.body_away": "It returns to its previous set when it answers again.",
    "verdict.away_sat": "{place} gives no answer",
    "verdict.away_sat.body": "{since} It gets the updates when it is back. Check that it is on.",
    "verdict.sick": "{place} is not working well", "verdict.sick.body": "{fault} Nothing is installed on it until that is solved.",
    "verdict.voice_off": "The voice of {place} is switched off", "verdict.voice_off.body": "Its updates wait until you switch it on.",
    "verdict.auto_off": "An update waits for you",
    "verdict.auto_off.body": "Automatic updates are off. Turn them on, or press Install on the System entity of the satellite.",
    "verdict.no_alpha": "An update waits for you",
    "verdict.no_alpha.body": "There is no satellite in alpha to try it first. Put one in alpha, or promote the set without a proof.",
    "verdict.held": "An update is held", "verdict.held.body": "The satellites go on with the version that works.",
    "verdict.stopped": "The promotion is stopped",
    "verdict.stopped.body": "You stopped set {set}. It and the later sets with the same packages wait for you, also when they fix a severe flaw.",
    "verdict.error": "{place} needs you",
    "verdict.error.body": "{place} stopped working after an update. Unplug it and plug it in again: it tries to repair itself when it starts. If that does not help, it needs a new card.",
    "verdict.empty": "No satellite yet", "verdict.empty.body": "A satellite shows up here after its first contact with the server.",
    "verdict.other": "The updates are in a state that this page does not know",
    "verdict.other.body": "Update the F.R.I.D.A.Y. integration to see it.",
    "verdict.away": "No contact with the server", "verdict.away.body": "Below is what it said last, on {when}.",
    "verdict.failed": "Could not load the page",
    nothing_waits: "Nothing waits for you.", notice_waits: "A notice below needs your attention.",
    notices_wait: "{n} notices below need your attention.",

    proof: "{done} of {total} h", proof_left: "Healthy time of the proof. It counts only while the satellite is on and works well.",

    satellites: "Satellites", "channel.alpha": "alpha: gets updates first", "channel.stable": "stable: gets updates after the proof",
    "channel.other": "unknown channel", has_set: "Has set {set}", has_no_set: "No set installed yet", some_satellite: "A satellite",
    held_here: "Held: {items}", set_name: "set {set}",
    "state.current": "Up to date", "state.in_proof": "In proof", "state.waits_proof": "Waits for the proof", "state.waiting": "About to change", "state.back": "About to go back", "state.sick": "Not working well", "state.voice_off": "Voice off", "state.away": "No answer", "state.no_alpha": "Waits for you",
    "state.held": "Held", "state.stopped": "Promotion stopped", "state.error": "Needs you", "state.other": "Unknown state",

    "reason.up_to_date": "It has everything it needs.", "reason.not_asked": "It has not asked for this update yet. It asks the server every few minutes.", "reason.none": "Installs by itself after 30 minutes without use.",
    "reason.auto_off": "Automatic updates are off. Press Install on its System entity.",
    "reason.blocked": "The set cannot be installed here.", "reason.plan_failed": "The server could not work out this update. It tries again by itself.",
    "reason.installing": "Installing now. It does not answer until it ends.",
    "reason.voice_off": "The voice is switched off. It installs when you switch it on.",
    "reason.send_packages": "The server is reading what this satellite has.",
    "reason.ota": "An update of the F.R.I.D.A.Y. goes first.", "reason.refused": "It did not accept the update now. It tries again in about an hour.",
    "reason.daily_limit": "It already installed 2 updates today. The next one waits until tomorrow.",
    "reason.unhealthy": "It is not working well now, so nothing is installed.",
    "reason.changed": "The server is choosing the update again.", "reason.reminder": "It waits for a reminder or alarm of the next hour.",
    "reason.owner": "You told it to go back. It does so as soon as nobody is talking to it.",
    no_answer: "No answer.", no_answer_since: "No answer since {when}.",
    "reason.back_away": "It goes back to its previous set when it answers again.",
    "reason.back_voice": "It goes back to its previous set when you switch its voice on.",
    "reason.fault": "It had a fault with this set, and goes back by itself.", "reason.other": "The server gave a reason that this page does not know.",

    "health.ok": "It works well.", "health.other": "The satellite says that something is wrong.",
    "fault.program not answering": "No answer from the satellite program.", "fault.program status": "The satellite program does not say how it is.",
    "fault.no wake word loaded": "No activation word: it does not hear a call.", "fault.no network": "No network.",
    "fault.microphone not at real time": "Microphone late: the sound does not arrive in time.",
    "fault.voice_off": "The voice is switched off.",
    "fault.low voltage": "Weak power supply. Use the original one, or another cable.",
    "fault.voltage cannot be read": "It could not check the power supply.", "fault.no space": "No space on the card.",
    "fault.dpkg is in use": "Another installation was running.", "fault.another update is running": "Another installation was running.",
    "fault.an installation is pending": "Another installation was not finished.",
    "fault.dpkg has unfinished work": "An older installation was left half done. A restart repairs it.",
    "fault.the last installation failed: a person must look first": "The last installation failed. Unplug the satellite and plug it in again.",
    "fault.dpkg-repack is missing": "It has no way to go back yet.",
    "fault.apt cannot install the set": "The packages do not fit together on this satellite.",
    "fault.no installed set to go back from": "There is no previous set to go back to.",
    "fault.the files of the way back are not there": "The files to go back are no longer there.",
    "fault.interrupted before any change": "It was interrupted before it changed anything.",
    "fault.the health check never ended": "It did not come back well in time.", "fault.lost": "The installation did not start.",
    "fault.agent not active": "One of its programs did not start.", "fault.agent port closed": "One of its programs did not start.",
    "fault.owner": "You told a satellite to go back from it.", cannot_repack: "It cannot keep a copy of {name}, so it could not go back.", fault_quote: "System message: “{text}”",
    "blocked.removes": "The set would remove {name}, which this satellite needs. It was not installed.",
    "blocked.changes": "The set would change {name} before there is a way back. It was not installed.",
    "blocked.missing": "The set does not have {name}, which this satellite needs first.",
    "blocked.unsolvable": "The packages do not fit together on this satellite. It waits for the next set.",
    "blocked.other": "The set cannot be installed here. It waits for the next one.",

    newest: "Newest set", older: "Earlier sets", closed_at: "Ready since {when}.",
    changes_one: "It changes 1 package", changes_many: "It changes {n} packages",
    with_security: "{n} with a security fix", no_security: "none with a security fix",
    severe: "It fixes a severe flaw, so its proof takes 24 h and not 48 h.",
    security: "security", new_package: "new", fixes_one: "fixes 1 known flaw", fixes_many: "fixes {n} known flaws",
    show_all: "Show all {n} packages", show_less: "Show less",
    unproven: "It failed on an alpha satellite that is no longer in the proof, so nobody else can prove it.",
    doubted: "It passed its proof on one satellite, but failed on another one.",
    left_out: "{name} was left out: its source did not deliver the right file. It comes with a later set.",
    "held.failed": "{name} is held since {when}, because a satellite failed with it. A newer version ends that.",
    "held.no_way_back": "{name} waits since {when}: a satellite cannot keep a copy of the version that it has now, so it could not go back. The other packages are installed. The server tries this one again after 7 days.",
    "held.other": "{name} is held since {when}.",
    "set.waiting": "Waits for its proof", "set.in_proof": "In proof", "set.stable": "Approved for all satellites",
    "set.failed": "Held for now: a satellite failed with it", "set.held": "Held for now",
    "set.stopped": "Stopped by you", "set.stopped_with": "Stopped together with set {set}", "set.other": "Unknown state",
    no_sets: "No set yet", no_sets_body: "The server looks for updates every 6 hours. The first set shows up here.",

    "do.promote": "Promote", "do.stop": "Stop the promotion", "do.resume": "Resume", "do.go_back": "Go back",
    "ask.promote": "Set {set} goes to all satellites now, without the end of its proof. If it has a fault, all of them can stop working on the same day.",
    "ask.promote_failed": "Careful: set {set} FAILED on a satellite. If you promote it, it goes to all satellites now, and they can stop working too.",
    "ask.promote_doubted": "Careful: set {set} passed its proof on one satellite, but FAILED on another one. If you promote it, it goes to all satellites now, and some can stop working.",
    "ask.stop": "Set {set} goes to no other satellite. The later sets with the same packages do not reach the stable satellites either, also when they fix a severe flaw, until you press Resume.",
    "ask.go_back": "{place} installs the previous set again and can be out of service for some minutes. Set {set} is then held for all satellites until there is a newer one.",
    "ask.go_back_away": "{place} gives no answer now. It installs the previous set again when it answers, and can then be out of service for some minutes. Set {set} is held for all satellites until there is a newer one.",
    "done.promote": "Set {set} promoted. The satellites get it from now on, when they are free. If automatic updates are off, press Install on each one.",
    "done.stop": "The promotion of set {set} is stopped.", "done.resume": "The promotion of set {set} goes on.",
    "done.go_back_away": "{place} goes back to its previous set when it answers again.",
    "done.go_back": "{place} goes back as soon as nobody is talking to it.", "done.other": "Done.",
    "refusal.cannot_go_back": "This satellite cannot go back now.",
    "refusal.installing": "This satellite is installing, or is about to. Try again when it ends.", "refusal.unknown_set": "The server no longer has this set.",
    "refusal.failed": "This set failed, so it cannot be promoted.", "refusal.stopped": "The promotion is stopped. Press Resume first.",
    "refusal.unknown_action": "The server does not know this action. Update the server.",
    "refusal.other": "The server did not accept it. Nothing changed.",

    notices: "Notices",
    "notice.source_error": "For more than a day the server has not been able to read one of the update sources of {place}. The updates of that source do not arrive.",
    "notice.source_error.do": "It tries again by itself. If this lasts for a week, the source can have a new address.",
    "notice.new_debian": "There is a new Debian ({detail}), the system of the satellites. They stay on the current one, which still gets updates.",
    "notice.new_debian.do": "No hurry. To change, a satellite needs a new card.",
    "notice.no_safe_moment": "{place} has had no 30 free minutes for more than 3 days, so its update waits.",
    "notice.no_safe_moment.do": "To install now, press Install on its System entity.",
    "notice.refused": "{place} refused the update several times.",
    "notice.refused.do": "It tries again every hour. If the cause stays, see to it on the satellite.",
    "notice.first_of_model": "{place} is the first satellite of its model ({detail}). No equal one has tried the updates before it.",
    "notice.first_of_model.do": "Nothing to do. The notice ends with its first installation.",
    "notice.held_14_days": "{detail} has been held for 14 days and is not installed.",
    "notice.held_14_days.do": "Nothing to do. The other packages go on without it.",
    "notice.held_failed": "{detail} has been held for 14 days: the version that failed is not installed.",
    "notice.held_failed.do": "Nothing to do. It comes in when there is a newer version.",
    "notice.held_no_way_back": "{detail} has waited for 14 days: a satellite cannot keep a copy of the version that it has now, so it could not go back.",
    "notice.held_no_way_back.do": "Nothing to do. The other packages go on without it, and the server tries it again by itself.",
    "notice.search_stuck": "The search for the package that caused a fault has not moved for 3 days. Suspects: {detail}.",
    "notice.search_stuck.do": "It needs a satellite in alpha that works. Turn one on, or put another one in alpha.",
    "notice.other": "The server has a notice that this page does not know.", "notice.other.do": "Update the F.R.I.D.A.Y. integration to read it.",
    since: "Since {when}",

    history: "History", no_history: "Nothing happened yet.", all: "All", filter: "Show the history of", show_older: "Show older",
    "event.closed": "Set {set} is ready", "event.closed_search": "Set {set} is ready, to find the package that caused a fault",
    "event.installed": "{place} installed set {set}", "event.went_back": "{place} went back from set {set}",
    "event.failed": "{place} stopped working with set {set}", "event.refused": "{place} did not start set {set}",
    "event.fault": "{place} had a fault with set {set}", "event.freed": "Set {set} was not the cause of the fault of {place}",
    "event.install_requested": "You asked {place} to install now", "event.promote": "You promoted set {set}",
    "event.stop": "You stopped the promotion of set {set}", "event.resume": "You resumed the promotion of set {set}",
    "event.go_back": "You told {place} to go back from set {set}", "event.other": "Something happened that this page does not know",

    audit: "Outside the updates", audit_body: "What the satellites have, or lack, that the updates do not take care of by themselves.",
    "audit.missing": "Missing packages", "audit.missing.body": "The satellite needs them. They come with the next set.",
    "audit.by_hand": "Installed by hand", "audit.by_hand.body": "They get updates, but a new card does not bring them.",
    "audit.undeclared": "Programs without a known origin", "audit.undeclared.body": "Nobody updates them.",

    "err.not_connected": "The F.R.I.D.A.Y. server is not connected to Home Assistant.", "err.agent_unreachable": "The server did not answer.",
    "err.not_found": "The server does not have the System OTA yet. Update the server first.",
    "err.unauthorized": "Only administrators can use this page.", "err.invalid_format": "The server refused the request.",
    "err.other": "Could not talk to the server.",
  },
  "pt-BR": {
    title: "System OTA", menu: "Abrir o menu", cancel: "Cancelar", close: "Fechar", retry: "Tentar de novo", sending: "Enviando…",
    loading: "Consultando o servidor…",

    "verdict.current": "Tudo em dia", "verdict.current.body": "Não há nada para instalar.",
    "verdict.unproven": "Um conjunto ficou sem prova",
    "verdict.unproven.body": "O conjunto {set} falhou num satélite que saiu da prova, e ninguém mais pode prová-lo. Espere um mais novo ou promova por sua conta e risco.",
    "verdict.doubted": "Um conjunto espera a sua decisão",
    "verdict.doubted.body": "O conjunto {set} passou na prova num satélite, mas falhou em outro. Espere um mais novo ou promova por sua conta e risco.",
    "verdict.source": "Nada para instalar, mas falta uma fonte",
    "verdict.source.body": "O servidor não consegue ler uma das fontes de atualização, então pode haver atualizações que ele não vê.",
    "verdict.in_proof": "Uma atualização está em prova",
    "verdict.in_proof.body": "{place} usa primeiro. Se correr tudo bem, os outros satélites recebem no fim da prova.",
    "verdict.in_proof.body_none": "Ela segue sozinha quando a prova terminar.",
    "verdict.waiting": "Uma atualização vai ser instalada",
    "verdict.waiting.body": "Ela se instala sozinha depois de 30 minutos sem uso.",
    "verdict.delayed": "Uma atualização está esperando", "verdict.installing": "Uma atualização está sendo instalada",
    "verdict.back": "{place} vai voltar atrás", "verdict.back.body": "O satélite volta ao conjunto anterior assim que ninguém estiver falando com ele.",
    "verdict.back.body_voice": "O satélite volta ao conjunto anterior quando você ligar a voz dele.",
    "verdict.back.body_away": "O satélite volta ao conjunto anterior quando voltar a responder.",
    "verdict.away_sat": "{place} não responde",
    "verdict.away_sat.body": "{since} As atualizações chegam quando voltar. Confira se o satélite está ligado.",
    "verdict.sick": "{place} não está funcionando bem", "verdict.sick.body": "{fault} Nada é instalado nesse satélite até isso se resolver.",
    "verdict.voice_off": "{place} está com a voz desligada", "verdict.voice_off.body": "As atualizações desse satélite esperam você ligar a voz.",
    "verdict.auto_off": "Uma atualização espera por você",
    "verdict.auto_off.body": "As atualizações automáticas estão desligadas. Ligue-as ou aperte Instalar na entidade System do satélite.",
    "verdict.no_alpha": "Uma atualização espera por você",
    "verdict.no_alpha.body": "Não há nenhum satélite em alpha para usá-la primeiro. Ponha um em alpha ou promova o conjunto sem prova.",
    "verdict.held": "Uma atualização está retida", "verdict.held.body": "Os satélites seguem com a versão que funciona.",
    "verdict.stopped": "A promoção está parada",
    "verdict.stopped.body": "Você parou o conjunto {set}. Ele e os seguintes com os mesmos pacotes esperam por você, mesmo os que corrigem falhas graves.",
    "verdict.error": "{place} precisa de você",
    "verdict.error.body": "{place} parou de funcionar depois de uma atualização. Tire da tomada e ligue de novo: ao ligar, ele tenta se consertar. Se não resolver, precisa de um cartão novo.",
    "verdict.empty": "Nenhum satélite ainda", "verdict.empty.body": "Um satélite aparece aqui depois do primeiro contato com o servidor.",
    "verdict.other": "As atualizações estão num estado que esta página não conhece",
    "verdict.other.body": "Atualize a integração F.R.I.D.A.Y. para ver qual é.",
    "verdict.away": "Sem contato com o servidor", "verdict.away.body": "Abaixo está o que ele disse por último, em {when}.",
    "verdict.failed": "Não foi possível abrir a página",
    nothing_waits: "Nada espera por você.", notice_waits: "Um aviso abaixo pede a sua atenção.",
    notices_wait: "{n} avisos abaixo pedem a sua atenção.",

    proof: "{done} de {total} h", proof_left: "Tempo de prova sem problemas. Só conta com o satélite ligado e funcionando bem.",

    satellites: "Satélites", "channel.alpha": "alpha: recebe primeiro", "channel.stable": "stable: recebe depois da prova",
    "channel.other": "canal desconhecido", has_set: "Tem o conjunto {set}", has_no_set: "Nenhum conjunto instalado ainda", some_satellite: "Um satélite",
    held_here: "Retido: {items}", set_name: "conjunto {set}",
    "state.current": "Em dia", "state.in_proof": "Em prova", "state.waits_proof": "Espera a prova", "state.waiting": "Vai mudar", "state.back": "Vai voltar", "state.sick": "Com problema", "state.voice_off": "Voz desligada", "state.away": "Não responde", "state.no_alpha": "Espera por você",
    "state.held": "Retido", "state.stopped": "Promoção parada", "state.error": "Precisa de você", "state.other": "Estado desconhecido",

    "reason.up_to_date": "Tem tudo de que precisa.", "reason.not_asked": "Ainda não perguntou por esta atualização. Ele consulta o servidor a cada poucos minutos.", "reason.none": "Instala sozinho depois de 30 minutos sem uso.",
    "reason.auto_off": "As atualizações automáticas estão desligadas. Aperte Instalar na entidade System dele.",
    "reason.blocked": "O conjunto não pode ser instalado aqui.", "reason.plan_failed": "O servidor não conseguiu preparar esta atualização. Ele tenta de novo sozinho.",
    "reason.installing": "Instalando agora. Ele não responde até terminar.",
    "reason.voice_off": "A voz está desligada. Ele instala quando você ligar.",
    "reason.send_packages": "O servidor está lendo o que este satélite tem.",
    "reason.ota": "Uma atualização da F.R.I.D.A.Y. vai primeiro.", "reason.refused": "Não aceitou a atualização agora. Tenta de novo em cerca de uma hora.",
    "reason.daily_limit": "Já instalou 2 atualizações hoje. A próxima fica para amanhã.",
    "reason.unhealthy": "Ele não está funcionando bem agora, então nada é instalado.",
    "reason.changed": "O servidor está escolhendo a atualização de novo.", "reason.reminder": "Espera passar um lembrete ou alarme da próxima hora.",
    "reason.owner": "Você mandou voltar. Ele volta assim que ninguém estiver falando com ele.",
    no_answer: "Sem resposta.", no_answer_since: "Sem resposta desde {when}.",
    "reason.back_away": "Volta ao conjunto anterior quando voltar a responder.",
    "reason.back_voice": "Volta ao conjunto anterior quando você ligar a voz dele.",
    "reason.fault": "Teve um problema com este conjunto e volta atrás sozinho.", "reason.other": "O servidor deu um motivo que esta página não conhece.",

    "health.ok": "Funciona bem.", "health.other": "O satélite avisa que algo não vai bem.",
    "fault.program not answering": "Sem resposta do programa do satélite.", "fault.program status": "O programa do satélite não diz como está.",
    "fault.no wake word loaded": "Sem palavra de ativação: não ouve o chamado.", "fault.no network": "Sem rede.",
    "fault.microphone not at real time": "Microfone atrasado: o som não chega a tempo.",
    "fault.voice_off": "A voz está desligada.",
    "fault.low voltage": "Fonte de energia fraca. Use a original ou troque o cabo.",
    "fault.voltage cannot be read": "Não deu para conferir a fonte de energia.", "fault.no space": "Sem espaço no cartão.",
    "fault.dpkg is in use": "Havia outra instalação em andamento.", "fault.another update is running": "Havia outra instalação em andamento.",
    "fault.an installation is pending": "Havia outra instalação sem terminar.",
    "fault.dpkg has unfinished work": "Uma instalação antiga ficou pela metade. Reiniciar o satélite conserta.",
    "fault.the last installation failed: a person must look first": "A última instalação falhou. Tire o satélite da tomada e ligue de novo.",
    "fault.dpkg-repack is missing": "Ele ainda não tem como voltar atrás.",
    "fault.apt cannot install the set": "Os pacotes não combinam entre si neste satélite.",
    "fault.no installed set to go back from": "Não há conjunto anterior para voltar.",
    "fault.the files of the way back are not there": "Os arquivos para voltar atrás não existem mais.",
    "fault.interrupted before any change": "Foi interrompido antes de mudar qualquer coisa.",
    "fault.the health check never ended": "Não voltou a funcionar bem a tempo.", "fault.lost": "A instalação não começou.",
    "fault.agent not active": "Um dos programas dele não ligou.", "fault.agent port closed": "Um dos programas dele não ligou.",
    "fault.owner": "Você mandou um satélite voltar atrás dele.", cannot_repack: "Não consegue guardar uma cópia de {name}, então não poderia voltar atrás.", fault_quote: "Mensagem do sistema: “{text}”",
    "blocked.removes": "O conjunto removeria {name}, de que este satélite precisa. Não foi instalado.",
    "blocked.changes": "O conjunto mudaria {name} antes de existir um caminho de volta. Não foi instalado.",
    "blocked.missing": "O conjunto não traz {name}, de que este satélite precisa primeiro.",
    "blocked.unsolvable": "Os pacotes não combinam entre si neste satélite. Ele espera o próximo conjunto.",
    "blocked.other": "O conjunto não pode ser instalado aqui. Ele espera o próximo.",

    newest: "Conjunto mais novo", older: "Conjuntos anteriores", closed_at: "Pronto desde {when}.",
    changes_one: "Muda 1 pacote", changes_many: "Muda {n} pacotes",
    with_security: "{n} com correção de segurança", no_security: "nenhum com correção de segurança",
    severe: "Corrige uma falha grave, por isso a prova dura 24 h e não 48 h.",
    security: "segurança", new_package: "novo", fixes_one: "corrige 1 falha conhecida", fixes_many: "corrige {n} falhas conhecidas",
    show_all: "Mostrar todos os {n} pacotes", show_less: "Mostrar menos",
    unproven: "Falhou num satélite em alpha que saiu da prova, então ninguém mais pode prová-lo.",
    doubted: "Passou na prova num satélite, mas falhou em outro.",
    left_out: "{name} ficou de fora: a fonte não entregou o arquivo certo. Ele vem num conjunto seguinte.",
    "held.failed": "{name} está retido desde {when}, porque um satélite falhou com ele. Uma versão mais nova resolve.",
    "held.no_way_back": "{name} espera desde {when}: um satélite não consegue guardar uma cópia da versão que tem agora, então não poderia voltar atrás. Os outros pacotes são instalados. O servidor tenta este de novo depois de 7 dias.",
    "held.other": "{name} está retido desde {when}.",
    "set.waiting": "Espera a prova", "set.in_proof": "Em prova", "set.stable": "Aprovado para todos os satélites",
    "set.failed": "Retido por enquanto: um satélite falhou com ele", "set.held": "Retido por enquanto",
    "set.stopped": "Parado por você", "set.stopped_with": "Parado junto com o conjunto {set}", "set.other": "Estado desconhecido",
    no_sets: "Nenhum conjunto ainda", no_sets_body: "O servidor procura atualizações a cada 6 horas. O primeiro conjunto aparece aqui.",

    "do.promote": "Promover", "do.stop": "Parar promoção", "do.resume": "Retomar", "do.go_back": "Voltar",
    "ask.promote": "O conjunto {set} vai agora para todos os satélites, sem terminar a prova. Se ele tiver um defeito, todos podem parar de funcionar no mesmo dia.",
    "ask.promote_failed": "Atenção: o conjunto {set} FALHOU num satélite. Se você promover, ele vai agora para todos os satélites, e eles também podem parar de funcionar.",
    "ask.promote_doubted": "Atenção: o conjunto {set} passou na prova num satélite, mas FALHOU em outro. Se você promover, ele vai agora para todos os satélites, e algum pode parar de funcionar.",
    "ask.stop": "O conjunto {set} não vai para mais nenhum satélite. Os seguintes com os mesmos pacotes também não chegam aos satélites em stable, mesmo os que corrigem falhas graves, até você apertar Retomar.",
    "ask.go_back": "{place} instala de novo o conjunto anterior e pode ficar fora do ar por alguns minutos. O conjunto {set} fica retido para todos os satélites até existir um mais novo.",
    "ask.go_back_away": "{place} não responde agora. O satélite instala de novo o conjunto anterior quando voltar a responder, e aí pode ficar fora do ar por alguns minutos. O conjunto {set} fica retido para todos os satélites até existir um mais novo.",
    "done.promote": "Conjunto {set} promovido. Os satélites recebem a partir de agora, quando estiverem livres. Se as atualizações automáticas estiverem desligadas, aperte Instalar em cada um.",
    "done.stop": "A promoção do conjunto {set} está parada.", "done.resume": "A promoção do conjunto {set} continua.",
    "done.go_back_away": "{place} volta ao conjunto anterior quando voltar a responder.",
    "done.go_back": "{place} volta assim que ninguém estiver falando com ele.", "done.other": "Feito.",
    "refusal.cannot_go_back": "Este satélite não pode voltar agora.",
    "refusal.installing": "Este satélite está instalando ou prestes a instalar. Tente de novo quando terminar.", "refusal.unknown_set": "O servidor não tem mais este conjunto.",
    "refusal.failed": "Este conjunto falhou e não pode ser promovido.", "refusal.stopped": "A promoção está parada. Aperte Retomar primeiro.",
    "refusal.unknown_action": "O servidor não conhece esta ação. Atualize o servidor.",
    "refusal.other": "O servidor não aceitou. Nada mudou.",

    notices: "Avisos",
    "notice.source_error": "Há mais de um dia o servidor não consegue ler uma das fontes de atualização de {place}. As atualizações dessa fonte não chegam.",
    "notice.source_error.do": "Ele tenta de novo sozinho. Se durar uma semana, a fonte pode ter mudado de endereço.",
    "notice.new_debian": "Saiu um Debian novo ({detail}), o sistema dos satélites. Eles continuam no atual, que ainda recebe atualizações.",
    "notice.new_debian.do": "Sem pressa. Para trocar, o satélite precisa de um cartão novo.",
    "notice.no_safe_moment": "{place} está há mais de 3 dias sem 30 minutos livres, e a atualização dele espera.",
    "notice.no_safe_moment.do": "Para instalar já, aperte Instalar na entidade System dele.",
    "notice.refused": "{place} recusou a atualização várias vezes.",
    "notice.refused.do": "Ele tenta de novo a cada hora. Se a causa continuar, resolva no satélite.",
    "notice.first_of_model": "{place} é o primeiro satélite do modelo dele ({detail}). Nenhum igual usou as atualizações antes.",
    "notice.first_of_model.do": "Nada a fazer. O aviso some na primeira instalação.",
    "notice.held_14_days": "{detail} está retido há 14 dias e não é instalado.",
    "notice.held_14_days.do": "Nada a fazer. Os outros pacotes seguem sem ele.",
    "notice.held_failed": "{detail} está retido há 14 dias: a versão que falhou não é instalada.",
    "notice.held_failed.do": "Nada a fazer. Ele entra quando sair uma versão mais nova.",
    "notice.held_no_way_back": "{detail} espera há 14 dias: um satélite não consegue guardar uma cópia da versão que tem agora, então não poderia voltar atrás.",
    "notice.held_no_way_back.do": "Nada a fazer. Os outros pacotes seguem sem ele, e o servidor tenta de novo sozinho.",
    "notice.search_stuck": "A busca pelo pacote que causou um problema está parada há 3 dias. Suspeitos: {detail}.",
    "notice.search_stuck.do": "Ela precisa de um satélite em alpha funcionando. Ligue um ou ponha outro em alpha.",
    "notice.other": "O servidor tem um aviso que esta página não conhece.", "notice.other.do": "Atualize a integração F.R.I.D.A.Y. para lê-lo.",
    since: "Desde {when}",

    history: "Histórico", no_history: "Nada aconteceu ainda.", all: "Todos", filter: "Mostrar o histórico de", show_older: "Mostrar mais antigos",
    "event.closed": "Conjunto {set} pronto", "event.closed_search": "Conjunto {set} pronto, para achar o pacote que causou um problema",
    "event.installed": "{place} instalou o conjunto {set}", "event.went_back": "{place} voltou atrás do conjunto {set}",
    "event.failed": "{place} parou de funcionar com o conjunto {set}", "event.refused": "{place} não começou o conjunto {set}",
    "event.fault": "{place} teve um problema com o conjunto {set}", "event.freed": "O conjunto {set} não era a causa do problema de {place}",
    "event.install_requested": "Você pediu para {place} instalar já", "event.promote": "Você promoveu o conjunto {set}",
    "event.stop": "Você parou a promoção do conjunto {set}", "event.resume": "Você retomou a promoção do conjunto {set}",
    "event.go_back": "Você mandou {place} voltar atrás do conjunto {set}", "event.other": "Aconteceu algo que esta página não conhece",

    audit: "Fora das atualizações", audit_body: "O que os satélites têm, ou não têm, e as atualizações não resolvem sozinhas.",
    "audit.missing": "Pacotes que faltam", "audit.missing.body": "O satélite precisa deles. Chegam com o próximo conjunto.",
    "audit.by_hand": "Instalados à mão", "audit.by_hand.body": "Recebem atualizações, mas um cartão novo não os traz.",
    "audit.undeclared": "Programas sem origem conhecida", "audit.undeclared.body": "Ninguém os atualiza.",

    "err.not_connected": "O servidor da F.R.I.D.A.Y. não está conectado ao Home Assistant.", "err.agent_unreachable": "O servidor não respondeu.",
    "err.not_found": "O servidor ainda não tem o System OTA. Atualize o servidor primeiro.",
    "err.unauthorized": "Só administradores podem usar esta página.", "err.invalid_format": "O servidor recusou o pedido.",
    "err.other": "Não foi possível falar com o servidor.",
  },
};

const HOUR_S = 3600;
const RAIL_MAX = 72;        // cells: a longer proof of a newer server does not fill the page
const SHORT_LIST = 8;       // a set with this many changes or fewer is shown in full
const FIRST_NORMAL = 5;     // without a security change, this many of a long list are shown
const SET_NUMBER = /^\d{4}\.\d{2}\.\d{2}(\.\d+)?$/;

const known = (key) => Object.hasOwn(TEXTS.en, key);
// The text of a key of the server, or the general text of its group.
const say = (group, key, t, vars) => t(known(`${group}.${key}`) ? `${group}.${key}` : `${group}.other`, vars);
export const list = (value) => (Array.isArray(value) ? value.filter((v) => v !== null && v !== undefined) : []);

// ---- names, dates, faults ----

export function placeOf(satId, view, t) {
  const target = list(view?.targets).find((s) => s.sat_id === satId);
  return target?.room || target?.name || t("some_satellite");
}

export function dateText(seconds, language) {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds <= 0) return "";
  // the format of the person's own region ("en-GB" is not "en"); a month in letters, because 01/08 has two meanings
  return new Date(seconds * 1000).toLocaleString(language || "en",
    { day: "2-digit", month: pickLanguage(language) === "en" ? "short" : "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
}

// The satellites and the package tools give errors in English. The ones of our own code have a text; another one is
// quoted, because it is the only thing that tells what happened.
export function faultText(error, t) {
  const text = String(error ?? "").trim();
  if (!text) return "";
  const [, name] = /^cannot repack (\S+)$/.exec(text) ?? [];
  if (name) return t("cannot_repack", { name });
  return known(`fault.${text}`) ? t(`fault.${text}`) : t("fault_quote", { text });
}

export function healthText(health, t) {
  if (health === "ok") return t("health.ok");
  return known(`fault.${health}`) ? t(`fault.${health}`) : t("health.other");
}

// "removes:pipewire" -> a sentence. What apt says is quoted after it.
export function blockedText(blocked, t) {
  const [, kind, detail] = /^(\w+):([\s\S]*)$/.exec(String(blocked ?? "")) ?? [null, "other", ""];
  const text = say("blocked", kind, t, { name: detail });
  return kind === "unsolvable" && detail ? `${text} ${faultText(detail, t)}` : text;
}

export const reasonText = (reason, t) => (reason === "" ? t("reason.none") : say("reason", reason, t));
export const stateText = (state, t) => say("state", state, t);
export const channelText = (channel, t) => say("channel", channel, t);

// ---- proof ----

const hours = (proof) => {
  const total = Math.max(1, Math.round((Number(proof?.total_s) || 0) / HOUR_S));
  return { total, done: Math.min(total, Math.max(0, Math.floor((Number(proof?.done_s) || 0) / HOUR_S))) };
};
export const proofText = (proof, t) => t("proof", hours(proof));

// One cell for each hour of the proof: true = that hour is done.
export function proofCells(proof) {
  const { total, done } = hours(proof);
  const n = Math.min(total, RAIL_MAX);
  return Array.from({ length: n }, (_, i) => i < Math.floor((done / total) * n + 1e-9));
}

// ---- sets ----

// The sets that the owner stopped, each once. A later set names the one that stops it, so an old stop is never lost.
export const stoppedBy = (view) => [...new Set(list(view?.sets).map((s) => s.stopped_by).filter(Boolean))];

export function setStateText(set, t) {
  if (set.state === "stopped" && set.stopped_by && set.stopped_by !== set.number) return t("set.stopped_with", { set: set.stopped_by });
  return say("set", set.state, t);
}

const open = (set) => set.state === "waiting" || set.state === "in_proof";
// The server says if it would accept Promote (an older one does not). An approved set has nothing to promote.
const canPromote = (set) => (typeof set.can_promote === "boolean" ? set.can_promote && set.state !== "stable" : open(set));
export const actionsOfSet = (set) => [...(canPromote(set) ? ["promote"] : []), ...(open(set) ? ["stop"] : [])];
// It failed on a satellite, and the owner can let it pass: "unproven" = that one is gone and nobody proved the set,
// "doubted" = another satellite proved it. "" = any other set.
export const ownRisk = (set) => (set.can_promote === true && { failed: "unproven", held: "doubted" }[set.state]) || "";

// Security changes first. A long list shows them and hides the others behind a button.
export function splitChanges(changes) {
  const sorted = list(changes).sort((a, b) => Boolean(b.security) - Boolean(a.security) || String(a.name).localeCompare(String(b.name), "en"));
  if (sorted.length <= SHORT_LIST) return { first: sorted, rest: [] };
  const cut = sorted.filter((c) => c.security).length || FIRST_NORMAL;
  return { first: sorted.slice(0, cut), rest: sorted.slice(cut) };
}

export function changesSummary(changes, t) {
  const n = list(changes).length;
  const security = list(changes).filter((c) => c.security).length;
  return `${t(n === 1 ? "changes_one" : "changes_many", { n })}, ${security ? t("with_security", { n: security }) : t("no_security")}.`;
}

// ---- satellites ----

// `reason` is what the server answered last, or why the satellite goes back. When nothing is left to install it is old.
const pending = (target) => target.state !== "current";
const goesBack = (target) => pending(target) && target.state !== "error" && ["owner", "fault"].includes(target.reason);
// The server tells when a satellite gives no answer (an older server does not). Its health and voice are old news then.
const away = (target) => target.away === true;
const voiceOff = (target) => pending(target) && !away(target) && target.state !== "error" && (target.health === "voice_off" || target.reason === "voice_off");

// It does not work well, and only a person can change that: a way back can cure it, and `error` has its own text.
// An installation restarts the program, so a bad health is normal until it ends.
const badHealth = (target) => Boolean(target.health) && !["ok", "voice_off"].includes(target.health)
  && !(target.reason === "installing" && target.state !== "error");
const sick = (target) => target.state !== "error" && !away(target) && !goesBack(target)
  && (badHealth(target) || pending(target) && target.reason === "unhealthy");
const awayText = (target, t, language) => {
  const when = dateText(target.last_seen, language);
  return when ? t("no_answer_since", { when }) : t("no_answer");
};
const sickText = (target, t) => (badHealth(target) ? healthText(target.health, t) : t("health.other"));

// The server says "held" also for a satellite that only waits for the owner's stop, and "in_proof" also for one that
// only waits for the proof of another.
export function stateOf(target, view) {
  const stops = stoppedBy(view);
  if (away(target) && target.state !== "error") return "away";
  if (goesBack(target)) return "back";
  if (target.state === "current" && sick(target)) return "sick";
  if (target.state === "waiting" && voiceOff(target)) return "voice_off";
  if (target.state === "waiting" && target.reason === "auto_off") return "no_alpha";   // the same words: it waits for you
  if (target.state === "held" && list(target.held).some((h) => stops.includes(h))) return "stopped";
  return target.state === "in_proof" && target.channel === "stable" ? "waits_proof" : target.state;
}

// Why a satellite does not have the update yet; "" = there is nothing to say.
function whyText(target, t) {
  const { state, reason } = target;
  if (goesBack(target)) return t(away(target) ? "reason.back_away" : voiceOff(target) ? "reason.back_voice" : `reason.${reason}`);
  if (away(target)) return "";
  if (voiceOff(target)) return t("reason.voice_off");
  if (sick(target) || !pending(target) || state === "error") return "";
  if (state === "waiting" && reason === "up_to_date") return t("reason.not_asked");   // the answer is older than the set
  if (!reason) return state === "waiting" ? t("reason.none") : "";
  return reason === "up_to_date" ? "" : reasonText(reason, t);
}

const TONES = { current: "ok", in_proof: "proof", waits_proof: "proof", waiting: "proof", back: "proof", no_alpha: "you", voice_off: "you",
  held: "held", stopped: "stopped", error: "error" };

// One satellite in the list: {tone, word, lines: [{text, strong}]}.
export function satelliteText(target, view, t, language) {
  const state = stateOf(target, view);
  const lines = [];
  if (away(target)) lines.push({ text: awayText(target, t, language), strong: true });
  else if (badHealth(target) || sick(target)) lines.push({ text: sickText(target, t), strong: true });
  if (target.blocked) lines.push({ text: blockedText(target.blocked, t) });
  if (!target.blocked || goesBack(target)) lines.push({ text: whyText(target, t) });
  if (list(target.held).length) lines.push({ text: heldText(target.held, t) });
  const word = stateText(state, t);
  return { tone: sick(target) ? "you" : TONES[state] ?? "idle", lines: lines.filter((l) => l.text),
    word: target.proof && ["in_proof", "waits_proof"].includes(state) ? `${word}, ${proofText(target.proof, t)}` : word };
}

export const heldText = (held, t) => t("held_here", {
  items: list(held).map((h) => (SET_NUMBER.test(h) ? t("set_name", { set: h }) : h)).join(", ") });

// Why a package is held: "failed" (the reason is the error of the satellite), "no_way_back", or "other" for a key that
// this page does not know. An error has spaces or is one of ours; a key has underscores.
function holdKind(reason) {
  if (reason === "no_way_back") return reason;
  return !reason || !known(`fault.${reason}`) && /^\w*_\w*$/.test(reason) ? "other" : "failed";
}

export function heldPackageText(held, t, language) {
  const kind = holdKind(held.reason);
  const name = [held.name, kind === "no_way_back" ? "" : held.version].filter(Boolean).join(" ");
  const text = t(`held.${kind}`, { name, when: dateText(held.since, language) });
  return kind === "failed" ? `${text} ${faultText(held.reason, t)}` : text;
}

// ---- notices ----

const NEEDS_YOU = ["no_safe_moment", "refused", "search_stuck"];   // the others end or go on by themselves

export function noticeText(notice, view, t) {
  let kind = known(`notice.${notice.kind}`) ? notice.kind : "other";
  if (kind === "held_14_days") {      // the notice has only the name; the sets have the reason
    const held = list(view?.sets).flatMap((s) => list(s.held)).find((h) => h.name === notice.detail);
    const why = holdKind(held?.reason);
    if (why !== "other") kind = `held_${why}`;
  }
  const vars = { place: placeOf(notice.sat_id, view, t), detail: notice.detail ?? "" };
  return {
    text: t(`notice.${kind}`, vars), what: t(`notice.${kind}.do`, vars), needsYou: NEEDS_YOU.includes(kind),
    detail: ["source_error", "refused"].includes(kind) ? faultText(notice.detail, t) : "",
  };
}

// ---- the verdict: is all current, and does something wait for me? ----
// Two questions, and each one looks at every satellite, set and notice:
// 1. requests(): what a person must do. The first one is the title, the others are drawn under it, so none is hidden.
// 2. situation(): what goes on by itself. It is the title only when there is no request.

const STATES = ["error", "no_alpha", "held", "waiting", "in_proof", "current"];
const SET_STATES = ["failed", "stopped", "held", "stable", "in_proof", "waiting"];
const openSet = (view) => list(view?.sets).find((s) => open(s) && canPromote(s));
// `sets` is newest first; a satellite without a set, or with one that is not in the list, has an older one.
const isNewer = (set, target, view) => {
  const sets = list(view?.sets);
  return !sets.slice(0, sets.indexOf(set) + 1).some((n) => n.number === target.set);
};
// The newest set that only the owner can let pass, while a satellite still waits for it.
const riskySet = (view) => list(view?.sets).find((n) => ownRisk(n)
  && list(view?.targets).some((s) => pending(s) && isNewer(n, s, view)));

// What a person must do, the most urgent first: [{tone, title, body, action}].
function requests(view, t) {
  const targets = list(view?.targets);
  const some = (tone, key, vars = {}, action = null) => ({ tone, title: t(`verdict.${key}`, vars), body: t(`verdict.${key}.body`, vars), action });
  const each = (test, tone, key, vars = () => ({})) => targets.filter(test)
    .map((s) => some(tone, key, { place: placeOf(s.sat_id, view, t), ...vars(s) }));
  const next = openSet(view);
  return [
    ...each((s) => s.state === "error", "error", "error"),
    ...(targets.some((s) => s.state === "no_alpha")
      ? [some("you", "no_alpha", {}, next ? { action: "promote", set: next.number } : null)] : []),
    ...(targets.some((s) => pending(s) && s.state !== "error" && s.reason === "auto_off") ? [some("you", "auto_off")] : []),
    ...each(sick, "you", "sick", (s) => ({ fault: sickText(s, t) })),
    // the voice off stops an installation, a way back and the proof of an alpha
    ...each((s) => voiceOff(s) && (goesBack(s) || s.state === "waiting" || s.state === "in_proof" && s.channel === "alpha"), "you", "voice_off"),
    ...stoppedBy(view).map((n) => some("stopped", "stopped", { set: n }, { action: "resume", set: n })),
  ];
}

// Whether something can wait for a person that the server did not say, or said with a key that this page does not know.
function unsure(view) {
  const targets = list(view?.targets);
  const sets = list(view?.sets);
  const unproved = openSet(view);
  return sets.some((s) => !SET_STATES.includes(s.state))
    || list(view?.notices).some((n) => !known(`notice.${n.kind}`))
    || targets.some((s) => !STATES.includes(s.state)
      || pending(s) && s.reason && !known(`reason.${s.reason}`)
      || s.state === "waiting" && s.reason === "up_to_date"          // with automatic updates off it needs the button
      || away(s)                                                     // nobody knows how it is
      || voiceOff(s)                                                 // one that has a request does not come here
      // "held" hides a newer set that nobody proves
      || s.state === "held" && !targets.some((a) => a.channel === "alpha") && unproved && isNewer(unproved, s, view));
}

const backs = (view, t) => list(view?.targets).filter(goesBack).map((s) => ({
  tone: "proof", title: t("verdict.back", { place: placeOf(s.sat_id, view, t) }),
  body: t(away(s) ? "verdict.back.body_away" : voiceOff(s) ? "verdict.back.body_voice" : "verdict.back.body"), action: null }));

const silent = (view, t, language) => list(view?.targets).filter((s) => away(s) && s.state !== "error").map((s) => ({
  tone: "idle", title: t("verdict.away_sat", { place: placeOf(s.sat_id, view, t) }),
  body: t("verdict.away_sat.body", { since: awayText(s, t, language) }), action: null }));

function situation(view, t) {
  const targets = list(view?.targets);
  const make = (tone, key, body = t(`verdict.${key}.body`), proof = null) => ({ tone, title: t(`verdict.${key}`), body, action: null, proof });
  if (!targets.length) return make("idle", "empty");
  if (targets.some((s) => !STATES.includes(s.state))) return make("idle", "other");
  const having = (state) => targets.filter((s) => s.state === state);
  const alone = riskySet(view);
  if (alone && !having("waiting").length && !having("in_proof").length) {
    return { ...make("held", ownRisk(alone), t(`verdict.${ownRisk(alone)}.body`, { set: alone.number })), action: { action: "promote", set: alone.number } };
  }
  if (having("held").length) return make("held", "held");
  const waiting = having("waiting");
  if (waiting.length) {
    const free = waiting.filter((s) => !s.reason);
    if (free.length === waiting.length) return make("proof", "waiting");
    const key = waiting.some((s) => s.reason === "installing") ? "installing" : free.length ? "waiting" : "delayed";
    return make("proof", key, waiting.map((s) => `${placeOf(s.sat_id, view, t)}: ${whyText(s, t)}`).join(" "));
  }
  const proving = having("in_proof").filter((s) => s.proof);
  if (having("in_proof").length) {
    const first = proving.filter((s) => s.channel === "alpha").sort((a, b) => b.proof.done_s - a.proof.done_s)[0];
    return make("proof", "in_proof", first ? t("verdict.in_proof.body", { place: placeOf(first.sat_id, view, t) }) : t("verdict.in_proof.body_none"),
      (first ?? proving[0])?.proof ?? null);
  }
  return list(view.notices).some((n) => n.kind === "source_error") ? make("idle", "source") : make("ok", "current");
}

// {tone, title, body, action, proof, more, waits}. `more` = the blocks under the title. `waits` = something waits for the
// person: true, false, or null when the page cannot tell. Only false lets it say "nothing waits for you".
export function verdict(view, t, language) {
  const asked = requests(view, t);
  const going = [...silent(view, t, language), ...backs(view, t)];
  const notices = list(view?.notices).filter((n) => NEEDS_YOU.includes(n.kind)).length;
  const [top, ...more] = [...asked, ...going, ...(asked.length || going.length ? [] : [situation(view, t)])];
  const waits = asked.length || notices || riskySet(view) ? true : unsure(view) ? null : false;
  const last = notices ? t(notices > 1 ? "notices_wait" : "notice_waits", { n: notices }) : waits === false ? t("nothing_waits") : "";
  const tone = notices && !asked.length ? "you" : waits === null && top.tone === "ok" ? "idle" : top.tone;
  return { proof: null, ...top, tone, body: [top.body, last].filter(Boolean).join(" "), more, waits };
}

// ---- actions ----

export function actionMessage({ action, set, sat_id }) {
  return { type: "friday/system_ota/action", action, set, ...(sat_id ? { sat_id } : {}) };
}

// A satellite that gives no answer goes back only when it answers again: "go_back_away" has its own texts.
// A set that failed on a satellite has its own question.
function textKey({ action, set, sat_id }, view) {
  if (action === "go_back" && list(view?.targets).some((s) => s.sat_id === sat_id && away(s))) return "go_back_away";
  const risk = action === "promote" && ownRisk(list(view?.sets).find((s) => s.number === set) ?? {});
  return risk ? { unproven: "promote_failed", doubted: "promote_doubted" }[risk] : action;
}

export const askText = (ask, view, t) => t(`ask.${textKey(ask, view)}`, { set: ask.set, place: placeOf(ask.sat_id, view, t) });

// The server answers 200 with `ok`, or with the reason why it did nothing. `view` = the page when the person pressed.
export function resultText(result, action, view, t) {
  if (!result?.ok) return say("refusal", result?.error, t);
  const key = textKey(action, view);
  return say("done", known(`done.${key}`) ? key : action.action, t, { set: action.set, place: placeOf(action.sat_id, view, t) });
}

// Whether the view still offers what a person is asked to confirm.
export function stillOffered({ action, set, sat_id }, view) {
  if (action === "go_back") return list(view?.targets).some((s) => s.sat_id === sat_id && s.can_go_back && s.set === set);
  return list(view?.sets).some((s) => s.number === set && actionsOfSet(s).includes(action));
}

export const errorText = (err, t) => say("err", err?.code, t);

// ---- history ----

export function eventText(event, view, t) {
  const key = event.result === "closed" && event.trigger === "search" ? "closed_search" : event.result;
  return say("event", key, t, { set: event.set ?? "", place: placeOf(event.sat_id, view, t) });
}
