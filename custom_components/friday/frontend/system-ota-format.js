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

    "verdict.current": "Everything is up to date", "verdict.current.body": "The satellites have the latest updates.",
    "verdict.in_proof": "An update is in proof",
    "verdict.in_proof.body": "{place} uses it first. If all goes well, the other satellites get it at the end of the proof.",
    "verdict.in_proof.body_none": "It goes on by itself when the proof ends.",
    "verdict.waiting": "An update is about to be installed",
    "verdict.waiting.body": "Each satellite installs by itself after 30 minutes without use.",
    "verdict.back": "A satellite is about to go back", "verdict.back.body": "{place} goes back to its previous set as soon as nobody is talking to it.",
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
    "state.current": "Up to date", "state.in_proof": "In proof", "state.waits_proof": "Waits for the proof", "state.waiting": "About to change", "state.no_alpha": "Waits for you",
    "state.held": "Held", "state.stopped": "Promotion stopped", "state.error": "Needs you", "state.other": "Unknown state",

    "reason.up_to_date": "It has everything it needs.", "reason.none": "Installs by itself after 30 minutes without use.",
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
    "reason.fault": "It had a fault with this set, and goes back by itself.", "reason.other": "The server is taking care of it.",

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
    "fault.owner": "You told a satellite to go back from it.", fault_quote: "System message: “{text}”",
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
    left_out: "{name} was left out: its source did not deliver the right file. The server tries again.",
    held_package: "{name} {version} is held since {when}, because a satellite failed with it. A newer version ends that.",
    "set.waiting": "Waits for its proof", "set.in_proof": "In proof", "set.stable": "Approved for all satellites",
    "set.failed": "Failed: no satellite gets it", "set.held": "Held for all until there is a newer set",
    "set.stopped": "Stopped by you", "set.stopped_with": "Stopped together with set {set}", "set.other": "Unknown state",
    no_sets: "No set yet", no_sets_body: "The server looks for updates every 6 hours. The first set shows up here.",

    "do.promote": "Promote", "do.stop": "Stop the promotion", "do.resume": "Resume", "do.go_back": "Go back",
    "ask.promote": "Set {set} goes to all satellites now, without the end of its proof. If it has a fault, all of them can stop working on the same day.",
    "ask.stop": "Set {set} goes to no other satellite. The later sets with the same packages do not reach the stable satellites either, also when they fix a severe flaw, until you press Resume.",
    "ask.go_back": "{place} installs the previous set again and can be out of service for some minutes. Set {set} is then held for all satellites until there is a newer one.",
    "done.promote": "Set {set} promoted. Each satellite installs it after 30 minutes without use.",
    "done.stop": "The promotion of set {set} is stopped.", "done.resume": "The promotion of set {set} goes on.",
    "done.go_back": "{place} goes back as soon as nobody is talking to it.", "done.other": "Done.",
    "refusal.cannot_go_back": "This satellite cannot go back now.", "refusal.unknown_set": "The server no longer has this set.",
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
    "notice.held_14_days": "{detail} has been held for 14 days: the version that failed is not installed.",
    "notice.held_14_days.do": "Nothing to do. It comes in when there is a newer version.",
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

    "verdict.current": "Tudo em dia", "verdict.current.body": "Os satélites têm as últimas atualizações.",
    "verdict.in_proof": "Uma atualização está em prova",
    "verdict.in_proof.body": "{place} usa primeiro. Se correr tudo bem, os outros satélites recebem no fim da prova.",
    "verdict.in_proof.body_none": "Ela segue sozinha quando a prova terminar.",
    "verdict.waiting": "Uma atualização vai ser instalada",
    "verdict.waiting.body": "Cada satélite instala sozinho depois de 30 minutos sem uso.",
    "verdict.back": "Um satélite vai voltar atrás", "verdict.back.body": "{place} volta ao conjunto anterior assim que ninguém estiver falando com ele.",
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
    "state.current": "Em dia", "state.in_proof": "Em prova", "state.waits_proof": "Espera a prova", "state.waiting": "Vai mudar", "state.no_alpha": "Espera por você",
    "state.held": "Retido", "state.stopped": "Promoção parada", "state.error": "Precisa de você", "state.other": "Estado desconhecido",

    "reason.up_to_date": "Tem tudo de que precisa.", "reason.none": "Instala sozinho depois de 30 minutos sem uso.",
    "reason.auto_off": "As atualizações automáticas estão desligadas. Aperte Instalar na entidade System dele.",
    "reason.blocked": "O conjunto não pode ser instalado aqui.", "reason.plan_failed": "O servidor não conseguiu preparar esta atualização. Ele tenta de novo sozinho.",
    "reason.installing": "Instalando agora. Ele não responde até terminar.",
    "reason.voice_off": "A voz está desligada. Ele instala quando você ligar.",
    "reason.send_packages": "O servidor está lendo o que este satélite tem.",
    "reason.ota": "Uma atualização da F.R.I.D.A.Y. vai primeiro.", "reason.refused": "Ele não aceitou a atualização agora. Tenta de novo em cerca de uma hora.",
    "reason.daily_limit": "Ele já instalou 2 atualizações hoje. A próxima fica para amanhã.",
    "reason.unhealthy": "Ele não está funcionando bem agora, então nada é instalado.",
    "reason.changed": "O servidor está escolhendo a atualização de novo.", "reason.reminder": "Espera passar um lembrete ou alarme da próxima hora.",
    "reason.owner": "Você mandou voltar. Ele volta assim que ninguém estiver falando com ele.",
    "reason.fault": "Teve um problema com este conjunto e volta atrás sozinho.", "reason.other": "O servidor está cuidando disso.",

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
    "fault.owner": "Você mandou um satélite voltar atrás dele.", fault_quote: "Mensagem do sistema: “{text}”",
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
    left_out: "{name} ficou de fora: a fonte não entregou o arquivo certo. O servidor tenta de novo.",
    held_package: "{name} {version} está retido desde {when}, porque um satélite falhou com ele. Uma versão mais nova resolve.",
    "set.waiting": "Espera a prova", "set.in_proof": "Em prova", "set.stable": "Aprovado para todos os satélites",
    "set.failed": "Falhou: nenhum satélite recebe", "set.held": "Retido para todos até existir um mais novo",
    "set.stopped": "Parado por você", "set.stopped_with": "Parado junto com o conjunto {set}", "set.other": "Estado desconhecido",
    no_sets: "Nenhum conjunto ainda", no_sets_body: "O servidor procura atualizações a cada 6 horas. O primeiro conjunto aparece aqui.",

    "do.promote": "Promover", "do.stop": "Parar promoção", "do.resume": "Retomar", "do.go_back": "Voltar",
    "ask.promote": "O conjunto {set} vai agora para todos os satélites, sem terminar a prova. Se ele tiver um defeito, todos podem parar de funcionar no mesmo dia.",
    "ask.stop": "O conjunto {set} não vai para mais nenhum satélite. Os seguintes com os mesmos pacotes também não chegam aos satélites em stable, mesmo os que corrigem falhas graves, até você apertar Retomar.",
    "ask.go_back": "{place} instala de novo o conjunto anterior e pode ficar fora do ar por alguns minutos. O conjunto {set} fica retido para todos os satélites até existir um mais novo.",
    "done.promote": "Conjunto {set} promovido. Cada satélite instala depois de 30 minutos sem uso.",
    "done.stop": "A promoção do conjunto {set} está parada.", "done.resume": "A promoção do conjunto {set} continua.",
    "done.go_back": "{place} volta assim que ninguém estiver falando com ele.", "done.other": "Feito.",
    "refusal.cannot_go_back": "Este satélite não pode voltar agora.", "refusal.unknown_set": "O servidor não tem mais este conjunto.",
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
    "notice.held_14_days": "{detail} está retido há 14 dias: a versão que falhou não é instalada.",
    "notice.held_14_days.do": "Nada a fazer. Ele entra quando sair uma versão mais nova.",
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
  const lang = pickLanguage(language);
  return new Date(seconds * 1000).toLocaleString(lang,
    { day: "2-digit", month: lang === "en" ? "short" : "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
}

// The satellites and the package tools give errors in English. The ones of our own code have a text; another one is
// quoted, because it is the only thing that tells what happened.
export function faultText(error, t) {
  const text = String(error ?? "").trim();
  if (!text) return "";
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

export const actionsOfSet = (set) => (set.state === "waiting" || set.state === "in_proof" ? ["promote", "stop"] : []);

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

// The server says "held" also for a satellite that only waits for the owner's stop, and "in_proof" also for one that
// only waits for the proof of another.
export function stateOf(target, view) {
  const stops = stoppedBy(view);
  if (target.state === "held" && list(target.held).some((h) => stops.includes(h))) return "stopped";
  return target.state === "in_proof" && target.channel === "stable" ? "waits_proof" : target.state;
}

export const heldText = (held, t) => t("held_here", {
  items: list(held).map((h) => (SET_NUMBER.test(h) ? t("set_name", { set: h }) : h)).join(", ") });

// ---- notices ----

const NEEDS_YOU = ["no_safe_moment", "refused", "search_stuck"];   // the others end or go on by themselves

export function noticeText(notice, view, t) {
  const kind = known(`notice.${notice.kind}`) ? notice.kind : "other";
  const vars = { place: placeOf(notice.sat_id, view, t), detail: notice.detail ?? "" };
  return {
    text: t(`notice.${kind}`, vars), what: t(`notice.${kind}.do`, vars), needsYou: NEEDS_YOU.includes(kind),
    detail: ["source_error", "refused"].includes(kind) ? faultText(notice.detail, t) : "",
  };
}

// ---- the verdict: is all current, and does something wait for me? ----

const WORST_FIRST = ["error", "no_alpha", "held", "waiting", "in_proof", "current"];

// {tone, title, body, waits, action, proof}. `action` = the one button that the state asks for.
export function verdict(view, t) {
  const targets = list(view?.targets);
  const names = (some) => [...new Set(some.map((s) => placeOf(s.sat_id, view, t)))].join(", ");
  const having = (state) => targets.filter((s) => s.state === state);
  const stops = stoppedBy(view);
  const asking = list(view?.notices).filter((n) => NEEDS_YOU.includes(n.kind)).length;
  const make = (tone, key, { body = `verdict.${key}.body`, vars = {}, waits = false, ...more } = {}) => {
    const last = asking ? t(asking > 1 ? "notices_wait" : "notice_waits", { n: asking }) : waits ? "" : t("nothing_waits");
    return { tone, title: t(`verdict.${key}`, vars), body: [t(body, vars), last].filter(Boolean).join(" "),
      waits: waits || asking > 0, action: null, proof: null, ...more };
  };
  if (having("error").length) return make("error", "error", { vars: { place: names(having("error")) }, waits: true });
  if (stops.length) return make("stopped", "stopped", { vars: { set: stops[0] }, waits: true, action: { action: "resume", set: stops[0] } });
  if (!targets.length) return make("idle", "empty");
  const state = targets.some((s) => !WORST_FIRST.includes(s.state)) ? "other" : WORST_FIRST.find((s) => having(s).length);
  if (state === "no_alpha") {
    const open = list(view.sets).find((s) => actionsOfSet(s).includes("promote"));
    return make("you", "no_alpha", { waits: true, action: open ? { action: "promote", set: open.number } : null });
  }
  if (state === "waiting") {
    if (having(state).some((s) => s.reason === "auto_off")) return make("you", "auto_off", { waits: true });
    const back = having(state).filter((s) => ["owner", "fault"].includes(s.reason));
    return back.length ? make("proof", "back", { vars: { place: names(back) } }) : make("proof", "waiting");
  }
  if (state === "in_proof") {
    const first = having(state).filter((s) => s.channel === "alpha" && s.proof).sort((a, b) => b.proof.done_s - a.proof.done_s)[0];
    const proof = (first ?? having(state).find((s) => s.proof))?.proof ?? null;
    return make("proof", "in_proof", first ? { vars: { place: placeOf(first.sat_id, view, t) }, proof } : { body: "verdict.in_proof.body_none", proof });
  }
  return make({ current: "ok", held: "held" }[state] ?? "held", state);
}

// ---- actions ----

export function actionMessage({ action, set, sat_id }) {
  return { type: "friday/system_ota/action", action, set, ...(sat_id ? { sat_id } : {}) };
}

export const askText = ({ action, set, sat_id }, view, t) => t(`ask.${action}`, { set, place: placeOf(sat_id, view, t) });

// The server answers 200 with `ok`, or with the reason why it did nothing.
export function resultText(result, { action, set, place = "" } = {}, t) {
  return result?.ok ? say("done", action, t, { set, place }) : say("refusal", result?.error, t);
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
