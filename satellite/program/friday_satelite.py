"""friday-satelite: liga Jabra, palavra, maestro e conexão (spec 2026-10-05). Serviço systemd na Pi.
Registro: uma linha JSON por abertura no journald (sem áudio, nunca)."""
import asyncio, collections, datetime, glob, json, math, os, secrets, shutil, signal, subprocess, sys, tempfile, threading, time, urllib.parse, urllib.request, wave
import aiohttp
import numpy as np
import oww_light
oww_light.install()  # antes do openwakeword: sem o scikit-learn do verificador no processo que escuta (Tarefa 3)
from openwakeword.model import Model
from openwakeword.vad import VAD
import ambiente
from announce_player import AnnouncePlayer
import cadastro
import end_vad
import speech_front
import contexto as ctxmod
import volume_inicial
from ducking import MusicDucker, SENDSPIN_STATUS, sendspin_playing, should_duck
import comandos
import configuracao as cfgmod
from arbitragem import ESPERA_DISPUTA_S, ClienteDisputa, novo_claim_id
from conexao import ConexaoFriday
from detectores import (DetectorBotaoTelefone, DetectorFala, DetectorMudo, DetectorPalavra, DetectorQuemChamou, EnergiaFeixes,
                        EpisodioVerificador, JanelaPi, OuvidoDoisFeixes, RejeicaoEpisodio, ResumoDoisFeixes,
                        MedidorEco, r1, PicoDaFala, escolher_acao, notas_simples, portao_eco, rms_dbfs, trecho_do_episodio)
from hardware import AltoFalante, Anel, Captura, CapturaDupla, TeclasVolume
from maestro import Ajustes, Maestro
from taxa_captura import TaxaCaptura
from turno_protocolo import PARA_APOS as PROTO_PARA_APOS, PARA_APOS_CARENCIA, PROPOSTA_APOS, PROPOSTA_CADA, ProtocoloTurnos
import conversation_channel
import music_wake
import mic_sets
import palavra_modelo
import verificador as vfmod
import oww_patch  # 01/12: corte só da cauda no melspectrograma (spec satellite-capture-realtime)
from leitor_fila import LeitorFila, LimitaReset  # 01/12: leitura do microfone em thread própria (spec satellite-capture-realtime)
import limiar_diario as ld
import placa
import sons
import xvf_link
import doa
import escuta
import feixe_escuta
import fusao
import ouvinte as ouvinte_mod
import resumo_hora
from ativacao_detalhes import payload as payload_ativacao
import negativos
import palavras as pw
import net_recovery
import porta_local
import registro_palavra
import ring
from emissor import Emissor
import timers as tm
from whisper import noise_floor_rms, whisper_ratio_db
from room_floor import RoomFloor, amplify, is_quiet
import volume as vol
import escala
from mixer_fino import MixerFino

# spec 2026-11-16 (final review): during the <=0.3 s claim wait these events make the word stale, even if the
# conversation then closed; a conversation closing by itself (bot, idle) still lets the won word open a new one.
EVENTOS_QUE_ENVELHECEM_A_PALAVRA = ("botao", "mudo", "timer_venceu")
ESTADOS_DE_CONVERSA = ("conectando", "ouvindo", "cortada", "aguardando")
PEDACOS_JANELA_PALAVRA = 25  # ~2 s: a janela que a razão do sussurro, o piso de ruído e as gravações sempre usaram
# Buffer da pré-gravação (final review 16/11): a maior pré-gravação que a config aceita (+4 pedaços da detecção), mais a
# espera do veredito da disputa, mais 2 de folga (a espera medida passa um pouco de 0,3 s). 2 s -> 25 + 4 + 4 + 2 = 35.
PEDACOS_RECENTES = int(cfgmod.PRE_GRAVACAO_MAX_S / 0.08) + 4 + math.ceil(ESPERA_DISPUTA_S / 0.08) + 2
CFG = "/etc/friday-satelite/config.json"
ID = "/etc/friday-satelite/id"
SONS = "/home/jose/satelite/sons"
TIMERS = "/home/jose/satelite/estado/timers.json"  # spec 2026-10-12 §2: sobrevive a reinício
CALIBRACAO = "/home/jose/satelite/estado/calibracao.wav"  # Tarefa 13: 60 s do canal 0 para a checagem de voz
CALIBRACAO_QUADROS = 750  # 750 quadros de 80 ms = 60 s
CALIBRACAO_SEGUNDOS = 60
LIMIAR_ESTADO = "/home/jose/satelite/estado/limiar_palavra.json"  # Task 11b: aviso de pouco som da sala já dado
LIMIAR_DIARIO_ESTADO = "/home/jose/satelite/estado/limiar_diario.json"  # passo da manhã: {palavra: último dia resolvido}
DIRECOES = "/home/jose/satelite/estado/direcoes.ndjson"  # two-beam: where the callers said the word (7 days, for the TV calibration)
TIMER_VOZ = os.environ.get("FRIDAY_TIMER_VOICE_DIR", "/home/jose/timer_voz")  # spec 2026-11-24: <id>.wav do aviso de cada timer
# spec 2026-11-24: o aviso genérico de timer vem junto do programa (imagem e OTA), nunca depende do que o bot mandou
TIMER_GENERICO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sons", "timer_generico.wav")
ANUNCIOS = os.environ.get("FRIDAY_ANNOUNCE_DIR", "/home/jose/anuncios")  # spec 2026-11-20: <id>.wav, apagado depois
# spec 2026-12-23: o player de anúncios do próprio programa e o servidor de anúncios do gateway
PASTA_PLAYER_ANUNCIOS = "/home/jose/announce-player"
BINARIO_PLAYER_ANUNCIOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin", "friday-announce-player")
PORTA_STREAM_ANUNCIOS = 8937
ANUNCIO_ESPERA_INICIO_S = 4.0  # sem o início até aqui, o satélite toca o próprio arquivo
ANUNCIO_FOLGA_FIM_S = 5.0  # somado a campainha + fala: limite do fim do stream
ANUNCIO_FOLGA_ARQUIVO_S = 1.0  # somado a campainha + fala: tempo do player parado sobre um arquivo
ANUNCIO_CORTE_S = 5.0
MODELO_VERIFICADOR = "/home/jose/modelos/friday_verificador.pkl"  # spec 2026-10-15 D13
# D16: sem os WAVs das falas da aprendizagem, a Pi usa os sons de sempre
ESPERAS_AVISO_INTERROMPIDO = (10, 30, 60, 120, 300, 600)  # s antes de cada tentativa de avisar o que se perdeu
SONS_RESERVA = {"intro": "inicio", "mudar_lugar": "inicio", "fala_livre": "inicio", "fim": "fim", "cancelada": "erro"}


def para_apos_de(cfg: dict) -> int:
    """Pedaços de 80 ms sem fala que fecham a fala (pausa de fim de fala ajustável); lido a cada pedaço, a quente."""
    return max(1, round(cfg.get("end_of_speech_pause_s", 0.8) / 0.08))


def _arred(valor):
    return None if valor is None else round(valor, 2)


def _tenth(valor):
    return None if valor is None else round(valor, 1)


TAXA_GRACA_S = 12.0  # depois do parada, a taxa de captura não conta por esse tempo (uma janela de 10 s + margem)


def _announced_direction_path():
    """Next to the direction history (computed at call time: tests move escuta.ARQUIVO)."""
    return os.path.join(os.path.dirname(os.path.expanduser(escuta.ARQUIVO)), "listen_beam_announced.json")


def _load_announced_direction():
    """Last direction told to the owner, in degrees, or None. A missing file is silent; an unreadable one prints."""
    try:
        with open(_announced_direction_path()) as f:
            deg = json.load(f)["deg"]
        if isinstance(deg, bool) or not math.isfinite(deg):
            raise ValueError("deg is not a finite number")
        return float(deg)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as e:
        print(json.dumps({"listen_beam_announced_error": f"read: {e}"}), flush=True)
        return None


def _save_announced_direction(deg):
    """Atomic write. Never raises: a failure prints one line."""
    path = _announced_direction_path()
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path + ".tmp", "w") as f:
            json.dump({"deg": float(deg)}, f)
        os.replace(path + ".tmp", path)
    except OSError as e:
        print(json.dumps({"listen_beam_announced_error": f"write: {e}"}), flush=True)


class Satelite:
    ATRASO_FINO_S = 0.4  # o Fine se ouve ~0,4 s depois (buffer); medido na bancada

    def __init__(self, loop):
        self.loop = loop
        self._server_down_visto = None  # último on de server_down impresso (só imprime quando muda)
        self.sendspin_timeout_s = 2.0  # consulta de música (04/11); injetável nos testes
        self.reproducao = music_wake.Playback()  # 27/11: música tocando? (laco_musica; lido pela captura)
        self.sid = cfgmod.ler_ou_criar_id(ID)
        self.cfg = cfgmod.carregar(CFG)
        try:  # 18/11: a imagem pode vir sem os sons sintéticos (volume_a.wav); sem eles o comando falhava com som de erro
            criados = sons.garantir(SONS)
            if criados:
                print(json.dumps({"sons_gerados": sorted(criados)}), flush=True)
        except OSError as e:
            print(json.dumps({"sons_gerados_falha": str(e)}), flush=True)
        self.medidor_eco = MedidorEco()  # spec 2026-11-04: nível do microfone enquanto ela fala (journal em ela_parou)
        self.emissor = Emissor(self.cfg.get("agente_url"), self.cfg.get("senha_porta_local", ""))  # spec 2026-10-29
        self.maestro = Maestro(self._ajustes(), mudo_inicial=None)  # revisão C1: mudo desconhecido até a captura decidir
        self.det_botao = DetectorBotaoTelefone()
        self.alto = AltoFalante()
        # spec 2026-11-05 §11: o anel é uma camada de estados com dois drivers (Jabra, XVF3800); nunca derruba o programa
        # spec 2026-11-17: a placa de áudio (Jabra ou XVF3800) vem do audio-select; Jabra = o código de sempre.
        # No XVF um canal USB único (xvf_link) atende anel, mudo, ajustes e DOA; os ajustes voltam a cada partida.
        self.placa = placa.ler_placa()
        self.xvf = xvf_link.XvfLink() if self.placa == "xvf3800" else None
        self._limiar_diario_em, self._limiar_diario_rodando = 0.0, False
        self._limiar_diario_mem = {}         # {palavra: dia}: vale mesmo se o arquivo de estado não puder ser escrito
        self._limiar_diario_ocupado_dia = None  # o dia em que "ocupado" já foi ao diário
        self._escuta_init()  # Tarefa 12 (tv-proof): feixe de escuta só no XVF3800; a direção aprendida vale na partida
        if self.xvf is not None:
            ok = xvf_link.apply_startup(self.xvf, self.cfg, mudo=bool(self.cfg.get("mudo")), theta_deg=self._roteado)
            self._roteio_ok = bool(ok)  # I5: o cache segue o que a placa confirmou, não o que se pediu
            if not ok:
                self._roteio_retry_em = time.monotonic() + 10.0
        # USB read failures seen by the link at the last wake-word log line (the log reports the difference)
        self._falhas_leitura_antes = getattr(self.xvf, "falhas_leitura", 0) if self.xvf is not None else 0
        # 17/11 (DOA v0): direção e trava de feixe só no XVF; a regra lê o switch Beam lock a cada palavra
        # free-running beam azimuth: the wake-word source (decides the lock) and the two-beam re-aim source
        self.doa_livre = doa.Direcao() if self.xvf is not None else None
        self.doa_trava = doa.TravaFeixe(self.xvf, log=self._log_doa) if self.xvf is not None else None
        # two-beam listening (spec 2026-11-26): decided per conversation at connect (`_travar_na_palavra`)
        self.dois_feixes, self._dois_feixes_pedido = False, False
        self.energia = EnergiaFeixes()
        self.ouvido, self.janela_pi = None, JanelaPi()
        # spec 2026-12-14: turn protocol of the open conversation (ids, proposals, decisions); `_stop_fallback`: the
        # next `speech_stopped` is the detector's absolute fallback (the Pi's 2.0 s), not a cut
        self.proto, self._stop_fallback, self._fim_verde = ProtocoloTurnos(), False, False
        self._fim_payload = None
        # 22/12 (spec parte 4): as falas da conversa, para julgar a voz de quem chamou; o silêncio que encerrou a última
        # fala, guardado pela thread de captura antes de postar o evento (`_fechar_fala` o lê)
        self.fala_dir, self._pausa_fim = doa.DirecaoDoTurno(), 0.0
        self.doa_regra = doa.Regra(self.doa_livre, self.doa_trava, ligada=lambda: bool(self.cfg.get("beam_lock", True)),
                                   dois_feixes=lambda: self._dois_feixes_pedido, tv=self._tv_cfg) \
            if self.xvf is not None else None
        print(json.dumps({"two_beam_config": cfgmod.resumo_dois_feixes(self.cfg, self.placa)}), flush=True)
        camada = placa.montar(self.placa, link=self.xvf)
        self.mixer = camada["mixer"]
        if self.placa == "xvf3800" and not self.mixer.fixar_mestre():  # 18/11: PCM índice 1 em 0 dB a cada partida
            print(json.dumps({"xvf_mestre": "falhou"}), flush=True)
        self._botao_cls = camada["botao"]  # None no XVF: sem botão nem teclas (volume só por voz e pelo HA)
        self.anel = ring.make_ring(lambda: Anel(detector=self.det_botao), posicao_fn=self.mixer.escrever,
                                   xvf_factory=(lambda: self.xvf) if self.xvf is not None else None,
                                   usb_find=(lambda **kw: True) if self.xvf is not None else None)
        self._rede_checada = None  # spec 2026-11-08: instante (monotonic) da última leitura do estado do netwatch
        self.contagem = ring.Contagem()
        self.conexao = None
        self._modelo_palavra = None  # spec 2026-10-24: o Model atual (a captura o (re)cria); a porta lê os nomes
        self.taxa_captura = TaxaCaptura()  # spec 2026-11-17: o agente vigia a USB do XVF3800 por esta taxa (/status)
        self.descartes_captura = 0  # 01/12: quadros do microfone descartados por fila cheia (/status)
        self.microfone_aberto = False
        # 21/11: pausa depois da fala dela com o microfone fechado: o áudio é guardado na conexão (não vai ao Gemini). Não
        # reaproveita `microfone_aberto`: com ele a inferência da palavra é pulada, e a palavra tem de ser ouvida na pausa.
        self.guardando_pausa = False
        self._word_turn = False  # 26/12: the turn went on after the word alone (`turn_running`); no request known in it yet
        self.canal = conversation_channel.ConversationChannel()  # 26/12: canal do XVF que vai à voz, quadro a quadro
        self.conversa_sussurrada = False
        self.fala_em_andamento = False
        self.piso_conversa = 0.0  # piso de ruído do trecho da palavra (spec 2026-10-20), usado na conversa sussurrada
        # a espera do veredito da disputa (0,3 s) não pode abrir buraco na pré-gravação, nem na maior (ver PEDACOS_RECENTES)
        self.recentes = collections.deque(maxlen=PEDACOS_RECENTES)
        # spec 2026-12-08 §6: noise floor of the room (fed by the capture thread) and the gain of the conversation
        self.room_floor, self._floor_at_wake = RoomFloor(), None
        self._turn_gain_db = None  # set at connect; the capture thread reads it every frame
        self._turn_gain_seq, self._vad_end_seq = 0, 0  # a new gain asks the capture thread to reset its second VAD
        self._end_vad_live, self._end_vad_failed = False, False  # capture thread only: the second VAD ran last frame / broke
        # 28/12: the sound before a conversation, the noise filter and a fresh state for the end-of-speech detector
        self.speech_front = speech_front.SpeechFront(log=lambda line: print(json.dumps(line), flush=True))
        # spec 2026-11-16: disputa entre satélites (quem ouviu melhor responde). Presença a cada 4 s no `principal`.
        self.disputa = ClienteDisputa(self.cfg.get("endereco_friday"), self.cfg.get("senha_porta_local", ""))
        self._estado_do_claim = None  # estado do maestro quando o aviso saiu: o veredito `go` só vale se ainda for esse
        self._claim_pendente = False  # há um aviso esperando o veredito: outra palavra nesse intervalo é ignorada
        self._claim_interrompido = False  # botão/timer/mudo durante a espera: a palavra ficou velha mesmo se a conversa fechou
        self._espera_disputa_s = 0.0  # quanto a Pi esperou o veredito; a pré-gravação cobre esse tempo
        self._claim_id = None  # id do aviso da palavra que está abrindo a conversa (vai na oferta ao bot)
        self._captured_at = None  # time.monotonic() of the capture of the frame being processed
        self.contexto = collections.deque(maxlen=375)  # 20/10: ~30 s antes de cada ativação (tentativas perdidas)
        self.ambiente = ambiente.GravadorAmbiente()  # 02/11: gravação contínua para o retreino (gravar_ambiente_ate)
        # spec 2026-10-12: volume (o gravado, ou o que o aparelho tem) e timers
        self.controle_mudo = camada["controle_mudo"]
        fine = camada["fine_mixer"]
        try:  # o softvol `Fine` só nasce no primeiro uso do PCM
            fine.prime()
        except Exception as e:
            print(json.dumps({"fine_prime_error": f"{type(e).__name__}: {e}"}), flush=True)
        self.mixer_fino = MixerFino(self.mixer, fine, camada["escala"], agendar=self.loop.call_later,
                                    atraso_s=self.ATRASO_FINO_S)
        fabrica = self.cfg["volume_pct"] is None  # 06/11: Mark novo não fica no volume que o aparelho guardou
        if fabrica:
            print(json.dumps({"volume_inicial": volume_inicial.aplicar()}), flush=True)
            nivel = self._ler_mixer()
            inicial = None
            if nivel is not None:
                niveis = escala.NIVEIS[camada["escala"]]
                nivel = min(len(niveis) - 1, max(0, nivel))  # leitura fora da tabela não pode prender o boot em queda
                inicial = escala.pct_de_db(niveis[nivel], camada["escala"])
        else:
            inicial = self.cfg["volume_pct"]
        self.volume = vol.ControleVolume(self.mixer_fino, self._gravar_volume, inicial, self.cfg["volume_alertas"],
                                         ao_mudar=self._barra_volume)
        if fabrica and inicial is not None:
            self._gravar_volume(inicial)
        self.timers = tm.Timers(self._gravar_timers)
        # spec 2026-10-21 §6.2: ducking da música. O `softvol` Music só nasce no primeiro uso do PCM (prime);
        # start() põe 100%: depois de um crash a música não fica presa em 15%.
        self.music_mixer = camada["music_mixer"]
        try:
            self.music_mixer.prime()
        except Exception as e:
            print(json.dumps({"music_prime_error": f"{type(e).__name__}: {e}"}), flush=True)
        self.ducker = MusicDucker(self.music_mixer.write, self.cfg["music_duck_percent"], self.cfg["music_restore_s"])
        self.ducker.start(time.monotonic())
        self._alarme = None  # tarefa que repete o som do alarme
        self._anuncio_tarefa = None  # spec 2026-11-20: tarefa que toca a campainha e a fala do anúncio da vez
        self._limpar_anuncios()  # sobras de antes do reinício: o maestro nasce sem anúncio pendente
        self.player = AnnouncePlayer(BINARIO_PLAYER_ANUNCIOS, PASTA_PLAYER_ANUNCIOS, self._servidor_anuncios(),
                                     f"{self.sid}-announce",
                                     log=lambda line: print(line, flush=True))
        self._anuncio_no_player = False  # o anúncio da vez espera o stream, ou sai dele
        self._anuncio_sem_registro = None  # id do anúncio que ainda não disse no log como soou
        # spec 2026-10-15 §4.4: programa de aprendizagem de voz
        self.vozes = cadastro.Vozes()
        self._agendado = None  # {"nome", "id"} pedido na conversa
        self._cad = None  # gravação em andamento: {"nome", "id", "pasta", "gravador", "roteiro"}

    def _ler_mixer(self):
        try:
            return self.mixer.ler()
        except Exception as e:
            print(json.dumps({"volume_ilegivel": f"{type(e).__name__}: {e}"}), flush=True)
            return None

    def _barra_volume(self, pct):
        """28/11: a barra do anel (só o XVF3800 desenha) a cada mudança de volume pedida."""
        self.anel.mostrar_volume(pct)

    def _gravar_volume(self, pct):
        self.cfg = cfgmod.validar_mudancas(self.cfg, {"volume_pct": pct})
        cfgmod.gravar(CFG, self.cfg)

    def _gravar_timers(self, lista):
        os.makedirs(os.path.dirname(TIMERS), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(TIMERS), prefix=".timers-")
        with os.fdopen(fd, "w") as f:
            json.dump(lista, f, ensure_ascii=False)
        os.replace(tmp, TIMERS)

    def carregar_timers(self):
        try:
            with open(TIMERS) as f:
                dados = json.load(f)
        except (OSError, ValueError):
            dados = []
        recentes, velhos = self.timers.carregar(dados, time.time())
        for t in velhos:
            print(json.dumps({"timer": {"id": t["id"], "timer": t["nome"], "como_parou": "vencido_com_a_pi_desligada"}}),
                  flush=True)
        for t in recentes:
            self.evento("timer_venceu", t)

    def estado_publico(self):
        agora = time.time()
        return self._com_escuta(dict(self.maestro.publico(), volume=self.volume.posicao, volume_pct=self.volume.normal,
                    update_pendente=bool(self.anel.pendente),
                    system_error=bool(self.anel.system_error),  # friday-error-light leaves the ring alone then
                    palavras=self._modos_palavras(),  # spec 2026-10-24: {nome: modo}, para o futuro sensor do HA
                    palavras_carregadas=sorted(self.palavras_carregadas()),  # saúde do OTA (spec 2026-11-10 §6.9)
                    captura_taxa=None if self.taxa_captura.atual() is None else round(self.taxa_captura.atual(), 3),
                    captura_idade_s=None if self.taxa_captura.idade() is None else round(self.taxa_captura.idade(), 1),
                    captura_descartes=self.descartes_captura,
                    voice_learning=self.vozes.ocupado,  # 29/12: recording or learning: the agent restarts nothing then
                    timers=[{"nome": t["nome"], "duracao_s": t["duracao_s"], "falta_s": t["falta_s"]}
                            for t in self.timers.consultar(agora)]))

    def _modos_palavras(self):
        cfg = self.cfg
        return dict([("friday", cfg.get("modo_friday", "ativa"))] +
                    [(e["nome"], e["modo"]) for e in cfg.get("palavras_extras", [])])

    def palavras_carregadas(self):
        m = self._modelo_palavra
        return palavra_modelo.carregadas(m) if m is not None else set()

    def _detectores_extras(self, palavra):
        """Um DetectorPalavra por extra que o modelo carregou (sem sussurro; spec 2026-10-24)."""
        carregadas = palavra_modelo.carregadas(palavra)
        return {e["nome"]: DetectorPalavra(e["limiar"], self.cfg["limiar_voz_palavra"], paciencia=e.get("paciencia", 1))
                for e in self.cfg.get("palavras_extras", []) if e["nome"] in carregadas}

    def _ajustes(self):
        return Ajustes(espera_inicial_s=self.cfg["espera_inicial_s"], continuacao_s=self.cfg["continuacao_s"],
                        cerebro_fim_s=self.cfg["cerebro_fim_s"], espera_resposta_s=self.cfg["espera_resposta_s"], speech_max_s=self.cfg["speech_max_s"],
                       close_mic_awaiting_reply=bool(self.cfg.get("close_mic_awaiting_reply", False)),
                       keep_listening_while_speaking=self.cfg.get("keep_listening_while_speaking", True) is not False,
                       no_follow_up_while_music=self.cfg.get("no_follow_up_while_music", True) is not False,
                       no_follow_up_after_home_commands=self.cfg.get("no_follow_up_after_home_commands", True) is not False,
                       only_wake_word_interrupts=self.cfg.get("only_wake_word_interrupts", True) is not False,
                       rampa_s=float(self.cfg.get("alarm_ramp_s", 0) or 0), volta_alarme_s=self._volta_do_alarme())

    def _volta_do_alarme(self):
        """Duração de uma volta do som do alarme (o maestro conta as voltas até o aviso falado do timer)."""
        try:
            return self._duracao_wav(self._som("alarme"))
        except (OSError, EOFError, wave.Error, KeyError, ZeroDivisionError):
            return Ajustes.volta_alarme_s

    async def _musica_agora(self) -> bool:
        """Há música tocando no Sendspin? Qualquer erro, saída estranha ou demora = não (nunca derruba o programa)."""
        try:
            p = await asyncio.create_subprocess_exec(*SENDSPIN_STATUS, stdout=asyncio.subprocess.PIPE,
                                                     stderr=asyncio.subprocess.DEVNULL)
            try:
                saida, _ = await asyncio.wait_for(p.communicate(), self.sendspin_timeout_s)
            except asyncio.TimeoutError:
                try:
                    p.kill()
                except Exception:
                    pass
                return False
            return sendspin_playing(saida.decode("utf-8", "replace"))
        except Exception:
            return False

    async def _marcar_musica(self, ao_maestro=True):
        """26/12: a resposta vale para o canal da conversa que perguntou (com música, o canal 1) e, com `ao_maestro`,
        para a regra da continuação."""
        conversa = self.canal.conversation
        tocando = await self._musica_agora()
        self.canal.music(tocando, conversa)
        if ao_maestro:
            self.evento("musica", tocando)

    async def laco_musica(self):
        """27/11 (music_wake.py): pergunta ao Sendspin a cada POLL_S se há música, só com a palavra tolerante ligada."""
        while True:
            if music_wake.enabled(self.cfg, self.placa):
                self.reproducao.update(await self._musica_agora(), time.monotonic())
            await asyncio.sleep(music_wake.POLL_S)

    # ---- eventos (sempre no laço asyncio)
    def evento(self, nome, valor=None):
        if nome == "palavra" and self._disputar_palavra(valor):
            return
        if self._claim_pendente and nome in EVENTOS_QUE_ENVELHECEM_A_PALAVRA:
            self._claim_interrompido = True
        self._despachar(nome, valor)

    # ---- disputa entre satélites (spec 2026-11-16 §5.1, §5.3, §5.4)
    @staticmethod
    def _claim_de(valor, busy):
        """O aviso de ativação a partir do valor do evento; None se faltar medida (então a palavra vai como hoje)."""
        if not isinstance(valor, dict):
            return None
        palavra, nota, voz = valor.get("wake_word"), valor.get("score"), valor.get("voice_dbfs")
        medidas = [v for v in (nota, voz) if isinstance(v, (int, float)) and not isinstance(v, bool)
                   and math.isfinite(v)]
        if not isinstance(palavra, str) or not palavra or len(medidas) != 2:
            return None
        claim = {"claim_id": novo_claim_id(), "wake_word": palavra, "score": float(nota), "voice_dbfs": float(voz),
                 "busy": bool(busy)}
        verificador = valor.get("verifier_score")
        if isinstance(verificador, (int, float)) and not isinstance(verificador, bool) and math.isfinite(verificador):
            claim["verifier_score"] = float(verificador)
        lag = valor.get("lag_ms")
        if isinstance(lag, int) and not isinstance(lag, bool):
            claim["lag_ms"] = lag
        return claim

    def _disputar_palavra(self, valor):
        """True se a palavra foi tratada aqui (esperando o veredito). Só avisa o bot de palavra ativa que o maestro
        usaria (`palavra_agiria`): mudo, conversa aberta sem recado, teste e cadastro seguem como hoje."""
        if self._claim_pendente:  # qualquer palavra, com ou sem medidas, enquanto o veredito não chegou
            print(json.dumps({"arbitration": "pending"}), flush=True)
            return True
        claim = self._claim_de(valor, self.maestro.estado != "parada")
        if claim is None or not self.maestro.palavra_agiria(valor):
            return False
        valor = dict(valor, claim_id=claim["claim_id"])
        if not self.disputa.precisa_disputar():  # sozinha: age na hora; o aviso é só para registro
            asyncio.ensure_future(self.disputa.registrar(claim))
            self._despachar_palavra(valor)
            return True
        if self.maestro.estado == "parada":  # luz de escuta já; som e conversa só depois do veredito
            self._agir("luz", "ouvindo")
        self._claim_pendente, self._estado_do_claim = True, self.maestro.estado
        asyncio.ensure_future(self._disputar_e_agir(valor, claim))
        return True

    def _restaurar_luz(self):
        """Volta à luz do estado, só se parada. O mudo do botão do Jabra é coberto pela retenção do próprio anel
        (`_atualizar_retencao`), que segura a escrita e redesenha ao desmutar; o filtro do maestro só tira sons de
        início/fim no sussurro, irrelevante para uma ação de luz."""
        if self.maestro.estado == "parada":
            self._agir("luz", self.maestro._luz_do_estado())

    async def _disputar_e_agir(self, valor, claim):
        t0 = time.monotonic()
        try:
            try:
                veredito = await self.disputa.disputar(claim)
            except Exception:  # o cliente nunca levanta; por garantia, nada deixa a Pi muda
                veredito = {"verdict": "go", "reason": "error"}
            self._espera_disputa_s = time.monotonic() - t0
            late_ms = veredito.get("late_ms", 0)  # takeover: this one was late, so the pre-recording goes back further
            if isinstance(late_ms, (int, float)) and math.isfinite(late_ms) and late_ms > 0:
                self._espera_disputa_s += late_ms / 1000
            if veredito.get("verdict") == "lost":
                # o perdedor age como se nunca tivesse ouvido a palavra, em qualquer estado: com alarme tocando ele
                # segue tocando (a luz já é a do alarme; _restaurar_luz só age parada, pelo filtro do mudo)
                self._restaurar_luz()
            elif not self._palavra_ainda_vale(valor):
                # durante a espera o mundo mudou (campainha, timer, mudo, conversa que fechou): a palavra ficou velha
                print(json.dumps({"arbitration": "stale", "estado": self.maestro.estado}), flush=True)
                self._restaurar_luz()
            else:
                self._despachar_palavra(valor)
        finally:
            self._claim_pendente, self._estado_do_claim, self._claim_interrompido = False, None, False
            self._espera_disputa_s = 0.0

    def _palavra_ainda_vale(self, valor) -> bool:
        """O `go` vale se o estado é o do aviso, ou se a conversa aberta fechou sozinha durante a espera (final review
        16/11: senão a palavra some em silêncio). Botão, timer e mudo durante a espera envelhecem a palavra."""
        if not self.maestro.palavra_agiria(valor):
            return False
        if self.maestro.estado == self._estado_do_claim:
            return True
        return (self.maestro.estado == "parada" and self._estado_do_claim in ESTADOS_DE_CONVERSA
                and not self._claim_interrompido)

    def _despachar_palavra(self, valor):
        self._claim_id = valor.get("claim_id")
        try:
            self._despachar("palavra", valor)
        finally:
            self._claim_id = None

    def _janela_palavra(self, listen=False):
        """Os últimos PEDACOS_JANELA_PALAVRA (~2 s): o `recentes` é maior só para a pré-gravação cobrir a espera.
        `listen`: o canal 0 (feixe de escuta), quando o disparo veio dele (Tarefa 12)."""
        canal = self.recentes0 if (listen and self._fusao_ativa() is not None) else self.recentes
        return list(canal)[-PEDACOS_JANELA_PALAVRA:]

    def _valor_palavra(self, sussurro, palavra, nota, nota_verificador=None):
        """Valor do evento `palavra` de uma palavra ATIVA (a sombra nunca emite): vai ao maestro e à disputa."""
        self._floor_at_wake = self.room_floor.floor_dbfs()  # 08/12: the room as it was at this wake
        valor = {"whisper": sussurro, "wake_word": palavra, "score": float(nota), "voice_dbfs": self._voz_dbfs()}
        if nota_verificador is not None:
            valor["verifier_score"] = float(nota_verificador)
        if self._captured_at is not None:  # 08/12: capture of the triggering frame to detection, log only
            valor["lag_ms"] = round((time.monotonic() - self._captured_at) * 1000)
            valor["captured_at"] = self._captured_at  # a hora da captura viaja com a palavra (direção, não ao servidor)
        return valor

    @staticmethod
    def _sem_instante(valor):
        """O valor da palavra sem a hora da captura (o diário não a registra)."""
        return {k: v for k, v in valor.items() if k != "captured_at"} if isinstance(valor, dict) else valor

    @staticmethod
    def _instante_da_palavra(valor, agora: float) -> float:
        """Hora da captura da palavra, se válida (número finito, até 3,0 s antes de `agora`); senão `agora`."""
        it = valor.get("captured_at") if isinstance(valor, dict) else None
        if isinstance(it, bool) or not isinstance(it, (int, float)) or not math.isfinite(it):
            return agora
        return it if 0 <= agora - it <= 3.0 else agora

    def _alimentar_piso(self, pcm):
        """Thread de captura. Com o feixe travado o canal 1 fica uns 10 dB mais baixo: o piso precisa saber."""
        t = self.doa_trava  # a release that failed left the board on the fixed beam: still a lock for the floor
        self.room_floor.feed(pcm, locked=t is not None and (t.travado or t.soltura_pendente))

    def _whisper_threshold(self, floor):
        """08/12: a wake counts as a whisper only in a quiet room; otherwise the whisper rule is off for it."""
        return self.cfg.get("whisper_min_ratio_db") if is_quiet(floor, self.cfg.get("quiet_floor_dbfs")) else None

    def _start_quiet_gain(self):
        """08/12: wake-word conversation with Pi turns: in a quiet room the end-of-speech detector hears with gain."""
        floor, threshold = self._floor_at_wake, self.cfg.get("quiet_floor_dbfs")
        gain = self.cfg.get("quiet_gain_db")
        if not (floor is not None and threshold is not None and floor < threshold and gain):
            gain = None
        if gain is not None:
            self._turn_gain_seq += 1  # before the gain itself: the capture thread must see the new number with it
        self._turn_gain_db = gain
        print(json.dumps({"quiet_room": {"floor_dbfs": _tenth(floor), "gain_db": gain,
                                         "noise_filter": self.speech_front.filtered}}), flush=True)

    def _end_speech_prob(self, voz, pcm, vad_end):
        """Capture thread: what the end-of-speech detector gets for this frame. The quiet-room gain is applied in front
        of the second VAD, reset when the gain (or the conversation) starts; nothing else hears the gain.
        Today's second VAD (openWakeWord's) runs only with a gain; without one the end of speech takes the wake VAD's
        value. Silero 6.2 (`vad_end.drives_turns`, see end_vad.py) is the source in every conversation the Pi's speech
        drives, with or without gain; outside them, and if it ever fails, the wake VAD's value. Silero hears through
        `speech_front` (28/12): the sound before the conversation first, filtered in a noisy room."""
        self.speech_front.feed(pcm)  # each frame, also outside a conversation
        gain = self._turn_gain_db
        silero = getattr(vad_end, "drives_turns", False)
        if gain is None and not (silero and self.maestro._dirige()):
            self._end_vad_live = False
            return voz
        if silero and self._end_vad_failed:
            return voz
        started = self._vad_end_seq != self._turn_gain_seq or not self._end_vad_live
        self._vad_end_seq, self._end_vad_live = self._turn_gain_seq, True
        hears = lambda b: np.frombuffer(b if gain is None else amplify(b, gain), dtype=np.int16)
        if not silero:
            if started:
                vad_end.reset_states()
            return float(vad_end.predict(hears(pcm), frame_size=640))
        try:
            if started:
                self.speech_front.start(vad_end, hears)
            return self.speech_front.probability(vad_end, hears)
        except Exception as err:  # noqa: BLE001 - a broken model must not take the capture thread (and the voice) down
            self._end_vad_failed = True
            self.speech_front.use(None)
            print(json.dumps({"end_vad": "failed", "error": type(err).__name__}), flush=True)
            return voz

    def _voz_dbfs(self):
        """Volume do ~1 s antes da detecção (últimos 12 pedaços); qualquer falha = silêncio (-120)."""
        try:
            v = rms_dbfs(b"".join(list(self.recentes)[-12:]))
            return float(v) if math.isfinite(v) else -120.0
        except Exception:
            return -120.0

    # ---- DOA v0 (spec 2026-11-17): regra do ESPHome, só no XVF
    def _log_doa(self, m):
        """Linha da trava: texto vira {"doa": texto}; um evento (dict, como `two_beam_reaim`) sai com a chave no topo."""
        if isinstance(m, dict):
            if "two_beam_reaim" in m and self.ouvido is not None:
                self.ouvido.resumo.reapontou()
            print(json.dumps(m), flush=True)
        else:
            print(json.dumps({"doa": m}), flush=True)

    def _tv_cfg(self):
        az = self.cfg.get("tv_azimuth_deg")
        if az is None:
            return None
        return math.radians(az), math.radians(self.cfg.get("tv_elevation_deg") or 0)

    def _beam_deg(self):
        """(feixe A, feixe da TV) em graus, ou None; só vale com a trava ligada."""
        t = self.doa_trava
        if t is None or not t.travado or t.theta_a is None:
            return None, None
        return (math.degrees(t.theta_a) % 360, None if t.theta_t is None or self._tv_cfg() is None
                else math.degrees(t.theta_t) % 360)

    def _travar_na_palavra(self, dois_feixes=False, valor=None):
        """Trava na palavra; `dois_feixes` pede o modo dois feixes (a conversa que abre). Devolve True se travou nele.
        `valor`: o `arg` do `conectar` (a hora da captura da palavra, se houver, é o centro da janela)."""
        if self.doa_regra is None:
            return False
        self._dois_feixes_pedido = dois_feixes
        agora = time.monotonic()
        graus = self.doa_regra.palavra(agora, em=self._instante_da_palavra(valor, agora))
        self._dois_feixes_pedido = False
        if graus is not None:
            self.anel.fixar_direcao(graus)
        if self.doa_regra.ultima_direcao:
            falhas = getattr(self.xvf, "falhas_leitura", 0)
            print(json.dumps({"wake_direction": {**self.doa_regra.ultima_direcao,
                                                 "locked_deg": None if graus is None else round(graus, 1),
                                                 "read_failures": falhas - self._falhas_leitura_antes}}),
                  flush=True)
            self._falhas_leitura_antes = falhas
        pi = bool(dois_feixes and graus is not None and self.doa_regra.dois_feixes_ativo)
        if pi:
            try:
                doa.registrar_direcao(DIRECOES, math.radians(graus), time.time())
            except OSError as e:
                print(json.dumps({"two_beam_history_error": str(e)}), flush=True)
        return pi

    def _linha_modo(self, pi, motivo, desbloqueado=False):
        """`two_beam_mode`: one line per conversation, at connect. `desbloqueado`: a Pi dirige sem a trava (13b)."""
        a, t = self._beam_deg() if pi else (None, None)  # sem trava, os feixes não estão travados: nada a informar
        if desbloqueado:  # a razão real da falha da trava (ex.: board_busy); "lock_failed" quando não há
            modo = "pi_unlocked"
            razao = (self.doa_regra.ultima_decisao if self.doa_regra is not None and self.doa_regra.ultima_decisao
                     else "lock_failed")
        else:
            modo = "pi" if pi else "v046"
            razao = motivo or (self.doa_regra.ultima_decisao if self.doa_regra is not None else "not_permitted")
        print(json.dumps({"two_beam_mode": {"mode": modo, "reason": razao, "beam_a_deg": r1(a),
                                            "beam_t_deg": r1(t),
                                            "tv_elev_deg": r1(self.cfg.get("tv_elevation_deg")) if t is not None else None}}),
              flush=True)

    def _comecar_dois_feixes(self):
        """Per conversation: the detector and the summary exist only in a two-beam conversation."""
        cfg = self.cfg
        det = DetectorQuemChamou(tv_configurada=cfg.get("tv_azimuth_deg") is not None,
                                 margem_quem_chamou_db=cfg["caller_margin_db"], margem_tv_db=cfg["tv_margin_db"],
                                 silencio_quem_chamou_s=cfg["caller_silence_s"], pausa_s=cfg["end_of_speech_pause_s"])
        falhas = lambda: getattr(self.xvf, "falhas_leitura", 0)
        self.ouvido = OuvidoDoisFeixes(det, self.energia, ResumoDoisFeixes(falhas()), falhas)
        self.janela_pi.aberta, self._fim_payload = False, None
        self.fala_dir.zerar()
        self.dois_feixes = True

    def _escuta_dois_feixes(self):
        """The poll reads the beam energies only while the beams are locked: after the 90 s ceiling released them the
        energies come from the auto-tracking beams, not caller/TV, so the detector must pass through (stale)."""
        return bool(self.dois_feixes and self.doa_trava is not None and self.doa_trava.travado)

    def _reapontar(self, theta, poll_log=None):
        if not self.dois_feixes:
            return
        if self.doa_trava.travado:
            ok = self.doa_trava.reapontar(theta, "wake_word", 0, poll_log)
        elif self.doa_regra.dois_feixes_ativo:  # 22/12: quem chamou saiu do feixe e a palavra o trava de novo
            tv = self._tv_cfg()
            ok = self.doa_trava.travar(theta) if tv is None else self.doa_trava.travar(theta, tv[0], tv[1])
        else:
            ok = False
        if ok:
            self.canal.beams_moved(time.monotonic())
            self.anel.fixar_direcao(math.degrees(theta) % 360)

    def _fechar_fala(self):
        """22/12: a janela do bot fecha (o speech_stopped dela, ou a decisão do servidor). A fala termina `_pausa_fim`
        antes de agora; se o servidor já a tinha encerrado e ela ainda não foi julgada, é julgada agora."""
        fechada = self.fala_dir.parou(time.monotonic(), self._pausa_fim)
        self._pausa_fim = 0.0
        if fechada is not None and fechada == self.fala_dir.pendente:
            self._conferir_fala(fechada, True)

    def _conferir_fala(self, turn_id, turno_acabou):
        """22/12 (spec parte 4): a fala de quem chamou contra o feixe. Solta o feixe só quando a fala veio de outro lugar;
        a conversa segue aberta. Nada sem feixe travado."""
        if self.doa_trava is None or not self.dois_feixes or not self.doa_trava.travado or self.doa_trava.theta_a is None:
            return
        r = self.fala_dir.conferir(self.doa_livre, time.monotonic(), self.doa_trava.theta_a, turn_id, turno_acabou)
        if r is None:
            return
        print(json.dumps({"turn_direction": {**r, "beam_a_deg": round(math.degrees(self.doa_trava.theta_a) % 360, 1)}}),
              flush=True)
        if r["result"] == "moved":
            self.doa_trava.soltar("caller_moved")
            self.canal.beams_moved(time.monotonic())
            self.anel.fixar_direcao(None)

    def _doa_evento(self, nome):
        if self.doa_regra is None:
            return
        if nome == "fim_da_resposta":  # 21/11: a primeira resposta terminou (mic reabriu ou a palavra a cortou)
            travado = self.doa_trava.travado
            self.doa_regra.resposta_acabou()
            if travado and not self.doa_trava.travado:
                self.canal.beams_moved(time.monotonic())
        elif nome == "parada":
            ouvido, desde = self.ouvido, self.doa_trava.travada_desde
            self.doa_regra.conversa_fechou()
            self.fala_dir.zerar()
            if ouvido is not None:
                agora = time.monotonic()
                # a conversation that never locked reports no lock: 0 s and no release reason (17/12)
                release = (self.doa_trava.motivo_soltura or "closed") if desde is not None else None
                fim = self.doa_trava.soltada_em or agora  # after the 90 s ceiling the lock was already over
                print(json.dumps(ouvido.fechar(agora, 0.0 if desde is None else max(0.0, fim - desde), release)), flush=True)
            self.dois_feixes, self.ouvido, self._fim_payload = False, None, None
            self.janela_pi.aberta = False
        if not self.doa_trava.travado:
            self.anel.fixar_direcao(None)

    def _despachar(self, nome, valor=None):
        if nome == "caller_voice":  # 22/12: quem abriu a conversa fala de novo; não passa pelo maestro
            self._conferir_fala(valor["turn_id"], valor["turn_ended"])
            return
        if nome not in ("tique", "fala_quem_chamou", "fala_pausa"):  # 06/10: rastro no journal para entender fechamentos (sem áudio)
            print(json.dumps({"evento": nome, "valor": self._sem_instante(valor), "estado": self.maestro.estado}),
                  flush=True)
        palavra_corta = (nome == "palavra" and self.dois_feixes and self.maestro.estado in ESTADOS_DE_CONVERSA
                         and self.maestro.palavra_agiria(valor))
        if nome == "fala_comecou" and self.dois_feixes:  # a caller's turn begins: the lock stays, its ceiling is renewed
            self.doa_trava.renovar()
        if nome == "conectou":
            self.proto.conectou(time.monotonic())
        elif nome == "fala_parou":
            self._stop_fallback = valor == "fallback"
        elif nome == "fim_decidido":  # the server ended the turn: the window it had open at the bot is closed
            self._fim_payload = None
            self.janela_pi.aberta = False
            self._fim_verde = valor == "green"  # the green button's end: no 1.5 s of silence behind it (spec parte 4)
            self._fechar_fala()  # 22/12: sem mensagem para ela, a fala fecha aqui
        estado_antes = self.maestro.estado
        if nome in ("conectou", "turn_protocol"):
            self.maestro.waiting_request = self.proto.oferecida and self.proto.em_carencia()
        requested = self.proto.request_heard  # before the actions: the stop closes the turn
        acoes = self.maestro.evento(nome, time.monotonic(), valor)
        self._atualizar_retencao()  # before the actions: no light of this event may reach a button-muted Jabra
        for tipo, arg in acoes:
            self._agir(tipo, arg)
        self._stop_fallback = self._fim_verde = False
        if nome in ("fala_comecou", "conectou"):
            self._commit_historico_sem_turnos_pi()
        if nome in ("fim_decidido", "fala_parou") and self._word_turn:
            self._word_turn = False  # no `fala_comecou` in this turn: its end tells that a request came
            if requested if nome == "fala_parou" else valor not in (None, "grace_empty"):
                self._commit_historico()
        if palavra_corta:  # the word cut her answer inside a two-beam conversation: beam A goes to who said it
            agora = time.monotonic()
            em = self._instante_da_palavra(valor, agora)
            theta = doa.direcao_da_palavra(self.doa_livre, em, self._tv_cfg(), self.doa_trava.theta_a)
            if theta is not None:
                self._reapontar(theta, self.doa_livre.polls(agora))
        if nome == "ela_comecou" and self.cfg.get("no_follow_up_while_music", True):
            asyncio.ensure_future(self._marcar_musica())  # 04/11: assíncrono, fora do laço de captura
        elif nome in ("ela_comecou", "ela_parou") and self.conexao and self.placa == "xvf3800":
            asyncio.ensure_future(self._marcar_musica(ao_maestro=False))  # 26/12: a música pode ter começado na resposta
        if nome == "ela_parou":
            self.speech_front.renew_soon()  # the detector heard her voice in the room: that must not shape the next turn
            resumo = self.medidor_eco.resumo()
            if resumo:
                print(json.dumps({"eco_rms_db": resumo}), flush=True)
        if nome in ("fala_comecou", "fala_parou") and self.conexao and not self.maestro._recado:
            # 21/11 (final review I1): "Friday, <request>" in one breath starts inside the recado, so only its end
            # (after the word cut it) can tell the connection that the person spoke
            # v0.3.7: depois de um corte, a fala nova dela volta a tocar; 19/11 (revisão M2): fala da sala com o
            # microfone fechado (recado) não chegou a ela e não conta
            self.conexao.pessoa_falou()
        if nome == "mudo" and valor is not None:  # 31/10: botão de mudo do Jabra chega ao HA na hora
            self.emissor.emitir("config", {"mudancas": {"mudo_botao": bool(valor)}, "origem": "botao"})
            if self.placa == "xvf3800":  # 17/11: o anel do XVF mostra o mudo do botão (no Jabra, a luz é dele)
                if bool(valor) != bool(self.cfg.get("mudo")):  # revisão I1: o botão do XVF vira o mudo gravado (a
                    self.cfg["mudo"] = bool(valor)              # partida reaplica o pino; o HA pode desfazer)
                    try:
                        cfgmod.gravar(CFG, self.cfg)
                    except OSError as e:
                        print(json.dumps({"mudo_gravar_erro": str(e)}), flush=True)
                    self.emissor.emitir("config", {"mudancas": {"mudo": bool(valor)}, "origem": "botao"})
                self.anel.set_muted(self._mudo_visivel())
        if (self.doa_trava is not None and self.maestro.estado == "parada"
                and (self.doa_trava.travado or self.dois_feixes
                     or (self.doa_trava.soltura_pendente and estado_antes != "parada"))):  # só no fechamento
            self._doa_evento("parada")  # a conversa fechou com a trava ainda ligada
        self._escuta_depois_do_evento()  # Tarefa 12: a conversa fechou: o feixe de escuta volta ao ar

    @staticmethod
    async def _fechar_depois(conexao, atraso_s):
        try:
            await asyncio.sleep(atraso_s)
            await conexao.fechar()
        except Exception:
            pass  # conexão já descartada: nada a fazer

    def _registrar_canal(self):
        resumo = self.canal.closed()
        if resumo:
            print(json.dumps({"conversation_channel": resumo}), flush=True)

    def _som(self, nome):
        return f"{SONS}/{self.cfg['sons'][nome]}"

    def _agir(self, tipo, arg):
        if tipo == "som":
            if arg == "erro":  # spec 2026-11-21, 2026-12-01: todo bipe de erro acende a luz de erro por 5 s, nas duas placas
                self.anel.flash_error()
            if cfgmod.som_permitido(self.cfg, arg):  # spec 2026-10-29: sons_turno falso pula inicio/fim
                self.alto.tocar_wav(self._som(arg))
        elif tipo == "luz":
            self.anel.show_maestro(ring.ESTADO_DO_MAESTRO[arg])
        elif tipo == "desfazer_mudo":  # spec 2026-11-08: a rede voltou e o mudo veio da luz de erro; não ficar mudo
            if self.placa == "xvf3800":  # 17/11: o pino X0D30 do XVF desfaz o mudo do botão por software
                if not self.cfg.get("mudo"):  # revisão I2: um mudo do usuário (HA ou botão, gravado) fica
                    self.controle_mudo.aplicar(False)
                print(json.dumps({"undo_mute": "xvf3800"}), flush=True)
            else:  # Jabra: escrever a luz religa o microfone mudo (medido em 06/10)
                self.anel.set_held(False)  # these writes are what unmutes it
                self.anel.set_muted(self._mudo_visivel())
                self.anel.show_maestro(ring.ESTADO_DO_MAESTRO[self.maestro._luz_do_estado()])
                print(json.dumps({"undo_mute": "jabra"}), flush=True)
        elif tipo == "conectar":  # arg: None (palavra/botão) ou {"timer": ...}/{"entrega": id} (spec 2026-10-12)
            com_voz = arg is None or arg.get("whisper") or arg.get("wake_word")
            motivo, pi, desbloqueado = cfgmod.motivo_v046(self.cfg, self.placa, arg), False, False
            oferece = cfgmod.turn_proposals_ok(self.cfg, arg)  # spec 2026-12-14: a conversa que uma pessoa abre
            self._turn_gain_db = None
            # before the Pi drives the turns: the capture thread starts the detector as soon as it does
            by_wake = arg is not None and arg.get("wake_word")
            self.speech_front.open(self._floor_at_wake if by_wake else self.room_floor.floor_dbfs())
            if arg is not None and arg.get("wake_word"):  # 17/11: DOA v0 — trava na direção de quem disse a palavra
                pi = self._travar_na_palavra(motivo is None, valor=arg)
                if pi:  # two-beam: the Pi drives the turns of this conversation
                    arg = dict(arg, pi_turns=True, turn_mode="pi")
                    self.maestro.turnos_pi(True)
                    self._comecar_dois_feixes()
                elif motivo is None and self.cfg.get("pi_turns_without_lock") is not False:  # 13b: sem a trava, a Pi dirige
                    desbloqueado = True
                    arg = dict(arg, pi_turns=True, turn_mode="pi_unlocked")
                    self.maestro.turnos_pi(True)
                    self._comecar_dois_feixes()
                if pi or desbloqueado:
                    self._start_quiet_gain()
            if self._calibracao is not None:  # Tarefa 13: uma conversa aborta a captura da calibração
                self._calibracao = None
                print(json.dumps({"calibracao": "cancelada", "motivo": "conversa"}), flush=True)
                self._emitir_avisos([{"aviso": "calibration_refused", "reason": "conversation"}])
            arg = self._escuta_ao_conectar(arg)  # Tarefa 12: conversa aberta: o feixe de escuta sai do ar
            self._linha_modo(pi, motivo, desbloqueado)
            if self.placa == "xvf3800":  # 26/12: depois das escritas dos feixes; o canal 0 leva até 1,2 s para voltar
                agora = time.monotonic()
                self.canal.opened(agora, self.reproducao.active(agora, 0.0))
                asyncio.ensure_future(self._marcar_musica(ao_maestro=False))
            if self._claim_id and arg is not None:  # spec 2026-11-16: o bot cruza a conversa com o aviso da disputa
                arg = dict(arg, claim_id=self._claim_id)
            self.proto.zerar()
            self._word_turn = False
            if oferece:
                self.proto.oferecer()
                como = (self.maestro._abertura or {}).get("como_abriu")
                self.proto.marcar_abertura("green" if como == "botao" else "wake", time.monotonic())
            self.conexao = ConexaoFriday(self.cfg["endereco_friday"],
                                         cfgmod.dados_conexao(self.sid, self.cfg, arg, turn_proposals=oferece),
                                         self._de_fora, self.alto.tocar_pcm48)
            self.conversa_sussurrada = bool(arg and arg.get("whisper"))
            self.fala_em_andamento = self.conversa_sussurrada  # a captura põe o DetectorFala "falando"  # D7: a fala também se mede pela razão
            if com_voz:  # pré-gravação só quando alguém falou; na conversa aberta pela Pi ela teria o alarme
                n = int(self.cfg["pre_gravacao_s"] / 0.08) + 4  # +4 pedaços: a detecção chega ~0,3 s depois da palavra
                n += math.ceil(self._espera_disputa_s / 0.08)  # spec 2026-11-16 §5.5: mais o que se esperou o veredito
                for pcm in list(self.recentes)[-n:]:
                    self.conexao.enviar(pcm)
            self.microfone_aberto, self.guardando_pausa = True, False
            self.emissor.emitir("conversa", {"estado": "aberta"})
            asyncio.ensure_future(self.conexao.abrir())
        elif tipo == "cortar":
            if self.conexao and not self._fim_verde:  # the green button of a protocol conversation ends the turn without it
                self.conexao.enviar_silencio(1.5)
            if (self.dois_feixes and self.janela_pi.aberta) or self.proto.aberto:  # the green button during her speech: the window must close
                self._fim_payload = None
                self._agir("avisar_bot", "speech_stopped")
            self.microfone_aberto = False
        elif tipo == "microfone":
            if arg:  # 21/11: abre o microfone mandando antes o que se guardou na pausa
                if self.conexao:
                    self.conexao.soltar_audio(True)
                self.microfone_aberto, self.guardando_pausa = True, False
            else:
                if (self.dois_feixes and self.janela_pi.aberta) or self.proto.aberto:  # a recado closes the mic: the open window must not stay open
                    self._fim_payload = None
                    self._agir("avisar_bot", "speech_stopped")
                self.microfone_aberto = False  # a pausa guardada (se houver) segue guardada: só `guardar_pausa` a encerra
        elif tipo == "guardar_pausa":  # 21/11: pausa na fala dela: o áudio fica guardado até o microfone abrir
            if self.conexao:
                if arg:
                    self.conexao.segurar_audio()
                else:
                    self.conexao.soltar_audio(False)
            self.guardando_pausa = bool(arg) and self.conexao is not None
        elif tipo == "fim_da_resposta":  # 21/11: a primeira resposta terminou: solta a trava de feixe
            self._doa_evento("fim_da_resposta")
        elif tipo == "parar_fala":  # v0.3.7: a palavra (ou o botão verde, arg "green") cortou o recado: para o som e descarta o resto da fala dela
            self.proto.marcar_abertura("green" if arg == "green" else "wake", time.monotonic())  # (no-op sem protocolo) o turno que vem é de quem cortou
            self.alto.parar_ja()
            if self.conexao:
                self.conexao.cortar_fala()
        elif tipo == "turn_running":  # 26/12: no speech at the connection, the request is still to come: the detector holds the turn
            self.fala_em_andamento = self._word_turn = True
        elif tipo == "cancelar_conversa":
            # Botão vermelho (spec 2026-11-04): para o som na hora, avisa o bot (cancela ferramentas e cérebro) e
            # fecha a conexão depois de 0,3 s, para a mensagem sair. O `desconectar` seguinte não encontra conexão.
            self.alto.parar_ja()
            self._turn_gain_db = None
            self.proto.zerar()
            velha, self.conexao = self.conexao, None
            if velha:
                velha.silenciar()
                velha.enviar_mensagem("cancelar", {})
                asyncio.ensure_future(self._fechar_depois(velha, 0.3))
                self.emissor.emitir("conversa", {"estado": "fechada"})
            self.microfone_aberto = self.guardando_pausa = False
            self._registrar_canal()
        elif tipo == "desconectar":
            self.microfone_aberto = self.guardando_pausa = False
            self._registrar_canal()
            self.conversa_sussurrada = False
            self._turn_gain_db = None
            self.proto.zerar()
            if self.conexao:
                asyncio.ensure_future(self.conexao.fechar()); self.conexao = None
                self.emissor.emitir("conversa", {"estado": "fechada"})
        elif tipo == "registrar":
            print(json.dumps({"abertura": arg, "satelite": self.sid}), flush=True)
        elif tipo == "aviso_timer":  # spec 2026-11-24: uma vez, depois da rampa e das voltas do alarme
            caminho, qual = self._aviso_do_timer(arg)
            print(json.dumps({"timer_aviso": qual, "id": arg.get("id"), "satelite": self.sid}), flush=True)
            if caminho:
                self.alto.tocar_wav(caminho)
        elif tipo == "registrar_timer":
            print(json.dumps({"timer": arg, "satelite": self.sid}), flush=True)
            self._limpar_timer_voz()  # o alarme acabou: o aviso falado desse timer não serve mais
        elif tipo == "registrar_espera":  # D4: quanto ela levou para começar a falar
            print(json.dumps({"espera": arg, "satelite": self.sid}), flush=True)
        elif tipo == "cadastro":
            self._acao_cadastro(arg)
        elif tipo == "alarme":
            self._parar_alarme()
            if arg == "tocar":
                self._alarme = asyncio.ensure_future(self._repetir_alarme())
        elif tipo == "volume_alerta":
            if arg:
                # alarme crescente (spec 2026-10-21 §11): lido da config atual a cada alarme (vale a quente);
                # só a campainha sobe no hardware — o alarme com música sobe o `Music` (music_ramp)
                sobe = self.maestro.estado == "alarme" and not self.maestro.musical_alarm
                self.volume.entrar_alerta(self.cfg.get("alarm_ramp_s", 0) if sobe else 0, time.monotonic())
            else:
                self.volume.sair_alerta()
        elif tipo == "anuncio_tocar":  # spec 2026-11-20
            self._parar_tarefa_anuncio()
            self._anuncio_sem_registro = arg
            self._anuncio_tarefa = asyncio.ensure_future(self._tocar_anuncio(arg))
        elif tipo == "anuncio_esperar":  # spec 2026-12-23: o som vem do stream comum
            self._parar_tarefa_anuncio()
            try:
                self.player.arm()  # antes de a resposta HTTP sair: o stream começa depois dela
                self._anuncio_no_player, tocar = True, self._esperar_anuncio
            except Exception as e:
                print(json.dumps({"announce_player_error": f"arm: {type(e).__name__}: {e}"}), flush=True)
                tocar = self._tocar_anuncio
            self._anuncio_sem_registro = arg
            self._anuncio_tarefa = asyncio.ensure_future(tocar(arg))
        elif tipo == "anuncio_parar":  # a palavra ativa ou o botão cortaram: nada mais sai do alto-falante
            if self._anuncio_no_player:  # também antes de o stream começar: um atrasado não pode falar na conversa
                self._calar_player(ANUNCIO_CORTE_S)
            self._registrar_audio(arg, "cut")  # cortado antes de soar; quem já soou tem a sua linha
            self._parar_tarefa_anuncio()
            self.alto.parar_ja()
        elif tipo == "anuncio_apagar":
            try:
                os.unlink(self._arquivo_anuncio(arg))
            except FileNotFoundError:
                pass
            except OSError as e:
                print(json.dumps({"anuncio_apagar_erro": f"{type(e).__name__}: {e}"}), flush=True)
        elif tipo == "registrar_anuncio":
            print(json.dumps({"anuncio": arg}), flush=True)
        elif tipo == "request_music":  # R11: campainha tocando, a música vem da VM em até music_wait_s
            asyncio.ensure_future(self._pedir_musica(arg))
        elif tipo == "music_ramp":  # a música do alarme entrou: sobe de 10% a 100% se houver alarme crescente
            if self.cfg.get("alarm_ramp_s", 0) > 0:
                self.ducker.ramp_to(10, self.cfg["alarm_ramp_s"], time.monotonic())
        elif tipo == "aviso_nao_atendido":
            asyncio.ensure_future(self._avisar_nao_atendido(arg))
        elif tipo == "abertura_turno":  # the green button reopened the mic of an open conversation: the next turn is the button's
            self.proto.marcar_abertura(arg, time.monotonic())
        elif tipo == "avisar_bot" and arg == ("end_candidate_forced", None):
            # spec 2026-12-14 parte 4: "terminei". A proposta com `forced`; quem encerra é a decisão do servidor
            self._candidato_forcado()
        elif tipo == "avisar_bot":
            # Tarefa 12: o início da primeira fala grava a direção do disparo (uma vez). A replayed start of speech
            # already over at the connection does not: it may be a false wake, and the history keeps 7 days
            if arg == "speech_started" and not self.maestro.start_replays_ended_speech:
                self._commit_historico()
            if self.conexao:
                dados = {}
                if self.dois_feixes and self.ouvido is not None and arg in ("speech_started", "speech_stopped"):
                    agora = time.monotonic()
                    if arg == "speech_started":
                        dados = {"tv_active": self.ouvido.tv_ativa(agora)}
                    else:  # the payload the capture thread took when the detector stopped, or one built now
                        dados = self._fim_payload or self.ouvido.fim_agora(agora, *self._beam_deg())[0]
                        self._fim_payload = None
                        self.ouvido.resumo.turno(dados["by"])
                    self.janela_pi.enviou(arg)
                if self.proto.oferecida and arg in ("speech_started", "speech_stopped"):
                    # spec 2026-12-14: turn id from the start of the conversation (the server ignores what it does not
                    # speak); the stop of a turn the server decided is not sent (the program closes it itself)
                    if arg == "speech_started":
                        dados = dict(dados, **self.proto.inicio(time.monotonic()))
                    else:
                        extra = self.proto.parada()
                        if extra is not None:
                            dados = dict(dados, **extra, **({"fallback": True} if self._stop_fallback else {}))
                self.conexao.enviar_mensagem(arg, dados)
                if self.dois_feixes:  # 22/12: a fala de quem chamou é a janela do bot (não a do detector de fala)
                    if arg == "speech_started":
                        self._pausa_fim = 0.0
                        self.fala_dir.comecou(time.monotonic(), dados.get("turn_id"))
                    elif arg == "speech_stopped":
                        self._fechar_fala()
        elif tipo == "frase":  # spec 2026-11-05: frase pré-gravada do primeiro boot
            self._tocar_frases([f"{SONS}/onboarding/{arg}.wav"])
        elif tipo == "onboarding":
            self.emissor.emitir("onboarding", arg)

    @staticmethod
    def timer_voz_path(timer_id):
        return os.path.join(TIMER_VOZ, f"{timer_id}.wav")

    def timer_ativo(self, timer_id):
        return any(t["id"] == timer_id for t in self.timers.consultar(time.time()))

    @staticmethod
    def _wav_legivel(caminho):
        try:
            with wave.open(caminho) as w:
                # o alto-falante recebe os quadros crus em 48 kHz, estéreo, 16 bits: outro formato tocaria como ruído
                return w.getnframes() > 0 and (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (48000, 2, 2)
        except (OSError, EOFError, wave.Error):
            return False

    def _aviso_do_timer(self, timer):
        """O aviso falado de um timer: o arquivo dele, senão o genérico do programa, senão nada (os beeps seguem)."""
        proprio = self.timer_voz_path(timer.get("id"))
        if self._wav_legivel(proprio):
            return proprio, "proprio"
        if self._wav_legivel(TIMER_GENERICO):
            return TIMER_GENERICO, "generico"
        return None, "sem_arquivo"

    def _limpar_timer_voz(self):
        """Apaga o aviso falado de todo timer que não está ativo nem tocando (partida, cancelamento, fim do alarme)."""
        manter = {t["id"] for t in self.timers.consultar(time.time())} | {t["id"] for t in self.maestro._timers_tocando()}
        tm.limpar_voz(TIMER_VOZ, manter)

    @staticmethod
    def _arquivo_anuncio(anuncio_id):
        return os.path.join(ANUNCIOS, f"{anuncio_id}.wav")

    @staticmethod
    def _limpar_anuncios():
        """Na partida apaga o que sobrou (`*.wav`, `*.tmp`) e garante a pasta."""
        try:
            os.makedirs(ANUNCIOS, exist_ok=True)
            for nome in os.listdir(ANUNCIOS):
                if nome.endswith((".wav", ".tmp")):
                    os.unlink(os.path.join(ANUNCIOS, nome))
        except OSError as e:
            print(json.dumps({"anuncios_limpar_erro": f"{type(e).__name__}: {e}"}), flush=True)

    def _som_anuncio(self):
        """A campainha configurada; sem o arquivo, a sintética `anuncio_a.wav` (sons.garantir a cria)."""
        caminho = f"{SONS}/{self.cfg['sons'].get('anuncio', '')}"
        return caminho if os.path.isfile(caminho) else f"{SONS}/anuncio_a.wav"

    def _servidor_anuncios(self):
        """O servidor de anúncios do gateway, ou None: então o player fica desligado."""
        try:
            host = urllib.parse.urlsplit(self.cfg.get("endereco_friday") or "").hostname
        except ValueError:
            return None
        if not host:
            return None
        return f"[{host}]:{PORTA_STREAM_ANUNCIOS}" if ":" in host else f"{host}:{PORTA_STREAM_ANUNCIOS}"

    def _calar_player(self, hold_s):
        try:
            self.player.silence(hold_s)
        except Exception as e:
            print(json.dumps({"announce_player_error": f"silence: {type(e).__name__}: {e}"}), flush=True)

    def _registrar_audio(self, anuncio_id, audio):
        """Uma linha por anúncio: "stream", "file", "cut" (antes de soar) ou "error"."""
        if self._anuncio_sem_registro != anuncio_id:
            return
        self._anuncio_sem_registro = None
        print(json.dumps({"anuncio": anuncio_id, "audio": audio}), flush=True)

    def _duracao_anuncio(self, anuncio_id):
        caminhos = [self._som_anuncio(), self._arquivo_anuncio(anuncio_id)]
        return caminhos, sum(self._duracao_wav(c) for c in caminhos)

    def _parar_tarefa_anuncio(self):
        self._anuncio_no_player = False
        if self._anuncio_tarefa:
            self._anuncio_tarefa.cancel()
            self._anuncio_tarefa = None

    async def _esperar_anuncio(self, anuncio_id):
        """Spec 2026-12-23 §7.3: espera o stream; sem o início, toca o arquivo. Depois que o stream começou, nada se
        repete, aconteça o que acontecer."""
        tarefa, comecou, terminou = asyncio.current_task(), False, False
        try:
            _, duracao = self._duracao_anuncio(anuncio_id)
            comecou = await self.player.wait_start(ANUNCIO_ESPERA_INICIO_S)
            # Python 3.11: o wait_for pode engolir um cancelamento que chega junto com o resultado
            if self._anuncio_tarefa is not tarefa:
                return
            if comecou:
                self._registrar_audio(anuncio_id, "stream")
                terminou = await self.player.wait_end(duracao + ANUNCIO_FOLGA_FIM_S)
        except Exception as e:
            print(json.dumps({"announce_player_error": f"{anuncio_id}: {type(e).__name__}: {e}"}), flush=True)
        if self._anuncio_tarefa is not tarefa:
            return
        if comecou:
            if not terminou:  # pode ainda estar soando, e em repouso a palavra ativa não o corta
                self._calar_player(ANUNCIO_CORTE_S)
            self._anuncio_acabou(anuncio_id)
        else:
            await self._tocar_anuncio(anuncio_id)

    def _anuncio_acabou(self, anuncio_id):
        if self._anuncio_tarefa is asyncio.current_task():
            self._anuncio_tarefa, self._anuncio_no_player = None, False
        self.evento("anuncio_fim", anuncio_id)

    async def _tocar_anuncio(self, anuncio_id):
        """Campainha + fala, uma depois da outra, e o fim vai ao maestro. Falha (arquivo ausente, WAV inválido) também
        termina: o maestro nunca fica preso em ANUNCIO. A música baixa sozinha: `should_duck` abaixa com o maestro
        fora de `parada` (e restaura 1 s depois do fim), então não há ducking próprio aqui."""
        try:
            caminhos, duracao = self._duracao_anuncio(anuncio_id)
            # nunca stream e arquivo juntos: o player fica parado enquanto o arquivo soa
            self._calar_player(duracao + ANUNCIO_FOLGA_ARQUIVO_S)
            self._anuncio_no_player = False
            self._registrar_audio(anuncio_id, "file")
            for c in caminhos:
                self.alto.tocar_wav(c)
            await asyncio.sleep(duracao)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(json.dumps({"anuncio_erro": anuncio_id, "erro": f"{type(e).__name__}: {e}"}), flush=True)
            self._registrar_audio(anuncio_id, "error")
            self._calar_player(ANUNCIO_CORTE_S)  # um stream atrasado não pode soar em repouso
        self._anuncio_acabou(anuncio_id)

    def _tocar_frases(self, caminhos):
        for c in caminhos:
            if os.path.isfile(c):
                self.alto.tocar_wav(c)
            else:
                print(json.dumps({"frase_ausente": os.path.basename(c)}), flush=True)

    def _efeitos_provisionamento(self, efeitos, resposta):
        """Efeitos em tupla de `comandos.executar` (play_phrases, ring, wake_word_test, open_presentation, set_area,
        server_down, system_error, ring_redraw, anel_flash).
        Devolve a resposta, corrigida se o maestro recusou (ex.: mudo)."""
        for ef in efeitos:
            if not isinstance(ef, tuple):
                continue
            nome, arg = ef
            if nome == "tocar_frases":
                self._tocar_frases(arg)
            elif nome == "anel":
                self.anel.show(arg)
                antes = self.maestro.updating_block
                self.maestro.updating(arg == "updating", time.monotonic())
                if self.maestro.updating_block and not antes:
                    print(json.dumps({"wake_words_off": "updating"}), flush=True)
            elif nome == "anel_previa":  # botão de prévia: um estado por vez, sem composição; None volta
                self.anel.preview(arg)
            elif nome == "update_pendente":
                self.anel.set_pending(arg)
            elif nome == "anel_flash":  # agente antigo: `ring: error` sem prévia é o erro momentâneo
                self.anel.flash_error()
            elif nome == "server_down":  # o agente manda a cada check (60 s); só imprime quando muda
                self.anel.set_server_down(arg)
                if arg != self._server_down_visto:
                    self._server_down_visto = arg
                    print(json.dumps({"server_down": arg}), flush=True)
            elif nome == "ring_redraw":
                self.anel.redraw()
            elif nome == "system_error":
                self.anel.set_system_error(arg)
            elif nome == "contagem":
                self._contagem(*arg)
            elif nome == "timers_parar":
                parados, acoes = self.maestro.parar_alarmes(time.monotonic(), arg)
                for tipo, a in self.maestro._filtrar(acoes):
                    self._agir(tipo, a)
                resposta = dict(resposta, parados=parados, tocando=bool(self.maestro._timers_tocando()))
            elif nome == "teste_palavra":
                self.evento("teste_palavra", arg)
            elif nome == "aprender_tv":
                if self.xvf is None or self.doa_regra is None:
                    resposta = dict(resposta, ok=False, erro="sem a placa XVF3800")
                elif self.doa_regra.ocupada:
                    resposta = dict(resposta, ok=False, erro="a calibração da TV já está em andamento")
                else:
                    self._comecar_aprender_tv()
            elif nome == "calibracao_voz":  # Tarefa 13: 60 s do canal 0 (só XVF, só com a conversa fechada: comandos)
                if self.feixe is None:
                    resposta = dict(resposta, ok=False, erro="sem a placa XVF3800")
                elif self._calibracao is not None:
                    resposta = dict(resposta, ok=False, erro="busy")
                else:
                    self._calibracao = []
            elif nome == "apresentacao":
                self.evento("abrir_apresentacao", arg)
                if self.maestro.estado != "conectando":
                    resposta = dict(resposta, ok=False, erro="a conversa de apresentação não abriu (mudo ou ocupado)")
            elif nome == "onboarding":
                self.emissor.emitir("onboarding", arg)
        return resposta

    def comando_porta(self, cmd):
        """POST /command da porta local (agente do satélite): mesmos comandos da conversa, sem o id da conversa."""
        cmd = dict(cmd, id=cmd.get("id"))
        resposta, efeitos = comandos.executar(cmd, self.volume, self.timers, time.time(), self.vozes,
                                              sons_dir=SONS, estado_maestro=self.maestro.estado)
        if "bip_volume" in efeitos:
            self.alto.tocar_wav(self._som("volume"))
        resposta = self._efeitos_provisionamento(efeitos, resposta)
        if cmd.get("acao") == "timer_cancelar":
            self._limpar_timer_voz()
        if not (cmd.get("acao") == "server_down" and resposta.get("ok")):  # 60 s: não polui o log
            print(json.dumps({"comando_porta": cmd.get("acao"), "ok": resposta.get("ok")}), flush=True)
        return resposta

    def _parar_alarme(self):
        if self._alarme:
            self._alarme.cancel()
            self._alarme = None
            self.alto.limpar()

    async def _repetir_alarme(self):
        caminho = self._som("alarme")
        with wave.open(caminho) as w:
            volta = w.getnframes() / w.getframerate()
        while True:
            self.alto.tocar_wav(caminho)
            await asyncio.sleep(volta)

    async def _avisar_bot(self, corpo, prazo_s=15):
        """POST /satellite_alert (Telegram do dono; cadastro_voz também vira entrega falada). Sem o add-on, fica só
        no journal."""
        corpo = dict(corpo, satelite_id=self.sid)
        try:
            async with aiohttp.ClientSession() as s:
                async with s.post(f"{self.cfg['endereco_friday']}/satellite_alert", json=corpo, ssl=False,
                                  headers={"Authorization": f"Bearer {self.cfg['senha_porta_local']}"},
                                  timeout=aiohttp.ClientTimeout(total=prazo_s, sock_connect=10)) as r:
                    resultado = r.status
        except Exception as e:
            resultado = type(e).__name__
        print(json.dumps({"aviso_bot": corpo.get("tipo"), "resultado": resultado}), flush=True)
        return resultado

    def _limpar_aprendizagem_interrompida(self):
        """Na partida: gravação ou treino que um reinício cortou. Devolve o nome de quem precisa ficar sabendo."""
        cortadas = self.vozes.cortadas()  # o corte foi durante a gravação do resultado: volta tudo
        copias = glob.glob(os.path.join(pw.MODELOS, "*.anterior"))
        for copia in copias if cortadas else []:  # antes das fichas: a cópia delas é a marca de que falta voltar
            os.replace(copia, copia.removesuffix(".anterior"))
        nomes = self.vozes.limpar_novos(cortadas)  # Review Focus 4
        for ident in cortadas:
            self.vozes.voltar_copia(ident)
        for orfao in glob.glob(os.path.join(pw.MODELOS, ".verificador-*.pkl")) + copias:  # do treino que não terminou
            try:
                os.remove(orfao)
            except OSError:
                pass
        if nomes:
            print(json.dumps({"aprendizagem": "pastas_novas_apagadas", "n": len(nomes)}), flush=True)
        return nomes

    async def _avisar_interrompidas(self, nomes, esperas=ESPERAS_AVISO_INTERROMPIDO):
        """Logo depois da partida a rede ou o outro lado podem não estar de pé: tenta de novo, menos quando recusam."""
        for nome in nomes:
            corpo = {"tipo": "cadastro_voz", "nome": nome, "aprovado": False, "numeros": {},
                     "motivo": "reiniciei antes de terminar de aprender; é só pedir de novo"}
            for espera in esperas:
                await asyncio.sleep(espera)
                # the server answers only after it sent the message, slowly right after a power cut: giving up early and
                # asking again would tell the person twice
                resultado = await self._avisar_bot(corpo, prazo_s=180)
                if isinstance(resultado, int) and resultado < 500:
                    break

    async def _post_musica(self, query):
        """POST /satellite_media na VM (mesmo padrão do /satellite_alert): resposta {"ok": bool, "title"?}."""
        async with aiohttp.ClientSession() as s:
            async with s.post(f"{self.cfg['endereco_friday']}/satellite_media", json={"query": query}, ssl=False,
                              headers={"Authorization": f"Bearer {self.cfg['senha_porta_local']}"},
                              timeout=aiohttp.ClientTimeout(total=8)) as r:
                return await r.json() if r.status == 200 else {"ok": False, "status": r.status}

    async def _pedir_musica(self, arg):
        """Qualquer coisa que não seja `ok` (erro, prazo, HTTP != 200) = music_failed: o alarme segue como sempre."""
        try:
            ok = bool((await self._post_musica(arg["query"])).get("ok"))
        except Exception as e:
            print(json.dumps({"music_request_error": f"{type(e).__name__}: {e}"}), flush=True)
            ok = False
        self.evento("music_started" if ok else "music_failed", arg["timer_id"])

    async def _avisar_nao_atendido(self, t):
        """Spec 2026-10-12 D14: o add-on manda ao Telegram do dono."""
        await self._avisar_bot({"tipo": "timer_nao_atendido", "nome": t.get("nome"),
                                "duracao_s": t.get("duracao_s"), "venceu_em": t.get("termino")})

    def comando(self, cmd):
        volume_antes = self.volume.normal
        resposta, efeitos = comandos.executar(cmd, self.volume, self.timers, time.time(), self.vozes,
                                              sons_dir=SONS, estado_maestro=self.maestro.estado)
        resposta = self._efeitos_provisionamento(efeitos, resposta)
        if cmd.get("acao") == "timer_cancelar":
            self._limpar_timer_voz()
        if self.volume.normal != volume_antes:
            self.emissor.emitir("config", {"mudancas": {"volume_pct": self.volume.normal}, "origem": "voz"})
        if "bip_volume" in efeitos:
            self.alto.tocar_wav(self._som("volume"))
        if cmd.get("acao") == "vozes_consultar" and resposta.get("ok") is not False:
            # 23/11: as palavras que a gravação cobre neste aparelho (as que têm a fala gravada)
            resposta = dict(resposta, palavras=[pw.nome_falado(w) for w in pw.escolher(self.cfg, SONS)["gravar"]])
        if "cadastro" in efeitos:  # §4.4: o maestro só aceita com a conversa aberta
            ja = self.vozes.palavras_de(resposta["id_pessoa"])
            sel = pw.escolher(self.cfg, SONS, ja)  # 23/11: quais palavras esta gravação cobre
            if not sel["gravar"]:
                resposta = {"id": cmd.get("id"), "ok": False,
                            "erro": "nenhuma palavra tem a fala gravada para guiar a gravação"}
                print(json.dumps({"comando": cmd.get("acao"), "ok": False}), flush=True)
                if self.conexao:
                    self.conexao.enviar_mensagem("resposta", resposta)
                return
            resposta = dict(resposta, palavras=[pw.nome_falado(w) for w in sel["gravar"]],
                            gravacao_s=cadastro.gravacao_prevista_s(len(sel["gravar"])))
            if ja and set(ja) - set(sel["gravar"]):
                resposta["ja_cadastrada_em"] = [pw.nome_falado(w) for w in ja]
            if sel["puladas"]:
                resposta["sem_fala_gravada"] = [pw.nome_falado(w) for w in sel["puladas"]]
            self._agendado = {"nome": resposta["nome"], "id": resposta["id_pessoa"], "palavras": sel["gravar"]}
            self.evento("cadastro_agendado", self._agendado)
            if self.maestro.publico()["cadastro"]:
                self.vozes.ocupado = True
            else:
                resposta = {"id": cmd.get("id"), "ok": False, "erro": "a conversa já tinha terminado; nada foi agendado"}
        print(json.dumps({"comando": cmd.get("acao"), "ok": resposta.get("ok")}), flush=True)
        if self.conexao:
            self.conexao.enviar_mensagem("resposta", resposta)

    def campainha(self, entrega_id, tipo=None):
        # com um aviso esperando o veredito a campainha entra na fila, como com a conversa aberta (a palavra vem antes)
        resposta, acoes = self.maestro.campainha(entrega_id, time.monotonic(), ocupado=self._claim_pendente, tipo=tipo)
        print(json.dumps({"campainha": entrega_id, "resposta": resposta, "estado": self.maestro.estado}), flush=True)
        for tipo, arg in acoes:
            self._agir(tipo, arg)
        return resposta

    def anuncio(self, anuncio_id, idade_s=0, sync=False):
        """POST /announce (spec 2026-11-20): o WAV já está em ANUNCIOS; o maestro decide tocar, enfileirar ou calar.
        `idade_s` = há quanto tempo o bot recebeu o pedido (os 5 min contam de lá)."""
        repetido = self.maestro.anuncio_conhecido(anuncio_id)
        resposta, acoes = self.maestro.anuncio(anuncio_id, time.monotonic(), ocupado=self._claim_pendente,
                                               idade_s=idade_s, sync=sync and self.player.running)
        print(json.dumps({"anuncio": anuncio_id, "resposta": resposta, "estado": self.maestro.estado}), flush=True)
        if resposta == "calado" and not repetido:  # não perturbe: o maestro não toca nem enfileira, então o arquivo não tem dono
            acoes = [("registrar_anuncio", {"id": anuncio_id, "resultado": "calado"}),
                     ("anuncio_apagar", anuncio_id)]
        for tipo, arg in acoes:
            self._agir(tipo, arg)
        return resposta

    def apertou_volume(self, delta):
        antes = self.volume.normal
        self.volume.apertou(delta, time.monotonic())
        if self.volume.normal != antes:
            self.emissor.emitir("config", {"mudancas": {"volume_pct": self.volume.normal}, "origem": "botao"})
        print(json.dumps({"botao_volume": delta, "posicao": self.volume.posicao, "pct": self.volume.atual}), flush=True)

    def _som_aprendizagem(self, nome):
        if nome == "bipe":
            return self._som("volume")
        if nome.startswith("intro_"):  # 23/11: a fala de apresentação de cada palavra extra
            return pw.arquivo_da_intro(nome[len("intro_"):], SONS)
        caminho = f"{SONS}/{self.cfg['sons'].get('aprendizagem_' + nome, '')}"
        return caminho if os.path.isfile(caminho) else self._som(SONS_RESERVA[nome])

    @staticmethod
    def _duracao_wav(caminho):
        with wave.open(caminho) as w:
            return w.getnframes() / w.getframerate()

    def _acao_cadastro(self, arg):
        if arg == "iniciar":
            a, agora = self._agendado, datetime.datetime.now()
            pasta = self.vozes.pasta_nova(a["id"], agora)
            palavras_ = a.get("palavras") or [pw.PRINCIPAL]
            falas = ["bipe", "mudar_lugar", "fala_livre", "fim"] + [
                "intro" if w == pw.PRINCIPAL else f"intro_{w}" for w in palavras_]
            dur = {k: self._duracao_wav(self._som_aprendizagem(k)) for k in falas}
            self._cad = {"nome": a["nome"], "id": a["id"], "pasta": pasta, "gravador": cadastro.Gravador(pasta),
                         "palavras": palavras_, "roteiro": cadastro.Roteiro(dur, time.monotonic(), palavras_)}
            self.vozes.anotar_nome(pasta, a["nome"])
            print(json.dumps({"aprendizagem": "inicio", "id": a["id"]}), flush=True)
            self.emissor.emitir("conversa", {"estado": "aberta"})  # 05/11: para o HA, a gravação continua a conversa
        elif arg in ("cancelar", "interromper"):
            c, self._cad = self._cad, None
            if c:
                c["gravador"].fechar()
                self.vozes.descartar(c["pasta"])
            self.alto.limpar()
            self.vozes.ocupado = False
            print(json.dumps({"aprendizagem": arg, "id": c["id"] if c else None}), flush=True)
            if c:
                self.emissor.emitir("conversa", {"estado": "fechada"})
            if arg == "cancelar":
                self.alto.tocar_wav(self._som_aprendizagem("cancelada"))
            elif c:  # D20: o timer interrompeu; o dono fica sabendo pelo aviso
                asyncio.ensure_future(self._avisar_bot({"tipo": "cadastro_voz", "nome": c["nome"], "aprovado": False,
                                                        "motivo": "a gravação foi interrompida por um timer",
                                                        "numeros": {}}))
        elif arg == "cancelar_agendado":
            self.vozes.ocupado = False
            if self.maestro.estado != "alarme":
                self.alto.tocar_wav(self._som_aprendizagem("cancelada"))
            print(json.dumps({"aprendizagem": "cancelar_agendado"}), flush=True)

    def _tique_cadastro(self):
        c = self._cad
        if not c:
            return
        for acao, v in c["roteiro"].tique(time.monotonic()):
            if acao == "som":
                self.alto.tocar_wav(self._som_aprendizagem(v))
            elif acao == "janela":
                c["gravador"].abrir(v)
            elif acao == "fechar_janela":
                c["gravador"].fechar()
            elif acao == "terminar":
                self._cad = None
                c["gravador"].finalizar()  # 16/10: sessão contínua + marcas (o treino roda o modelo no contínuo)
                self.evento("cadastro_fim")
                self.emissor.emitir("conversa", {"estado": "fechada"})
                threading.Thread(target=self._treinar, args=(c["id"], c["nome"], c["pasta"], c["palavras"]),
                                 daemon=True).start()

    def _treinar(self, ident, nome, pasta, palavras_=(pw.PRINCIPAL,)):
        """Um processo separado com nice 19 POR PALAVRA, uma de cada vez (a Pi 3 não aguenta dois pesados): os laços
        da extração não disputam o GIL com a captura, e uma falta de memória mata só o treino (1 GB). Cada palavra é
        julgada sozinha. Task 11b (dono, 15/12): a entrada do verificador é fixa (0,2) e o aprendizado não a grava. O
        limiar da palavra sai da última medida da VM (disparos sem a palavra por hora no som da sala, calculados à noite
        com o verificador do aprendizado anterior); o verificador aprovado agora vai para a VM medir na próxima noite.
        O limiar posto à mão nunca muda. A Pi não espera nenhuma conta da VM."""
        baseline = self._buscar_baseline()
        modelos = {p["nome"]: p["arquivo"] for p in pw.todas(self.cfg)}
        em_uso = {p: pw.limiar_em_uso(self.cfg, p) for p in palavras_}  # lido no começo, antes de qualquer mudança
        resultados = []
        for palavra in palavras_:
            antes = {x["id"]: self.vozes.aceitas_de(x["id"], palavra) for x in self.vozes.listar() if x["id"] != ident}
            anterior, manual = em_uso[palavra]
            medida = {"ok": False} if manual else self._agente("/v1/local/wake_rates/result", {"word": palavra})
            args = json.dumps({"ident": ident, "nome": nome, "pasta": pasta, "limiar_voz": self.cfg["limiar_voz_palavra"],
                               "antes": antes, "palavra": palavra, "modelo": modelos.get(palavra), "anterior": anterior,
                               "paciencia": pw.paciencia_de(self.cfg, palavra)},
                              ensure_ascii=False)
            try:
                p = subprocess.run(["nice", "-n", "19", sys.executable, os.path.join(os.path.dirname(__file__),
                                    "treino_verificador.py"), "--executar", args], capture_output=True, text=True,
                                   timeout=3600)
                linhas = [l for l in p.stdout.splitlines() if l.startswith("{")]
                if p.returncode != 0 or not linhas:
                    raise RuntimeError(f"código {p.returncode}: {(p.stderr or '').strip()[-200:]}")
                r = vfmod.finalizar(json.loads(linhas[-1]), antes, anterior, manual, lambda tmp: medida,
                                    lambda c: os.path.exists(c) and os.remove(c))
                envio = None
                if r.get("aprovado") and r.get("modelo_tmp"):  # a VM mede este verificador na próxima noite
                    envio = self._agente("/v1/local/wake_rates", {
                        "word": palavra, "verifier": r["modelo_tmp"], "model": modelos.get(palavra),
                        "voice_threshold": self.cfg["limiar_voz_palavra"], "previous": r.get("limiar_palavra"),
                        "words": [x["nome"] for x in pw.todas(self.cfg)],
                        "device": self.cfg.get("comodo")})  # os avisos da VM dizem que satélite é (dono 16/12)
                avisado = self._estado_limiar().get(palavra, False)
                r["avisos"], avisado = vfmod.avisos_do_limiar(r, pw.nome_falado(palavra), anterior, manual, envio, avisado)
                self._gravar_estado_limiar(palavra, avisado)
            except Exception as e:
                print(json.dumps({"aprendizagem": "erro_no_treino", "palavra": palavra,
                                  "erro": f"{type(e).__name__}: {e}"}, ensure_ascii=False), flush=True)
                r = {"aprovado": False, "motivo": "algo falhou enquanto eu aprendia; é só pedir de novo", "numeros": {}}
            r["palavra"] = palavra
            resultados.append(r)
        shutil.rmtree(negativos.BASELINE, ignore_errors=True)  # a linha de base só vale para este treino
        if baseline:
            resultados[0]["negativos_baixados"] = baseline
        self.loop.call_soon_threadsafe(self._fim_do_treino, ident, nome, pasta, resultados)

    def _agente(self, rota, corpo, timeout=180, rotulo="sala"):
        """POST na porta local do agente; falha devolve {"ok": False} (o aprendizado segue sem a medida da sala).
        `rotulo` vai no diário no lugar de "aprendizagem": o passo da manhã passa "limiar_diario"."""
        try:
            req = urllib.request.Request(
                self.cfg["agente_url"] + rota, method="POST", data=json.dumps(corpo).encode(),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.cfg['senha_porta_local']}"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                r = json.loads(resp.read().decode())
        except Exception as e:  # noqa: BLE001 - sem agente, sem VM ou sem credencial
            r = {"ok": False, "error": type(e).__name__}
        print(json.dumps({"aprendizagem": rotulo, "rota": rota, "palavra": corpo.get("word"),
                          **{k: v for k, v in r.items() if k in ("ok", "error", "hours", "queued", "rates")}}), flush=True)
        return r

    def _estado_limiar(self):
        try:
            with open(LIMIAR_ESTADO) as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _gravar_estado_limiar(self, palavra, avisado):
        """Task 11b: lembra o aviso de "pouco som da sala" já dado, para avisar uma vez só (rearma quando houver)."""
        d = dict(self._estado_limiar(), **{palavra: bool(avisado)})
        try:
            os.makedirs(os.path.dirname(LIMIAR_ESTADO), exist_ok=True)
            tmp = LIMIAR_ESTADO + ".tmp"
            with open(tmp, "w") as f:
                json.dump(d, f)
            os.replace(tmp, LIMIAR_ESTADO)
        except OSError:
            pass

    def _estado_limiar_diario(self):
        try:
            with open(LIMIAR_DIARIO_ESTADO) as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _marcar_limiar_diario(self, palavra, dia):
        """Guarda o último dia resolvido da palavra (sobrevive a reinício: no máximo uma aplicação por palavra por dia)."""
        self._limiar_diario_mem[palavra] = dia  # a memória segura o dia até o reinício, mesmo se a escrita falhar
        d = dict(self._estado_limiar_diario(), **{palavra: dia})
        try:
            os.makedirs(os.path.dirname(LIMIAR_DIARIO_ESTADO), exist_ok=True)
            tmp = LIMIAR_DIARIO_ESTADO + ".tmp"
            with open(tmp, "w") as f:
                json.dump(d, f)
            os.replace(tmp, LIMIAR_DIARIO_ESTADO)
        except OSError as e:
            print(json.dumps({"limiar_diario_estado_erro": f"{type(e).__name__}: {e}"}), flush=True)

    def _ocupado_para_limiar(self):
        """Conversa aberta (a conexão com o bot, ou o maestro fora de `parada`) ou aprendizado de voz em curso. Não uso
        `_conversa_escuta`: ela só existe com o feixe de escuta (XVF3800); o MK1 nunca a liga."""
        return (self.conexao is not None or self.maestro.estado in ESTADOS_DE_CONVERSA
                or bool(getattr(self.vozes, "ocupado", False)))

    def _no_loop(self, fn):
        """Roda `fn` no laço do asyncio (de uma thread) e devolve o resultado: a configuração só muda por lá."""
        pronto, saida = threading.Event(), {}

        def rodar():
            try:
                saida["r"] = fn()
            except BaseException as e:  # noqa: BLE001 - volta para quem chamou
                saida["e"] = e
            pronto.set()
        self.loop.call_soon_threadsafe(rodar)
        if not pronto.wait(60):
            raise TimeoutError("o laço não rodou a mudança")
        if "e" in saida:
            raise saida["e"]
        return saida.get("r")

    def _limiar_diario_passo(self, agora, no_loop=None):
        """Passo da manhã (spec 2026-12-19-wake-threshold-daily-apply): para cada palavra ainda não resolvida hoje, lê o
        resultado da VM e aplica o limiar da noite, ou manda o verificador instalado quando a VM mediu outro. Bloqueia
        na rede (`_agente`): quem chama a partir do laço usa uma thread, com `no_loop` para mudar a configuração no
        laço. Devolve as decisões tomadas (uma por palavra tratada)."""
        if not ld.na_janela(agora):
            return []
        dia = agora.date().isoformat()
        if self._ocupado_para_limiar():
            if self._limiar_diario_ocupado_dia != dia:  # uma linha por dia, não uma por tentativa de 30 min
                self._limiar_diario_ocupado_dia = dia
                print(json.dumps({"limiar_diario": "ocupado"}), flush=True)
            if not ld.na_janela(agora + datetime.timedelta(seconds=ld.REPETIR_S)):  # a última tentativa da janela
                feitas = dict(self._estado_limiar_diario(), **self._limiar_diario_mem)
                for p in pw.todas(self.cfg):
                    if feitas.get(p["nome"]) != dia:
                        print(json.dumps({"limiar_diario": p["nome"], "acao": "pulado", "motivo": "ocupado"}),
                              flush=True)
            return []
        no_loop = no_loop or (lambda fn: fn())
        feitas, cfg = dict(self._estado_limiar_diario(), **self._limiar_diario_mem), self.cfg
        modelos = {p["nome"]: p["arquivo"] for p in pw.todas(cfg)}
        decisoes = []
        for p in list(modelos):
            if feitas.get(p) == dia:
                continue
            anterior, manual = pw.limiar_em_uso(cfg, p)
            ligado = pw.verificador_em_uso(cfg, p)
            sha = ld.sha256_de(pw.verificador_de(p))
            # manual, sem verificador ligado ou sem arquivo legível: sem VM (não há o que comparar)
            resposta = (None if (manual or not ligado or sha is None)
                        else self._agente("/v1/local/wake_rates/result", {"word": p}, rotulo="limiar_diario"))
            d = dict(ld.decidir(cfg, p, sha, resposta), palavra=p)
            do_resultado = (isinstance(resposta, dict) and bool(resposta.get("ok"))
                            and resposta.get("verifier_sha256") == sha)  # o resultado é deste verificador
            registro = {"limiar_diario": p, "acao": d["acao"], **({"motivo": d["motivo"]} if "motivo" in d else {}),
                        **({"novo": d["novo"]} if "novo" in d else {})}
            if d["acao"] == "enviar":
                envio = self._agente("/v1/local/wake_rates", {
                    "word": p, "verifier": pw.verificador_de(p), "model": modelos[p],
                    "voice_threshold": cfg["limiar_voz_palavra"], "previous": anterior,
                    "words": list(modelos), "device": cfg.get("comodo")},  # como o aprendizado manda
                    rotulo="limiar_diario")
                if not (envio or {}).get("ok"):  # o envio falhou: não gasta o dia, tenta de novo em 30 min
                    d = dict(d, motivo="vm fora: envio falhou")
                    registro["motivo"] = d["motivo"]
            elif d["acao"] == "aplicar":
                try:
                    r = no_loop(lambda: self._aplicar_limiar_diario(p, d))
                    if r == "ocupado":  # uma conversa abriu enquanto a VM respondia: nada muda, tenta em 30 min
                        d = dict(d, acao="nada", motivo="vm fora: ocupado")
                        registro["acao"], registro["motivo"] = "nada", "ocupado"
                    elif not r:  # valor já igual (ou virou manual)
                        d = dict(d, acao="nada", motivo="sem mudança")
                        registro["acao"], registro["motivo"] = "nada", "sem mudança"
                except Exception as e:  # noqa: BLE001 - nada gravado, nada avisado: tenta de novo em 30 min
                    registro["erro"] = f"{type(e).__name__}: {e}"
                    print(json.dumps(registro, ensure_ascii=False), flush=True)
                    decisoes.append(d)
                    continue
            decisoes.append(d)
            print(json.dumps(registro, ensure_ascii=False), flush=True)
            if str(d.get("motivo", "")).startswith("vm fora"):  # VM fora: não gasta o dia, tenta de novo
                continue
            if d["acao"] == "nada" and do_resultado and not ld.resultado_de_hoje(resposta, agora):
                # a VM ainda guarda a medida da noite anterior (a desta madrugada pode terminar depois das 06:15):
                # "mesmo valor"/motivo da sala nela não resolve o dia; tenta de novo em 30 min, até 09:30
                print(json.dumps({"limiar_diario": p, "adiado": "resultado de antes de hoje"}), flush=True)
                continue
            self._marcar_limiar_diario(p, dia)
        return decisoes

    def _aplicar_limiar_diario(self, palavra, d):
        """No laço: grava o limiar novo, vale já e avisa o dono. True se mudou, False se o valor guardado já era esse
        (nada a gravar, nada a avisar), "ocupado" se uma conversa abriu desde o começo do passo. Levanta se não
        conseguiu gravar (sem aviso)."""
        if self._ocupado_para_limiar():
            return "ocupado"
        if pw.limiar_em_uso(self.cfg, palavra)[1]:  # o dono pôs à mão enquanto a VM respondia
            return False
        novo = cfgmod.validar_mudancas(self.cfg, pw.mudanca_de_limiar(self.cfg, palavra, d["novo"]))
        if pw.limiar_em_uso(novo, palavra)[0] == pw.limiar_em_uso(self.cfg, palavra)[0]:
            return False
        cfgmod.gravar(CFG, novo)
        self.ao_mudar_config(novo, origem="config")
        self.emissor.emitir("aviso", {"aviso": "wake_threshold_changed", "word": pw.nome_falado(palavra),
                                      "old": d["anterior"], "new": d["novo"], "rate": d["taxa"]})
        return True

    def _limiar_diario_tique(self, mono):
        """Do tique (laço): a cada REPETIR_S, dentro da janela da manhã, o passo roda numa thread (a rede bloqueia)."""
        if mono < self._limiar_diario_em or self._limiar_diario_rodando:
            return
        if not ld.na_janela(datetime.datetime.now()):
            self._limiar_diario_em = mono + 60
            return
        self._limiar_diario_em, self._limiar_diario_rodando = mono + ld.REPETIR_S, True

        def corpo():
            try:
                self._limiar_diario_passo(datetime.datetime.now(), self._no_loop)
            except Exception as e:  # noqa: BLE001 - nunca derruba o programa
                print(json.dumps({"limiar_diario_erro": f"{type(e).__name__}: {e}"}), flush=True)
            finally:
                self._limiar_diario_rodando = False
        try:
            threading.Thread(target=corpo, daemon=True, name="limiar-diario").start()
        except Exception as e:  # noqa: BLE001 - sem thread: solta a trava, senão o passo nunca mais roda
            self._limiar_diario_rodando = False
            print(json.dumps({"limiar_diario_erro": f"thread: {type(e).__name__}: {e}"}), flush=True)

    def _comecar_aprender_tv(self):
        """Learn TV direction: a daemon thread runs doa.aprender_tv; the board is 'busy' (no lock on a word) meanwhile."""
        hist = doa.mediana_direcoes(DIRECOES, time.time())
        print(json.dumps({"tv_direction": {"started": True, "historico_deg": r1(
            None if hist is None else math.degrees(hist) % 360)}}), flush=True)
        self.doa_regra.ocupada = True
        self._ocioso_ok = False

        def correr():
            try:
                r = doa.aprender_tv(self.xvf, time.monotonic, time.sleep, lambda: self.maestro.estado != "parada", hist,
                                    ocioso=self._ocioso_depois_de_aprender)
            except Exception as e:  # noqa: BLE001
                r = {"result": "refused", "reason": "error", "azimuth_deg": None, "elevation_deg": None,
                     "spread_deg": None, "frames": 0, "energy_by_elevation": []}
                print(json.dumps({"tv_direction_error": f"{type(e).__name__}: {e}"}), flush=True)
            self.doa_regra.ocupada = False
            self.loop.call_soon_threadsafe(self._fim_aprender_tv, r)
        threading.Thread(target=correr, daemon=True, name="aprender-tv").start()

    def _alvo_escuta_agora(self):
        """Onde o canal 0 deve ficar agora: o feixe de escuta (graus) quando ele está ligado e a parada; senão None."""
        if not self._escuta_on() or not self.feixe.ligado or self.maestro.estado != "parada":
            return None
        return self.feixe.theta_deg

    def _ocioso_depois_de_aprender(self):
        """I5: o fim do aprender_tv (na thread dele) volta ao roteamento que o programa quer agora, não ao de fábrica."""
        self._ocioso_ok = bool(xvf_link.rotear_ocioso(self.xvf, self._alvo_escuta_agora()))

    def _fim_aprender_tv(self, r):
        # I5: o aprendizado mexeu nos registradores do canal 0: o cache do roteamento deixa de valer
        self._roteado, self._roteio_ok = None, self._ocioso_ok
        if not self._ocioso_ok:
            self._roteio_retry_em = time.monotonic() + 10.0
        if r.get("result") == "stored":
            try:
                mud = {"tv_azimuth_deg": r["azimuth_deg"], "tv_elevation_deg": r["elevation_deg"]}
                novo = cfgmod.validar_mudancas(self.cfg, mud)
                cfgmod.gravar(CFG, novo)
                self.cfg = novo
                print(json.dumps({"two_beam_config": cfgmod.resumo_dois_feixes(novo, self.placa)}), flush=True)
                self.emissor.emitir("config", {"mudancas": mud, "origem": "calibracao"})
            except Exception as e:  # noqa: BLE001
                r = dict(r, result="refused", reason="error")
                print(json.dumps({"tv_direction_error": f"{type(e).__name__}: {e}"}), flush=True)
        print(json.dumps({"tv_direction": r}), flush=True)
        self.emissor.emitir("tv_direction", r)

    def _fim_do_treino(self, ident, nome, pasta, resultados):
        aprovadas = {r["palavra"]: r for r in resultados if r.get("aprovado")}
        # quem usa a casa sem ter ensinado a voz numa palavra aprovada (lido antes de a config mudar)
        outros = [x for x in self.vozes.listar() if x["id"] != ident] if aprovadas else []
        faltam = {p: {"sem": [x["nome"] for x in outros if p not in self.vozes.palavras_de(x["id"])],
                      "primeira": not pw.verificador_em_uso(self.cfg, p)} for p in aprovadas}
        trocados, copiado, novo = [], False, None  # o que desfazer se a gravação dos arquivos falhar no meio
        try:
            if aprovadas:
                self.vozes.guardar_copia(ident)
                copiado = True
                for palavra, r in aprovadas.items():
                    destino = pw.verificador_de(palavra)
                    anterior = destino + ".anterior" if os.path.exists(destino) else None
                    if anterior:  # a second name, not a move: the word always has a verifier on the card
                        if os.path.exists(anterior):
                            os.remove(anterior)
                        os.link(destino, anterior)
                    trocados.append((destino, anterior))
                    os.replace(r["modelo_tmp"], destino)
                if len(aprovadas) < len(resultados):
                    self.vozes.copiar_reprovado(ident, pasta)  # a sessão segue para `aprovar`; a cópia é diagnóstico
                por_palavra = {p: {"aceitas": (r.get("numeros") or {}).get("aceitas")} for p, r in aprovadas.items()}
                self.vozes.aprovar(ident, nome, pasta, {"aceitas": por_palavra.get(pw.PRINCIPAL, {}).get("aceitas")}
                                   if pw.PRINCIPAL in por_palavra else {}, datetime.datetime.now(), por_palavra)
                novo = cfgmod.validar_mudancas(self.cfg, pw.mudancas_de_config(self.cfg, aprovadas))
                cfgmod.gravar(CFG, novo)
            else:
                self.vozes.guardar_reprovado(ident, pasta)  # 16/10: o último reprovado fica para diagnóstico
        except Exception as e:
            print(json.dumps({"aprendizagem": "erro_ao_guardar", "erro": f"{type(e).__name__}: {e}"},
                             ensure_ascii=False), flush=True)
            motivo = "não consegui guardar o que aprendi; é só pedir de novo"
            try:
                for destino, anterior in trocados:
                    if anterior:
                        os.replace(anterior, destino)
                    elif os.path.exists(destino):
                        os.remove(destino)
                if copiado:
                    self.vozes.voltar_copia(ident)
                for r in aprovadas.values():
                    if os.path.exists(r["modelo_tmp"]):
                        os.remove(r["modelo_tmp"])
            except OSError as e2:
                print(json.dumps({"aprendizagem": "desfazer_falhou", "erro": str(e2)}), flush=True)
            resultados = [dict(r, aprovado=False, motivo=motivo) for r in resultados]
            aprovadas, novo = {}, None
            self.vozes.descartar(pasta)
        else:
            self.vozes.largar_copia(ident)  # primeiro: sem ela, uma partida não desfaz mais nada
            for _, anterior in trocados:
                if anterior:
                    os.remove(anterior)
        self.vozes.ocupado = False
        if novo is not None:  # já gravado: uma falha ao aplicar não desfaz o cadastro
            mic_sets.MicSets().learned(placa.ler_placa())  # 29/12: a set borrowed from the other microphone is now this one's
            try:
                self.ao_mudar_config(novo, origem="config")
            except Exception as e:  # noqa: BLE001 - o resultado é avisado do mesmo jeito
                print(json.dumps({"aprendizagem": "aplicar_falhou", "erro": f"{type(e).__name__}: {e}"}), flush=True)

        def numeros(r):
            n = r.get("numeros") or {}
            return {"nova": n.get("nova"), "falsas_barradas": n.get("falsas_barradas")}
        print(json.dumps({"aprendizagem": "fim", "id": ident, "aprovado": bool(aprovadas),
                          "palavras": [{"palavra": r["palavra"], "aprovado": bool(r.get("aprovado")),
                                        "motivo": r.get("motivo"), "numeros": r.get("numeros") or {},
                                        "limiares": [r.get("limiar_verificador"), r.get("limiar_palavra")],
                                        "limiar_motivo": r.get("limiar_motivo"), "sala": r.get("sala"),
                                        "negativos": r.get("negativos")} for r in resultados]},
                         ensure_ascii=False), flush=True)
        for r in resultados:  # Task 11b: limiar mudado pela sala / pouco som da sala (avisos ao dono)
            for a in r.get("avisos") or []:
                if a["aviso"] != "wake_threshold_changed" or r.get("aprovado"):  # guardar falhou: nada mudou
                    self.emissor.emitir("aviso", a)
        recusada = next((r for r in resultados if not r.get("aprovado")), None)
        asyncio.ensure_future(self._avisar_bot({
            "tipo": "cadastro_voz", "nome": nome, "aprovado": bool(aprovadas),
            "motivo": recusada.get("motivo") if recusada else None,
            "numeros": numeros(next(iter(aprovadas.values()), resultados[0])),
            "palavras": [{"palavra": pw.nome_falado(r["palavra"]), "aprovado": bool(r.get("aprovado")),
                          "motivo": r.get("motivo"), "numeros": numeros(r),
                          **(faltam.get(r["palavra"], {}) if r.get("aprovado") else {})} for r in resultados]}))

    def _buscar_baseline(self):
        """23/11: ambiente próprio abaixo de MIN_AMBIENTE_S → pede ao agente local os negativos dos outros satélites
        que a VM conhece agora (satélite novo treina no 1º dia). Falha não impede o treino: o portão decide com o que
        houver e diz o que falta. Devolve o resumo do agente, ou None quando não precisou ou não conseguiu."""
        if negativos.total_s(negativos.listar(negativos.AMBIENTE)) >= negativos.MIN_AMBIENTE_S:
            return None
        try:
            req = urllib.request.Request(
                self.cfg["agente_url"] + "/v1/local/negatives", method="POST",
                data=json.dumps({"seconds": negativos.ALVO_NEGATIVOS_S}).encode(),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.cfg['senha_porta_local']}"})
            with urllib.request.urlopen(req, timeout=600) as resp:
                r = json.loads(resp.read().decode())
        except Exception as e:  # noqa: BLE001 - sem agente, sem VM ou sem credencial: segue sem a linha de base
            r = {"ok": False, "erro": type(e).__name__}
        print(json.dumps({"aprendizagem": "linha_de_base", **r}), flush=True)
        return r

    def _contagem(self, atraso, segundos):
        if segundos > 0:
            self.contagem.iniciar(time.monotonic(), atraso, segundos)
        elif self.contagem.cancelar():
            self._fim_contagem()

    def _fim_contagem(self):
        """O anel e o volume voltam ao que eram (no Jabra a contagem desenha com os LEDs de volume)."""
        self.anel.reapply()
        if self.volume.atual is not None:
            self.mixer_fino.reaplicar(self.volume.atual)

    # ---- feixe de escuta (spec tv-proof, Tarefa 12): só no XVF3800 e com a chave listen_beam ----
    def _escuta_on(self) -> bool:
        return self.feixe is not None and bool(self.cfg.get("listen_beam", True))

    def _fusao_ativa(self):
        """A fusão do feixe de escuta com o automático, ou None (MK1, XVF sem a chave, ou sem o worker de escuta)."""
        return self.fusao if (self.fusao is not None and self._escuta_on()) else None

    def _escuta_init(self):
        self.feixe = (feixe_escuta.FeixeEscuta(relogio=time.time,
                                               ligado_na_config=bool(self.cfg.get("listen_beam", True)),
                                               announced_deg=_load_announced_direction())
                      if self.xvf is not None else None)
        self.fusao = fusao.Fusao() if self.feixe is not None else None
        self.ouvinte, self._ouvinte_erro = None, None  # worker do feixe de escuta (processo) e último erro dele
        self._roteado, self._roteio_ok, self._roteio_retry_em = None, True, 0.0  # theta aplicado no canal 0
        self._conversa_escuta = False  # True entre o conectar e o fim da conversa (parada)
        self._ativacao_pendente, self._historico_pendente = None, None
        self._direcao_escuta, self._ultimo_aprender, self._escuta_saude_em = None, -math.inf, -math.inf
        self._parada_em = -math.inf  # monotonic do último parada: a taxa de captura espera TAXA_GRACA_S depois
        self.recentes0 = collections.deque(maxlen=PEDACOS_RECENTES)  # canal 0 (feixe de escuta): clipes do canal 0
        self.contexto0 = collections.deque(maxlen=375)
        self.resumo = resumo_hora.ResumoHora()  # Tarefa 13: contadores da hora do feixe de escuta
        self._hora_chave, self._amostra_em, self._tique_mono = None, -math.inf, None
        self._calibracao = None  # Tarefa 13: lista de quadros do canal 0 enquanto a calibração captura
        self._ocioso_ok = True  # I5: se o roteamento ocioso que o aprendizado da TV deixou na placa foi confirmado
        if self._escuta_on():
            self._escuta_aprender(time.time(), time.monotonic())
            if self.feixe.quer_ligado(time.time()):
                self._roteado = self.feixe.theta_deg

    def _escuta_aprender(self, agora_wall, agora_mono):
        res = escuta.aprender(escuta.ARQUIVO, agora_wall)
        print(json.dumps({"listen_direction": res}), flush=True)  # arranque, a cada amostra gravada e 1x por dia
        self._direcao_escuta = res
        self._ultimo_aprender = agora_mono
        announced_before = self.feixe.announced_deg
        events = self.feixe.aprendeu(res, agora_wall)
        if self.feixe.announced_deg != announced_before:  # only then: this runs on every recorded sample
            _save_announced_direction(self.feixe.announced_deg)
        self._emitir_avisos(events)

    def _escuta_config(self, novo, mudancas):
        self.feixe.configurar(bool(novo.get("listen_beam", True)))
        if self.ouvinte is not None and mudancas:  # palavra nova: o worker recarrega o modelo se a chave mudou
            self.ouvinte.atualizar_cfg(novo)

    def _model_key(self, known):
        """The key of the wake word model for this config. When it is not `known` (a new threshold, or a new verifier
        file at the same path), the listening beam worker gets the config too: a change of the file alone does not pass
        through `_escuta_config`."""
        key = palavra_modelo.chave(self.cfg)
        ov = self.ouvinte  # read once: the loop thread can set it to None
        if key != known and ov is not None:
            ov.atualizar_cfg(self.cfg)  # never blocks; the same key twice rebuilds nothing
        return key

    def _emitir_avisos(self, eventos):
        for ev in eventos:
            if self.cfg.get("comodo"):  # o aviso leva o cômodo só quando o programa já o conhece
                ev = dict(ev, device=self.cfg["comodo"])
            self.emissor.emitir("aviso", ev)

    def _escuta_tique(self):
        """A cada tique (0,2 s): config, aprendizado diário e roteamento. A saúde do worker é vista a cada 1 s."""
        if self.feixe is None:
            return
        mono, agora = time.monotonic(), time.time()
        if not self._escuta_on():
            if self.ouvinte is not None or self._roteado is not None:
                self._escuta_desligar()
            return
        if mono - self._ultimo_aprender >= 86400:  # sem amostra nova há um dia (poda a janela), e na 1ª vez ligada
            self._escuta_aprender(agora, mono)
        ov = self.ouvinte
        if ov is not None and mono - self._escuta_saude_em >= 1.0:
            self._escuta_saude_em = mono
            vivo = ov.vivo() and self._ouvinte_erro is None
            # com a conversa aberta (ou logo depois dela) a taxa do USB não vale: o worker nem recebe quadros
            em_conversa = self._conversa_escuta
            em_graca = mono - self._parada_em < TAXA_GRACA_S
            aquecendo = not ov.pronto()  # I4: o worker ainda carrega o modelo: taxa e fila não valem
            taxa = None if (em_conversa or em_graca or aquecendo) else self.taxa_captura.atual()
            # a fila também não vale logo depois: fechar a conversa reinicia o modelo do worker e a represa
            atraso = 0.0 if (em_conversa or em_graca or aquecendo) else ov.atraso_s()
            if not vivo:
                self.ouvinte, self._ouvinte_erro = None, None
                if ov.vivo():  # erro com o processo ainda de pé: sai numa thread (o parar espera até 2 s)
                    threading.Thread(target=ov.parar, daemon=True).start()
                else:
                    ov.parar()  # já morreu: sai na hora
            self._emitir_avisos(self.feixe.saude(taxa, atraso, vivo, agora))
        self._escuta_avaliar(agora)

    def _escuta_avaliar(self, agora):
        """Decide se o feixe está ligado agora, sobe o worker se precisar e aplica o roteamento ocioso."""
        ligado = self.feixe.quer_ligado(agora)
        for record in self.feixe.drain_journal():  # pauses and returns: journal only
            print(json.dumps(record), flush=True)
        if ligado and self.ouvinte is None:  # o worker nasce aqui, e de novo depois de uma guarda
            self.ouvinte = ouvinte_mod.Ouvinte(self.cfg, self.cfg.get("listen_gain_db", 11.0))
            self._ouvinte_erro = None
        alvo = self.feixe.theta_deg if (ligado and self.maestro.estado == "parada") else None
        self._rotear_escuta(alvo)

    def _escuta_desligar(self):
        """Chave desligada: para o worker e volta ao roteamento de fábrica."""
        ov, self.ouvinte, self._ouvinte_erro = self.ouvinte, None, None
        if ov is not None:
            threading.Thread(target=ov.parar, daemon=True).start()
        self._rotear_escuta(None)

    def _rotear_escuta(self, alvo):
        """Roteamento do canal 0: `alvo` em graus (feixe de escuta) ou None (fábrica). Uma trava de feixe da conversa
        manda: nada é escrito enquanto ela está travada (ao soltar, o `parada` roteia de novo)."""
        if self.xvf is None:
            return
        if self.doa_trava is not None and self.doa_trava.travado:
            self._roteado = None  # a trava escreveu os registradores: o próximo ocioso reaplica o feixe de escuta
            return
        agora = time.monotonic()
        if alvo == self._roteado and (self._roteio_ok or agora < self._roteio_retry_em):
            return
        ok = xvf_link.rotear_ocioso(self.xvf, alvo)
        if not ok and self._roteio_ok:  # uma linha por falha (não a cada retentativa)
            print(json.dumps({"listen_routing": "falhou", "theta_deg": alvo}), flush=True)
        self._roteado, self._roteio_ok = alvo, bool(ok)
        if ok and self.doa_trava is not None:  # o ocioso escreveu os registradores da soltura
            self.doa_trava.soltura_pendente = False
        if not ok:
            self._roteio_retry_em = agora + 10.0

    def _escuta_erro(self, erros):
        """Um erro do worker vira uma linha (uma vez por evento) e conta como worker morto no próximo tique."""
        for msg in erros:
            if self._ouvinte_erro is None:
                self._ouvinte_erro = msg
                print(json.dumps({"listen_worker_erro": msg}), flush=True)

    def _escuta_pronta(self) -> bool:
        """Só entram quadros no worker com o feixe ligado, o roteamento dele aplicado e sem o aprendizado da TV no
        canal 0 (I5: o TV aprende com os feixes apontados para ela)."""
        return (self.feixe.ligado and self._roteado is not None and self._roteio_ok
                and not (self.doa_regra is not None and self.doa_regra.ocupada))

    def _escuta_ao_conectar(self, arg):
        """Conversa aberta: o feixe de escuta sai do ar. Se a trava de feixe da conversa não está nos registradores, o
        roteamento volta ao de fábrica. A palavra que abriu leva o id da ativação e o histórico do disparo."""
        pend, self._ativacao_pendente = self._ativacao_pendente, None
        self._historico_pendente = None  # toda conversa zera o histórico pendente (só a palavra o recarrega)
        if self.feixe is None:
            return arg
        self.feixe.conversa(True)
        self._conversa_escuta = True
        self._rotear_escuta(None)
        if pend is None or arg is None or not arg.get("wake_word"):
            return arg
        if pend.get("activation_id"):
            arg = dict(arg, activation_id=pend["activation_id"])
        self._historico_pendente = pend
        return arg

    def _escuta_depois_do_evento(self):
        """Fim da conversa (maestro de volta à parada): o feixe volta ao ar e o worker recomeça limpo."""
        if not self._conversa_escuta or self.maestro.estado != "parada":
            return
        self._conversa_escuta = False
        self._parada_em = time.monotonic()
        self._historico_pendente, self._ativacao_pendente = None, None  # o que sobrou da conversa não vale a seguinte
        self.feixe.conversa(False)
        if self.ouvinte is not None:
            self.ouvinte.reiniciar()
        self._escuta_avaliar(time.time())

    def _commit_historico(self):
        """Primeiro início de fala da conversa: grava o disparo no histórico (uma vez, só se houver direção livre)."""
        pend, self._historico_pendente = self._historico_pendente, None
        if pend is not None:
            self._registrar_historico_escuta(pend)

    def _commit_historico_sem_turnos_pi(self):
        """Modo antigo (sem turnos da Pi nem sussurro): ninguém manda `speech_started` ao bot, então o primeiro início de
        fala da conversa aberta grava a direção aqui. A fala dela (ou o recado com o microfone fechado) não conta."""
        m = self.maestro
        if m.pi_turns or m.whisper or m.som_herdado or self._word_turn:  # esses modos gravam em outro ponto
            return
        if (m.estado in ESTADOS_DE_CONVERSA and m._alguem_falando and not m._ela_falando and not m._recado
                and not m._mic_fechado):
            self._commit_historico()

    def _registrar_historico_escuta(self, pend):
        if pend.get("free_deg") is None:
            return
        try:
            escuta.registrar(escuta.ARQUIVO, pend["free_deg"], pend["beam"], time.time())
        except OSError as e:
            print(json.dumps({"listen_history_erro": str(e)}), flush=True)
            return
        if self._escuta_on():  # 06/12: o sensor e o feixe seguem a amostra na hora, não só no cálculo diário
            self._escuta_aprender(time.time(), time.monotonic())

    def _direcao_livre_graus(self, agora):
        if self.doa_livre is None:
            return None
        r = self.doa_livre.decidir(agora)
        return None if r is None else round(math.degrees(r) % 360, 1)

    def _campos_feixe(self, palavra, limiar, act=None):
        """Campos do registro de uma palavra quando há fusão (None sem ela). Mesma regra para toda palavra."""
        fus = self._fusao_ativa()
        if fus is None:
            return None
        agora = time.monotonic()
        picos = fus.picos(agora)
        campos = {"beam": fus.feixe_do_disparo(palavra, limiar) if self._escuta_real() else "auto",
                  "peak_auto": _arred(picos["auto"].get(palavra)),
                  "peak_listen": _arred(picos["listen"].get(palavra)),
                  "free_deg": self._direcao_livre_graus(agora if self._captured_at is None else self._captured_at),
                  "theta_l_deg": None if self.feixe.theta_deg is None else round(self.feixe.theta_deg, 1),
                  "gain_db": self.cfg.get("listen_gain_db")}
        if act is not None:
            campos["activation_id"] = act
        return campos

    def _limiar_da_palavra(self, palavra, principal):
        """Limiar de uma palavra: o da principal, ou o da extra com esse nome."""
        if palavra is None:
            return principal
        return next((e["limiar"] for e in self.cfg.get("palavras_extras", []) if e.get("nome") == palavra), principal)

    def _beam_do_disparo(self, fus, palavra, limiar):
        return "auto" if (fus is None or not self._escuta_real()) else fus.feixe_do_disparo(palavra, limiar)

    def _escuta_real(self) -> bool:
        """O feixe de escuta está de fato ligado: fusão ativa, feixe ligado e um worker vivo (rótulo e clipe só então)."""
        return (self._fusao_ativa() is not None and self.feixe.ligado and self.ouvinte is not None
                and self.ouvinte.vivo())

    def _nova_ativacao(self):
        return secrets.token_hex(6) if self._fusao_ativa() is not None else None

    def _clipe(self, nome, beam, quadros=None):
        """(gravando, outro) de um clipe. `beam` "listen" pede o canal 0 para o clipe e o contexto. Com a fusão, o outro
        canal do mesmo disparo vai junto para outro_feixe/ (gravado pela mesma rotina). Sem a fusão: `outro` é None."""
        listen = self._escuta_real() and beam == "listen"
        canal, ctx = (self.recentes0, self.contexto0) if listen else (self.recentes, self.contexto)
        antes = (list(canal)[-PEDACOS_JANELA_PALAVRA:] if quadros is None
                 else trecho_do_episodio(ctx, quadros))
        gravando = (antes, [], nome, listen)
        if not self._escuta_real():  # sem o feixe de escuta de fato ligado: o clipe é só do automático
            return gravando, None
        outro_canal = self.recentes if listen else self.recentes0
        outro = (list(outro_canal)[-PEDACOS_JANELA_PALAVRA:], [],
                 os.path.join(os.path.dirname(nome), "outro_feixe", os.path.basename(nome)), not listen)
        return gravando, outro

    def _com_escuta(self, pub):
        if self._escuta_on():  # só com o feixe de escuta ligado na config (o MK1 não muda)
            pub["listen_direction"] = {
                "deg": self.feixe.theta_deg,
                "samples": (self._direcao_escuta or {}).get("samples"),
                "by_beam": (self._direcao_escuta or {}).get("by_beam"),
                "second_cluster_deg": (self._direcao_escuta or {}).get("second_cluster_deg"),
                "on": self.feixe.ligado,
                "off_reason": self.feixe.motivo_desligado,
            }
        return pub

    def _resumo_tique(self, mono):
        """Tarefa 13: a cada tique, o tempo com o feixe de escuta de fato ligado; a cada segundo, uma amostra; na
        virada da hora, o resumo da hora que passou. Só no XVF3800 (o MK1 não tem feixe de escuta)."""
        if self.feixe is None:
            return
        dt = 0.0 if self._tique_mono is None else min(mono - self._tique_mono, 1.0)
        self._tique_mono = mono
        if self._escuta_real():
            self.resumo.ligado(dt)
        if mono - self._amostra_em >= 1.0:
            self._amostra_em = mono
            ov = self.ouvinte
            em_conversa = self._conversa_escuta
            em_graca = mono - self._parada_em < TAXA_GRACA_S
            taxa = None if (em_conversa or em_graca) else self.taxa_captura.atual()
            if ov is None:
                self.resumo.amostra(taxa, 0.0, None, None)
            else:
                self.resumo.amostra(taxa, 0.0 if em_conversa else ov.atraso_s(), ov.cpu_pct(), ov.rss_mb())
        self._checar_hora(time.localtime())

    def _checar_hora(self, agora_local):
        """Na virada da hora, fecha o resumo da hora que passou e o imprime (o vcgencmd roda numa thread própria)."""
        chave = (agora_local.tm_year, agora_local.tm_yday, agora_local.tm_hour)
        if self._hora_chave is None:  # primeira leitura: a hora em curso não tem o que resumir
            self._hora_chave = chave
            return
        if chave == self._hora_chave:
            return
        self._hora_chave = chave
        snap = self.resumo.fechar(None)
        threading.Thread(target=self._imprimir_resumo_hora, args=(snap,), daemon=True, name="resumo-hora").start()

    def _registrar_notas(self, fus, pred):
        """Tarefa 13 (rev. 1): nota crua de cada feixe por palavra, em todo quadro. Sem a fusão do quadro (`fus` None),
        só o automático, que é o `pred` do quadro. Com ela, o automático vem cru de `fus.ultimo()` (a nota fundida
        esconderia o pico do feixe perdedor, e o ganho do feixe de escuta sai dos picos crus) e o do feixe de escuta
        entra só enquanto ele está de fato ligado."""
        if fus is None:
            for w, s in pred.items():
                self.resumo.nota("auto", w, s)
            return
        real = self._escuta_real()
        for w, (auto, escuta) in fus.ultimo().items():
            self.resumo.nota("auto", w, auto)
            if real and escuta is not None:
                self.resumo.nota("listen", w, escuta)

    def _imprimir_resumo_hora(self, snap):
        snap["listen_hour"]["throttled"] = resumo_hora.ler_throttled()
        print(json.dumps(snap), flush=True)

    def _calibracao_quadro(self, pcm):
        """Chamado pelo laço de captura a cada quadro do canal 0 (sem I/O): ao chegar a 60 s, a escrita vai à thread."""
        cal = self._calibracao
        if cal is None:
            return
        cal.append(pcm)
        if len(cal) >= CALIBRACAO_QUADROS:
            self._calibracao = None
            threading.Thread(target=self._gravar_calibracao, args=(cal,), daemon=True, name="calibracao").start()

    def _gravar_calibracao(self, quadros):
        """WAV 16 kHz mono int16 do canal 0, depois o evento `calibracao` para o agente."""
        try:
            os.makedirs(os.path.dirname(CALIBRACAO), exist_ok=True)
            tmp = CALIBRACAO + ".tmp"
            with wave.open(tmp, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(b"".join(quadros))
            os.replace(tmp, CALIBRACAO)
        except OSError as e:
            print(json.dumps({"calibracao_erro": str(e)}), flush=True)
            return
        evento = {"arquivo": CALIBRACAO, "segundos": CALIBRACAO_SEGUNDOS}
        if self.cfg.get("comodo"):  # a VM nomeia o cômodo nos avisos da calibração; sem cômodo, ela usa o id
            evento["device"] = self.cfg["comodo"]
        self.emissor.emitir("calibracao", evento)

    def tique(self):
        self._limiar_diario_tique(time.monotonic())  # passo da manhã do limiar da palavra (thread própria)
        self._escuta_tique()  # Tarefa 12: saúde do worker, aprendizado diário, roteamento ocioso
        self._resumo_tique(time.monotonic())  # Tarefa 13: amostra por segundo, tempo ligado e virada da hora
        if self.doa_trava is not None and self.doa_trava.travado:  # 17/11: teto de 90 s da trava de feixe
            travado = self.doa_trava.travado
            self.doa_trava.tique()
            if travado and not self.doa_trava.travado:  # 26/12: o teto de 90 s também mexe nos feixes
                self.canal.beams_moved(time.monotonic())
            if not self.doa_trava.travado:
                self.anel.fixar_direcao(None)
        if not self._claim_pendente:  # no máximo 0,3 s: o tique não abre a fila de entregas por cima do aviso
            self.evento("tique")
        agora = time.monotonic()
        if self._rede_checada is None or agora - self._rede_checada >= 5:  # spec 2026-11-08: estado do netwatch, a cada 5 s
            self._rede_checada = agora
            # spec 2026-11-21: vermelho depois de 2 min sem rede, qualquer que seja a falha (não só a cadeia esgotada)
            v = net_recovery.read_net_down(time.time())
            if v != self.maestro.rede_esgotada:
                self.evento("rede_esgotada", v)
                print(json.dumps({"net_down": v}), flush=True)
        self._tique_cadastro()
        fr = self.contagem.tique(time.monotonic())
        if fr is not None:
            self.anel.countdown(fr)
            if fr <= 0:
                self._fim_contagem()
        for t in self.timers.vencidos(time.time()):
            self.evento("timer_venceu", t)
            self.emissor.emitir("timer", {"id": t.get("id"), "nome": t.get("nome"), "duracao_s": t.get("duracao_s")})
        self.volume.tique(time.monotonic())

    def duck_tique(self, agora=None):
        """Roda numa thread própria a cada 50 ms (não no tique de 0,2 s, para abaixar em < 300 ms, e para o
        amixer nunca travar o laço asyncio)."""
        agora = time.monotonic() if agora is None else agora
        self.ducker.update(should_duck(self.maestro.estado, self.alto.ultimo_envio, agora,
                                       quiet_wait=self.maestro.quiet_wait(agora)), agora)

    def encerrar(self):
        """Saída limpa (SIGTERM, parada normal, thread que morreu): a música volta a 100% antes de sair. Nunca levanta."""
        try:
            self.ducker.shutdown()
        except Exception as e:  # a saída nunca espera por isto
            print(json.dumps({"music_restore_error": f"{type(e).__name__}: {e}"}), flush=True)

    def duck_laco(self):
        while True:
            try:
                self.duck_tique()
            except Exception as e:
                print(json.dumps({"music_duck_error": f"{type(e).__name__}: {e}"}), flush=True)
            time.sleep(0.05)

    def _turnos_antes(self, df, prob_fala, com_musica):
        """Capture thread, once per frame before the speech detector (spec 2026-12-14). With the turn protocol offered
        the detector holds the pause up to the Pi's absolute limit (2.0 s) from the start (the server's answer may take
        a moment) and proposes the end once the server accepted; a decision for the open turn ends the detector's
        speech here, before this frame is fed. -> (protocol mode, a decision ended the turn)."""
        modo = self.proto.modo(time.monotonic())
        df.para_apos = PROTO_PARA_APOS if modo != "off" else para_apos_de(self.cfg)
        if modo == "ativo" and self.proto.em_carencia():  # owner, 15/12: up to 3 s for the request after the word
            df.para_apos = PARA_APOS_CARENCIA
        df.proposta_apos, df.proposta_cada = (PROPOSTA_APOS if modo == "ativo" else None), PROPOSTA_CADA
        decidiu = False
        if self.proto.oferecida:  # also after the wait for the server: its answer can still come, and asks what was said
            self.proto.quadro(time.monotonic(), prob_fala >= df.limiar, *self._sala_agora(com_musica))
            if modo == "ativo" and self.proto.aplicar_decisao(df.falando):
                self._pausa_fim = df.silencio_s  # 22/12: o silêncio que encerrou a fala, lido antes do reset
                df.encerrar()
                decidiu = self.proto.fonte_aplicada or True  # the server's `source`, for the maestro's event
        return modo, decidiu

    def _turnos_depois(self, df, fala, decidiu):
        """Capture thread, right after the detector: proposals and resumptions go to the loop (the maestro does not need
        them). -> (event for the maestro, event for the local bookkeeping: a decision counts as a stop for the turn log,
        the two-beam summary and the speech peak)."""
        if fala == "fala_pausa":
            self.loop.call_soon_threadsafe(self._proposta, df.silencio_s)
            fala = None
        # the protocol holds the detector's stop to 2.0 s: tell the maestro about the pause that would have ended it
        if df.falando and df.silencio_s >= round(para_apos_de(self.cfg) * df.QUADRO_S, 2):
            self.loop.call_soon_threadsafe(self.evento, "fala_pausa")
        if df.retomou:
            self.loop.call_soon_threadsafe(self._retomada)
        return fala, fala or ("fala_parou" if decidiu else None)

    def _postar_fala(self, df, fala, modo, decidiu=False):
        """Capture thread, last of the frame (the two-beam summary the loop reads is ready by now): the detector's event
        reaches the maestro, and a decision becomes `fim_decidido`: the maestro closes the turn as for `fala_parou`,
        but the program, not a message, tells the bot. The Pi's absolute fallback (2.0 s of silence, no decision) is
        told apart from a ceiling cut."""
        if decidiu:
            self.loop.call_soon_threadsafe(self.evento, "fim_decidido", decidiu if isinstance(decidiu, str) else None)
        if fala == "fala_parou":  # 22/12: a pausa que a encerrou, antes do evento (corte pelo teto não tem)
            self._pausa_fim = 0.0 if df.parou_por_teto else df.para_apos * df.QUADRO_S
        if fala:
            fallback = modo == "ativo" and fala == "fala_parou" and not df.parou_por_teto
            self.loop.call_soon_threadsafe(self.evento, fala, "fallback" if fallback else None)

    def _proposta(self, silencio_s):
        """Capture thread -> loop: the detector saw `silencio_s` of quiet in the open turn (spec 2026-12-14, Part 1)."""
        dados = self.proto.proposta(time.monotonic(), silencio_s)
        if dados is not None and self.conexao:
            self.conexao.enviar_mensagem("end_candidate", dados)

    def _candidato_forcado(self):
        """The green button while the caller talks (loop thread): an `end_candidate` with `forced: true` at the current
        pause. The silence the detector saw is not at hand here, and the server ends at once without reading it."""
        dados = self.proto.proposta(time.monotonic(), 0.0, forced=True)
        if dados is None or not self.conexao:
            print(json.dumps({"botao_verde": "sem_turno_aberto"}), flush=True)  # nothing to end at the server: no dead air
            return
        self.conexao.enviar_mensagem("end_candidate", dados)

    def _retomada(self):
        """Capture thread -> loop: speech again after a proposal, in the same turn."""
        dados = self.proto.retomada()
        if dados is not None and self.conexao:
            self.conexao.enviar_mensagem("speech_resumed", dados)

    def _sala_agora(self, musica):
        """What the room report samples each frame: the noise floor, the loudest beam outside the caller's (two-beam
        energies only; None without the read) and whether music is playing (Jabra poll only: see the protocol doc)."""
        fora = None
        energias, t = self.energia.ultimas()
        if energias is not None and t is not None and time.monotonic() - t <= 1.0:
            pico = max(energias[1], energias[2])
            fora = 10 * math.log10(pico) if pico > 0 else None
        return self.room_floor.floor_dbfs(), fora, bool(musica)

    def _de_fora(self, nome, valor):
        if nome == "comando":  # spec 2026-10-12 §4: não passa pelo maestro
            self.comando(valor)
            return
        if nome == "turn_decision":  # spec 2026-12-14: quem encerra o turno é a thread de captura (antes do próximo quadro)
            self.proto.decisao(valor["turn_id"], valor.get("source"))
            return
        if nome == "turn_protocol":  # o servidor aceitou: a partir daqui há propostas e decisões
            if not self.proto.aceitar():
                return
        if nome == "nao_perturbe":  # pedido por voz: grava na config (sobrevive a reinício, D11)
            self.cfg = cfgmod.validar_mudancas(self.cfg, {"nao_perturbe": bool(valor)})
            cfgmod.gravar(CFG, self.cfg)
            self.emissor.emitir("config", {"mudancas": {"nao_perturbe": bool(valor)}, "origem": "voz"})
        self.evento(nome, valor)

    def ao_mudar_config(self, novo, origem="porta"):
        mudancas = {k: v for k, v in novo.items() if k != "senha_porta_local" and self.cfg.get(k) != v}
        mudou_np = bool(novo.get("nao_perturbe")) != self.maestro.nao_perturbe
        mudou_volume = novo.get("volume_pct") is not None and novo.get("volume_pct") != self.volume.normal
        mudou_mudo = bool(novo.get("mudo")) != bool(self.cfg.get("mudo"))
        gate_antes = self.cfg.get("voice_gate", True) is not False
        self.cfg = novo
        gate_agora = novo.get("voice_gate", True) is not False
        if gate_agora != gate_antes:  # Tarefa 13: troca do portão de voz, qualquer origem
            self.emissor.emitir("aviso", {"aviso": "voice_gate_switched", "on": gate_agora, "origin": origem})
        if self.feixe is not None:  # Tarefa 12: listen_beam vale na hora; palavra nova vai ao worker
            self._escuta_config(novo, mudancas)
        if any(k in mudancas for k in cfgmod.CHAVES_DOIS_FEIXES):
            print(json.dumps({"two_beam_config": cfgmod.resumo_dois_feixes(novo, self.placa)}), flush=True)
        if mudou_mudo:
            self._aplicar_mudo()
        if self.xvf is not None and "xvf_sys_delay" in mudancas:  # 17/11: atraso calibrado pelo HA vale na hora
            self.xvf.write("AUDIO_MGR_SYS_DELAY", [int(novo["xvf_sys_delay"])])
        self.emissor.url = novo.get("agente_url")
        if mudancas:  # PUT /config pela porta local
            self.emissor.emitir("config", {"mudancas": mudancas, "origem": "porta"})
        self.maestro.a = self._ajustes()
        self.volume.alertas_numero = novo["volume_alertas"]
        self.ducker.duck_percent, self.ducker.restore_s = novo["music_duck_percent"], novo["music_restore_s"]
        if mudou_volume:  # PUT /config (futura integração no HA)
            self.volume.definir(novo["volume_pct"], time.monotonic())  # arraste no MA: grava quando parar
        if mudou_np:  # PUT /config pela porta local
            self.evento("nao_perturbe", bool(novo.get("nao_perturbe")))

    def _mudo_visivel(self) -> bool:
        """O indicador de mudo do anel (v0.3.7) segue só o mudo por software (config). O do botão é do próprio Jabra
        (vermelho dele, escritas retidas pelo anel); e os zeros que o próprio bit causa na captura não podem prendê-lo.
        No XVF3800 (17/11) o botão não tem luz própria: o mudo do botão (zeros exatos na captura) também acende o anel."""
        return bool(self.cfg.get("mudo")) or (self.placa == "xvf3800" and self.maestro.mudo is True)

    def _atualizar_retencao(self):
        """Jabra muted by its own button (or mute still unknown): any light report without the mute bit unmutes it, so
        the ring holds every write. With the software mute the reports carry the bit; the XVF3800 ring is never held."""
        self.anel.set_held(self.placa != "xvf3800" and self.maestro.mudo is not False and not self.maestro.mudo_software)

    def arranque_do_anel(self):
        """Arranque: o mudo gravado entra no anel ANTES da primeira luz (16/11: o não perturbe apagava o vermelho).
        A retenção vem antes dessa luz: o mudo ainda é desconhecido e o botão do Jabra pode estar mudo. O primeiro
        veredito da captura (`DetectorMudo(desconhecido=True)`) a solta, se o microfone estiver aberto."""
        self.maestro.mudo_software = bool(self.cfg.get("mudo"))
        self.anel.set_muted(self._mudo_visivel())
        self._atualizar_retencao()
        self.anel.show("off")
        self._aplicar_mudo(inicial=True)  # restaura o último mudo gravado; sem mudo, não força a captura

    def _aplicar_mudo(self, inicial=False):
        """Mudo por software (spec 2026-10-29): falha do amixer nunca derruba o programa.

        `inicial` (arranque): restaura o ÚLTIMO estado gravado (`mudo` na config persistida); com mudo
        desligado não escreve nada, deixando a captura do aparelho como está (comportamento de antes)."""
        self.maestro.mudo_software = bool(self.cfg.get("mudo"))
        self.anel.set_muted(self._mudo_visivel())
        self._atualizar_retencao()  # after set_muted: releasing first would write a report without the new mute bit
        if inicial and not self.cfg.get("mudo"):
            return
        try:
            if not self.controle_mudo.aplicar(bool(self.cfg.get("mudo"))):
                print(json.dumps({"mudo_erro": "amixer"}), flush=True)
        except Exception as e:
            print(json.dumps({"mudo_erro": type(e).__name__}), flush=True)

    def _nome_gravacao(self, prefixo=""):
        return f"/home/jose/gravacoes/ativacoes/{prefixo}{datetime.datetime.now():%Y%m%d_%H%M%S}.wav"

    def _gravar_ativacao(self, antes, depois, nome):
        os.makedirs(os.path.dirname(nome), exist_ok=True)
        with wave.open(nome, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes(b"".join(antes + depois))
        print(json.dumps({"ativacao_gravada": nome}), flush=True)

    def _contexto_da_ativacao(self, nome, listen=False):
        """Context of an activation of ANY word: the buffered ~30 s, written now by its own thread (same rule for every
        word, uncapped). `listen`: o contexto do canal 0 (Tarefa 12). Returns the started thread (tests join it)."""
        ctx = ctxmod.nome_contexto(nome)
        t = threading.Thread(target=self._gravar_ativacao,
                             args=(list(self.contexto0 if listen else self.contexto), [], ctx), daemon=True)
        t.start()
        return t

    def _gravar_com_contexto(self, antes, depois, nome, quadros_contexto):
        """O clipe e, junto, o áudio de contexto (~30 s) de todo clipe, ativado ou rejeitado (contexto.py: com teto e
        sem "quase"). Ficam sob a mesma chave `gravar_ativacoes` (só chega aqui com ela ligada). Falha no contexto nunca
        derruba o clipe."""
        self._gravar_ativacao(antes, depois, nome)
        ctx = ctxmod.nome_contexto(nome)
        try:
            if not ctxmod.pode_gravar(nome):
                return
        except Exception as e:  # nothing was written: never touch an existing file
            print(json.dumps({"contexto_erro": type(e).__name__}), flush=True)
            return
        try:
            self._gravar_ativacao(quadros_contexto, [], ctx)
        except Exception as e:
            print(json.dumps({"contexto_erro": type(e).__name__}), flush=True)
            try:  # a half-written file would later look like a ready context
                os.remove(ctx)
            except OSError:
                pass

    # ---- threads de hardware
    def captura(self):
        # 18/11 (dono, opção b): no XVF lê os dois canais; a conversa vai pelo canal 0 (`cap.conversa`)
        dupla = self.placa == "xvf3800" and self.cfg.get("xvf_conversa_canal0", True) is not False
        cap = CapturaDupla() if dupla else Captura()
        print(json.dumps({"captura": "xvf canal 1 + conversa no canal 0" if dupla else "um canal"}), flush=True)
        aviso = lambda t: print(t, flush=True)
        print(json.dumps({"oww_patch": oww_patch.aplicar(avisar=aviso)}), flush=True)  # 01/12: antes do primeiro Model
        chave_modelo = palavra_modelo.chave(self.cfg)
        palavra, com_verificador = palavra_modelo.criar(Model, self.cfg, aviso)
        self._modelo_palavra, dets_extras = palavra, self._detectores_extras(palavra)
        espiao, ep_verif = palavra_modelo.espiar(palavra), EpisodioVerificador()  # 20/10: "Friday" barrado
        rej_f, rej_extras = RejeicaoEpisodio(), {n: RejeicaoEpisodio() for n in dets_extras}  # spec 2026-11-03
        print(json.dumps({"detector_palavra": "com verificador" if com_verificador else "sem verificador",
                          "registra_barradas": espiao is not None,
                          "palavras": sorted(palavra_modelo.carregadas(palavra))}), flush=True)
        vad = VAD()
        # 08/12: hears the amplified audio, for the end of speech only (_end_speech_prob). 14/12: Silero 6.2 when its
        # model file loads (end_vad.py), today's second VAD otherwise (one log line says which)
        vad_end = end_vad.create(VAD, lambda m: print(json.dumps(m), flush=True))
        if getattr(vad_end, "drives_turns", False):  # the filter serves Silero only
            self.speech_front.use(speech_front.create_suppressor(lambda m: print(json.dumps(m), flush=True)))
        turn_start = None  # frame number where the current stretch of speech began, for the `turn_s` line
        dp = DetectorPalavra(self.cfg["limiar_palavra"], self.cfg["limiar_voz_palavra"],
                             limiar_sussurro=self.cfg.get("whisper_min_ratio_db"))
        df, dm = DetectorFala(), DetectorMudo(desconhecido=True)
        reg = registro_palavra.Registro()
        pico, reg_falas = PicoDaFala(), registro_palavra.Registro(registro_palavra.ARQUIVO_FALAS)  # 20/10
        pulou, gravando, vozes, pont_ant = False, None, collections.deque(maxlen=self.cfg.get("janela_voz_palavra", 6)), 0.0
        gravando_outro = None  # Tarefa 12: o outro canal do mesmo disparo (outro_feixe/), junto de `gravando`
        seq_q = 0  # Tarefa 12: número do quadro que vai ao worker do feixe de escuta (a resposta volta com ele)
        razao_ep, piso_ep, calculou = None, 0.0, False  # spec 2026-10-20 D3: a razão sai uma vez por episódio
        desvio, com_musica = music_wake.VerifierBypass(), False  # 27/11: palavra tolerante à música

        def _linha(*a, act=None, **k):  # 27/11: toda decisão tomada no modo música leva a marca (medir os falsos depois)
            # Tarefa 12: campos do feixe de escuta (beam, picos, direção livre; activation_id só se `act`)
            palavra_l = k.get("palavra") or "friday"
            campos = self._campos_feixe(palavra_l, self._limiar_da_palavra(k.get("palavra"), dp.limiar), act)
            if self.feixe is not None and a and a[0] in ("ativou", "sussurro", "sombra", "quase"):  # Tarefa 13
                (self.resumo.quase if a[0] == "quase" else self.resumo.disparo)(campos["beam"] if campos else "auto",
                                                                              palavra_l)
            floor = self.room_floor.floor_dbfs()  # 08/12: why a wake was or was not taken as a whisper
            if floor is not None:
                campos = dict(campos or {}, floor_dbfs=round(floor, 1))
            return registro_palavra.linha(*a, music_relaxed=com_musica, extra=campos, **k)

        def _payload(*a, **k):
            return payload_ativacao(*a, music_relaxed=com_musica, **k)
        primeira = True
        def ler():  # 01/12: roda na thread do leitor (leitor_fila), nunca espera a inferência
            nonlocal cap, primeira
            try:
                pcm = cap.ler()  # EOFError → sai do processo → systemd religa
            except EOFError:
                if not (primeira and isinstance(cap, CapturaDupla)):
                    raise
                # 18/11: a leitura dupla nem começou (PCM xvf_dois ausente ou quebrado): volta ao canal único em vez
                # de reiniciar em laço
                print(json.dumps({"captura": "xvf_dois falhou; um canal"}), flush=True)
                cap.fechar()
                cap = Captura()
                pcm = cap.ler()
            primeira = False
            # 01/12: o canal 0 deste quadro (XVF) viaja com o pcm pela fila; Captura de canal único não o tem (None)
            return pcm, (getattr(cap, "conversa", None), time.monotonic())  # 08/12: capture time, for lag_ms

        def ao_ler(pcm):  # 01/12: taxa e ambiente veem todo quadro, na thread do leitor
            self.taxa_captura.alimentar(len(pcm) // 2, time.monotonic())
            try:  # 02/11: nunca derruba a escuta (disco cheio etc.): desliga a gravação e segue
                self.ambiente.alimentar(pcm, datetime.datetime.now(), self.cfg.get("gravar_ambiente_ate"),
                                        self.cfg.get("gravar_ambiente_janela"))  # 09/11: janela diária local
            except OSError as e:
                print(json.dumps({"ambiente_erro": str(e)}), flush=True)
                self.ambiente.fechar()
                self.cfg["gravar_ambiente_ate"] = self.cfg["gravar_ambiente_janela"] = None  # só na memória

        leitor = LeitorFila(ler, ao_ler, avisar=aviso)
        limita_reset = LimitaReset(5.0)  # 01/12 (review): no máximo um reset a cada 5 s (ver LimitaReset)
        leitor.iniciar()
        while True:
            pcm, conversa, descartou = leitor.get()  # EOFError da leitura sai daqui, depois da fila (systemd religa)
            conversa, self._captured_at = conversa  # the pair `ler` sent: channel 0 and the capture time
            self.descartes_captura = leitor.descartes
            seq_q += 1
            fus = self._fusao_ativa() if (dupla and conversa is not None) else None  # Tarefa 12: por quadro (a chave muda a quente)
            ov = self.ouvinte if fus is not None else None
            usa_escuta = ov is not None
            # 01/12: quadros esperando na fila são processados atrasados: o portão de eco e o microfone aberto usam o
            # momento do consumo, não o da captura. Depois de um descarte a gravação não é contígua (há um buraco).
            if descartou and limita_reset.deve_zerar(time.monotonic()):  # 01/12: quadros perdidos: o modelo não pode pegar o salto
                palavra.reset()
            x = np.frombuffer(pcm, dtype=np.int16)
            self.recentes.append(pcm)
            self._alimentar_piso(pcm)
            self.contexto.append(pcm)
            if conversa is not None and self._calibracao is not None:  # Tarefa 13: só anexa (sem I/O aqui)
                self._calibracao_quadro(conversa)
            if fus is not None:  # Tarefa 12: o canal 0 (feixe de escuta) tem os seus próprios clipes e contexto
                self.recentes0.append(conversa)
                self.contexto0.append(conversa)
            quadro = (None, False, 0.0, 0.0, False)  # inferência pulada: não entra no pico
            extras_pred = {}  # spec 2026-10-24: nota de cada palavra extra não desligada neste quadro
            # 27/11, 26/12: com música, a palavra com nota base alta dispensa o verificador e pede menos voz
            com_musica = music_wake.enabled(self.cfg, self.placa) and self.reproducao.active(
                time.monotonic(), self.cfg.get("music_hold_s", music_wake.HOLD_DEFAULT_S))
            limiar_voz_q = music_wake.voice_threshold(self.cfg, com_musica)
            dp.limiar, dp.limiar_voz = self.cfg["limiar_palavra"], limiar_voz_q
            dp.limiar_sussurro = self._whisper_threshold(self.room_floor.floor_dbfs())
            chave_nova = self._model_key(chave_modelo)
            if chave_nova != chave_modelo:  # D13: cadastro aprovado ou PUT /config
                chave_modelo = chave_nova
                palavra, com_verificador = palavra_modelo.criar(Model, self.cfg, aviso)
                self._modelo_palavra, dets_extras = palavra, self._detectores_extras(palavra)
                espiao, ep_verif = palavra_modelo.espiar(palavra), EpisodioVerificador()
                rej_f, rej_extras = RejeicaoEpisodio(), {n: RejeicaoEpisodio() for n in dets_extras}
                desvio.forget()  # modelo novo: os verificadores dele entram de lado no próximo quadro com música
                print(json.dumps({"detector_palavra": "com verificador" if com_verificador else "sem verificador",
                                  "palavras": sorted(palavra_modelo.carregadas(palavra))}), flush=True)
            cad = self._cad
            if cad:  # §4.4: a gravação da aprendizagem recebe o mesmo áudio da captura
                cad["gravador"].alimentar(pcm)
            voz = float(vad.predict(x, frame_size=640))
            if vozes.maxlen != self.cfg.get("janela_voz_palavra", 6):  # 03/11: muda a quente pela porta
                vozes = collections.deque(vozes, maxlen=self.cfg.get("janela_voz_palavra", 6))
            vozes.append(voz)
            mudo = dm.alimentar(pcm)
            if mudo is not None:
                self.loop.call_soon_threadsafe(self.evento, "mudo", mudo)
            if gravando is not None:
                gravando[1].append(pcm)
                if len(gravando[1]) >= 19:  # ~1,5 s depois da detecção
                    threading.Thread(target=self._gravar_com_contexto,
                                     args=(gravando[0], gravando[1], gravando[2],
                                           list(self.contexto0 if gravando[3] else self.contexto)), daemon=True).start()
                    gravando = None
            if gravando_outro is not None:  # Tarefa 12: o outro canal do mesmo disparo, sem contexto
                if conversa is None and gravando_outro[3]:  # sem canal 0 (fallback): esse clipe não sai
                    gravando_outro = None
                else:
                    gravando_outro[1].append(conversa if gravando_outro[3] else pcm)
                    if len(gravando_outro[1]) >= 19:
                        threading.Thread(target=self._gravar_ativacao,
                                         args=(gravando_outro[0], gravando_outro[1], gravando_outro[2]), daemon=True).start()
                        gravando_outro = None
            if usa_escuta:  # Tarefa 12: nunca espera o worker: envio sem bloqueio, recolhe o que já voltou
                if self._escuta_pronta():
                    ov.enviar(seq_q, conversa)
                fus.ouvir(ov.resultados())
                self._escuta_erro(fus.drenar_erros())
            # 06/10: com o microfone aberto a palavra é ignorada; pular a inferência libera CPU para a voz dela
            # (a falta dela dava "underrun" e voz robótica). Ao voltar, zera o modelo para não pegar o salto.
            # Durante a aprendizagem a palavra também é ignorada.
            # While an update installs, no word is scored: nothing opens and nothing is recorded as missed or refused.
            if self.microfone_aberto or cad or self.maestro.updating_block:
                pulou = True
            else:
                if pulou:
                    palavra.reset(); pulou = False
                if desvio.set(palavra, com_musica):
                    print(json.dumps({"music_relaxed_wake": desvio.active, "voice_threshold": limiar_voz_q}),
                          flush=True)
                palavra_modelo.ajustar(palavra, self.cfg)
                pred = notas_simples(palavra.predict(x))
                certas = ()
                if desvio.active:  # 26/12: nota base alta passa sozinha; nas outras o verificador segue decidindo
                    pred, certas = desvio.judge(palavra, pred, palavra_modelo.entrada_do_verificador(self.cfg),
                                                {"friday": dp.limiar, **{e["nome"]: e["limiar"]
                                                                         for e in self.cfg.get("palavras_extras", [])}},
                                                music_wake.sure_score(self.placa))
                lider_f, lider = "auto", {}
                if usa_escuta:  # Tarefa 12: o feixe de escuta funde-se ao automático, palavra a palavra (regra única)
                    pred, voz_f, lider = fus.fundir(seq_q, pred, voz)
                    vozes[-1] = voz_f
                    lider_f = lider.get("friday", "auto")
                if self.feixe is not None:  # Tarefa 13: notas cruas de cada feixe, por palavra (mesma regra para toda palavra)
                    self._registrar_notas(fus if usa_escuta else None, pred)
                pont = float(pred["friday"])
                # com música a porta de voz mais baixa vale só para a palavra certa (sem verificador vale como sempre)
                voz_da = lambda w: limiar_voz_q if (w in certas or not desvio.active) else self.cfg["limiar_voz_palavra"]
                dp.limiar_voz = voz_da("friday")
                modo_f = self.cfg.get("modo_friday", "ativa")  # spec 2026-10-24: ativa | sombra | desligada
                ja_evento, nomes_f = False, []  # nomes_f: gravações escolhidas neste quadro (spec 2026-11-03)
                if modo_f == "desligada":
                    # a inferência segue (as extras precisam dela); a Friday não é ouvida nem registrada
                    if espiao is not None:
                        espiao.ler()
                else:
                    if pont < 0.2:
                        razao_ep, calculou = None, False
                    elif (pont >= dp.limiar and dp.armado  # 08/12: measured and logged even in a noisy room
                          and not calculou and self.cfg.get("whisper_min_ratio_db") is not None):
                        trecho = b"".join(self._janela_palavra(listen=lider_f == "listen"))  # ~2 s até a palavra; roda só aqui, uma vez por episódio
                        razao_ep, piso_ep, calculou = whisper_ratio_db(trecho), noise_floor_rms(trecho), True
                    disparou = dp.alimentar(pont, max(vozes), razao_ep)
                    consultado, nota_v = espiao.ler() if espiao is not None else (False, 0.0)
                    quadro = (pont, consultado, nota_v, max(vozes), disparou)
                    if espiao is not None:
                        b = ep_verif.alimentar(consultado, nota_v, max(vozes), disparou)
                        if b:  # 20/10: o modelo base passou de limiar_verificador e o verificador rejeitou
                            print(json.dumps({"palavra_barrada_verificador": b["nota"], "voz": b["voz"]}), flush=True)
                            nome = None
                            if self.cfg.get("gravar_ativacoes") and gravando is None:
                                nome = self._nome_gravacao("barrada_")
                                gravando, gravando_outro = self._clipe(nome, self._beam_do_disparo(fus, "friday", dp.limiar))
                            nomes_f.append(nome)
                            reg.escrever(_linha("barrada_verificador", b["nota"], b["voz"], nome))
                    acao = escolher_acao(modo_f, disparou, False)
                    if acao == "evento":
                        ja_evento = True
                        print(json.dumps({"palavra_nota": round(pont, 2), "voz": round(max(vozes), 2),
                                          "floor_dbfs": _tenth(self.room_floor.floor_dbfs())}), flush=True)
                        nome = None
                        act = self._nova_ativacao()  # Tarefa 12: id da ativação (só com o feixe de escuta)
                        if self.cfg.get("gravar_ativacoes") and gravando is None:
                            nome = self._nome_gravacao()
                            gravando, gravando_outro = self._clipe(nome, self._beam_do_disparo(fus, "friday", dp.limiar))
                            self._contexto_da_ativacao(nome, gravando[3])
                        sussurro = dp.ultimo_sussurro
                        self.piso_conversa = piso_ep
                        reg.escrever(_linha("sussurro" if sussurro else "ativou", pont, max(vozes),
                                                            nome, whisper_ratio_db=razao_ep,
                                                            act=None if sussurro else act))
                        self._ativacao_pendente = self._campos_feixe("friday", dp.limiar, None if sussurro else act)
                        nomes_f.append(nome)
                        self.emissor.emitir("ativacao", _payload(
                            "friday", pont, "conversa", modo="ativa", limiar=dp.limiar, limiar_voz=dp.limiar_voz,
                            voz=max(vozes), nota_verificador=nota_v if consultado else None,
                            limiar_verificador=palavra_modelo.entrada_do_verificador(self.cfg) if consultado else None,
                            razao_sussurro_db=razao_ep, sussurro=sussurro, gravacao=nome))
                        self.loop.call_soon_threadsafe(self.evento, "palavra", self._valor_palavra(
                            sussurro, "friday", pont, nota_v if consultado else None))
                    elif acao == "sombra":  # spec 2026-10-24: pontua e registra; sem evento, som nem luz
                        print(json.dumps({"palavra_sombra": "friday", "nota": round(pont, 2)}), flush=True)
                        nome = None
                        if self.cfg.get("gravar_ativacoes") and gravando is None:
                            nome = self._nome_gravacao("sombra_friday_")
                            gravando, gravando_outro = self._clipe(nome, self._beam_do_disparo(fus, "friday", dp.limiar))
                        act_s = self._nova_ativacao()
                        reg.escrever(_linha("sombra", pont, max(vozes), nome, palavra="friday", act=act_s))
                        campos_s = self._campos_feixe("friday", dp.limiar, act_s)
                        if campos_s is not None:  # sombra: o histórico do disparo vai na hora (sem conversa)
                            self.loop.call_soon_threadsafe(self._registrar_historico_escuta, campos_s)
                        nomes_f.append(nome)
                        self.emissor.emitir("ativacao", _payload(
                            "friday", pont, "sombra", modo="sombra", limiar=dp.limiar, limiar_voz=dp.limiar_voz,
                            voz=max(vozes), nota_verificador=nota_v if consultado else None,
                            limiar_verificador=palavra_modelo.entrada_do_verificador(self.cfg) if consultado else None,
                            razao_sussurro_db=razao_ep, sussurro=dp.ultimo_sussurro, gravacao=nome))
                    elif pont >= dp.limiar > pont_ant:  # cruzou o limiar mas sem voz humana (06/10: música da Echo)
                        print(json.dumps({"palavra_sem_voz": round(pont, 2), "voz": round(max(vozes), 2)}),
                              flush=True)
                        nome = None
                        if self.cfg.get("gravar_ativacoes") and gravando is None:
                            nome = self._nome_gravacao("sem_voz_")
                            gravando, gravando_outro = self._clipe(nome, self._beam_do_disparo(fus, "friday", dp.limiar))
                        nomes_f.append(nome)
                        reg.escrever(_linha("sem_voz", pont, max(vozes), nome,
                                                            whisper_ratio_db=razao_ep))
                    q = dp.pegar_quase()
                    if registro_palavra.quase_vale(q, dp.limiar, dp.limiar_voz):  # spec 2026-10-15 D8
                        print(json.dumps({"palavra_quase": q["nota"], "voz": q["voz"]}), flush=True)
                        nome = None
                        if self.cfg.get("gravar_ativacoes") and gravando is None:
                            nome = self._nome_gravacao("quase_")
                            gravando, gravando_outro = self._clipe(nome, self._beam_do_disparo(fus, "friday", dp.limiar))
                        nomes_f.append(nome)
                        reg.escrever(_linha("quase", q["nota"], q["voz"], nome))
                    # spec 2026-11-03: causa real da rejeição do episódio (a gravação pode ser escolhida no quadro que
                    # abre o episódio, por isso anota antes e depois de alimentar)
                    for n_ in nomes_f:
                        if n_ is not None:
                            rej_f.anotar_gravacao(n_)
                    r_ = rej_f.alimentar(pont, max(vozes), dp.limiar, dp.limiar_voz, disparou, consultado=consultado,
                                         nota_verificador=nota_v if consultado else None,
                                         sussurro=bool(dp.limiar_sussurro is not None and razao_ep is not None
                                                       and razao_ep >= dp.limiar_sussurro), razao=razao_ep)
                    for n_ in nomes_f:
                        if n_ is not None:
                            rej_f.anotar_gravacao(n_)
                    if r_ and modo_f == "ativa":
                        self.emissor.emitir("ativacao", _payload(
                            "friday", r_["nota"], "barrada", modo="ativa", limiar=dp.limiar, limiar_voz=dp.limiar_voz,
                            voz=r_["voz"], causa=r_["causa"], nota_verificador=r_["nota_verificador"],
                            limiar_verificador=palavra_modelo.entrada_do_verificador(self.cfg),
                            razao_sussurro_db=r_["razao_sussurro_db"], gravacao=r_["gravacao"]))
                # spec 2026-10-24: palavras extras (o extrator é compartilhado; cada uma tem detector e modo próprios)
                for e in self.cfg.get("palavras_extras", []):
                    det, nome_e = dets_extras.get(e["nome"]), e["nome"]
                    if det is None or e["modo"] == "desligada":
                        continue
                    nota_e = float(pred.get(nome_e, 0.0))
                    extras_pred[nome_e] = nota_e
                    det.limiar, det.limiar_voz = e["limiar"], voz_da(nome_e)
                    det.paciencia = e.get("paciencia", 1)
                    disp = det.alimentar(nota_e, max(vozes))
                    rej_e, nomes_e = rej_extras.setdefault(nome_e, RejeicaoEpisodio()), []
                    acao = escolher_acao(e["modo"], disp, ja_evento)
                    if acao == "evento":
                        ja_evento = True
                        print(json.dumps({"palavra_nota": round(nota_e, 2), "voz": round(max(vozes), 2),
                                          "palavra": nome_e, "floor_dbfs": _tenth(self.room_floor.floor_dbfs())}),
                              flush=True)
                        nome = None
                        act_e = self._nova_ativacao()  # Tarefa 12: id da ativação (só com o feixe de escuta)
                        if self.cfg.get("gravar_ativacoes") and gravando is None:
                            nome = self._nome_gravacao(f"{nome_e}_")  # prefixo próprio: não mistura com as da Friday
                            gravando, gravando_outro = self._clipe(nome, self._beam_do_disparo(fus, nome_e, det.limiar))
                            self._contexto_da_ativacao(nome, gravando[3])
                        nomes_e.append(nome)
                        reg.escrever(_linha("ativou", nota_e, max(vozes), nome, palavra=nome_e, act=act_e))
                        self._ativacao_pendente = self._campos_feixe(nome_e, det.limiar, act_e)
                        self.emissor.emitir("ativacao", _payload(
                            nome_e, nota_e, "conversa", modo="ativa", limiar=det.limiar, limiar_voz=det.limiar_voz,
                            voz=max(vozes), paciencia=e.get("paciencia"), gravacao=nome))
                        self.loop.call_soon_threadsafe(self.evento, "palavra", self._valor_palavra(False, nome_e, nota_e))
                    elif acao == "sombra":
                        print(json.dumps({"palavra_sombra": nome_e, "nota": round(nota_e, 2)}), flush=True)
                        nome = None
                        if self.cfg.get("gravar_ativacoes") and gravando is None:
                            nome = self._nome_gravacao(f"sombra_{nome_e}_")
                            gravando, gravando_outro = self._clipe(nome, self._beam_do_disparo(fus, nome_e, det.limiar))
                        nomes_e.append(nome)
                        act_se = self._nova_ativacao()
                        reg.escrever(_linha("sombra", nota_e, max(vozes), nome, palavra=nome_e, act=act_se))
                        campos_se = self._campos_feixe(nome_e, det.limiar, act_se)
                        if campos_se is not None:  # sombra: o histórico do disparo vai na hora (sem conversa)
                            self.loop.call_soon_threadsafe(self._registrar_historico_escuta, campos_se)
                        self.emissor.emitir("ativacao", _payload(
                            nome_e, nota_e, "sombra", modo="sombra", limiar=det.limiar, limiar_voz=det.limiar_voz,
                            voz=max(vozes), paciencia=e.get("paciencia"), gravacao=nome))
                    q = det.pegar_quase()  # 26/10: o "quase" das extras (antes só a Friday registrava)
                    if registro_palavra.quase_vale(q, det.limiar, det.limiar_voz):
                        print(json.dumps({"palavra_quase": q["nota"], "voz": q["voz"], "palavra": nome_e}), flush=True)
                        nome = None
                        if self.cfg.get("gravar_ativacoes") and gravando is None:
                            nome = self._nome_gravacao(registro_palavra.prefixo_quase_extra(nome_e))
                            gravando, gravando_outro = self._clipe(nome, self._beam_do_disparo(fus, nome_e, det.limiar))
                        nomes_e.append(nome)
                        reg.escrever(_linha("quase", q["nota"], q["voz"], nome, palavra=nome_e))
                    for n_ in nomes_e:
                        if n_ is not None:
                            rej_e.anotar_gravacao(n_)
                    r_ = rej_e.alimentar(nota_e, max(vozes), det.limiar, det.limiar_voz, disp)
                    for n_ in nomes_e:
                        if n_ is not None:
                            rej_e.anotar_gravacao(n_)
                    if (r_ and r_["causa"] in ("paciencia", "sem_voz") and e["modo"] == "ativa" and r_["gravacao"] is None
                            and self.cfg.get("gravar_ativacoes") and gravando is None):
                        # 09/11: a palavra passou num quadro e faltou o seguinte (10:40 com música). O episódio só se
                        # resolve no fim, então o clipe sai do contexto: o episódio inteiro mais ~2 s antes.
                        # spec 2026-11-21: o mesmo vale para a rejeição sem voz (TV no MK2), que antes não deixava clipe.
                        prefixo_ = (registro_palavra.prefixo_sem_voz_extra(nome_e) if r_["causa"] == "sem_voz"
                                    else registro_palavra.prefixo_paciencia_extra(nome_e))
                        nome = self._nome_gravacao(prefixo_)
                        gravando, gravando_outro = self._clipe(nome, self._beam_do_disparo(fus, nome_e, det.limiar),
                                                               quadros=r_["quadros"])
                        r_["gravacao"] = nome
                        reg.escrever(_linha(r_["causa"], r_["nota"], r_["voz"], nome, palavra=nome_e))
                    if r_ and e["modo"] == "ativa":
                        self.emissor.emitir("ativacao", _payload(
                            nome_e, r_["nota"], "barrada", modo="ativa", limiar=det.limiar, limiar_voz=det.limiar_voz,
                            voz=r_["voz"], causa=r_["causa"], paciencia=e.get("paciencia"), gravacao=r_["gravacao"]))
                if modo_f == "desligada" and extras_pred:  # só as extras precisam do trecho; a Friday não é registrada
                    quadro = (pont, False, 0.0, max(vozes), False)
                pont_ant = pont
            prob_fala = self._end_speech_prob(voz, pcm, vad_end)
            if self.fala_em_andamento:
                self.fala_em_andamento = False
                df.iniciar_falando()
                turn_start = seq_q  # a whispered conversation emits no fala_comecou
            limiar_ws = self.cfg.get("whisper_min_ratio_db")
            if self.conversa_sussurrada and limiar_ws is not None:  # D7: sussurro quase não tem VAD; só nesta conversa
                r = whisper_ratio_db(pcm, floor_rms=self.piso_conversa, min_frames=2)
                if r is not None and r >= limiar_ws:
                    prob_fala = 1.0
            ouvido = self.ouvido
            if ouvido is not None:  # two-beam: only the caller's voice counts as speech; turns have a ceiling
                agora = time.monotonic()
                prob_fala, postar, linhas = ouvido.alimentar(prob_fala, agora, self.microfone_aberto, df.falando,
                                                             self.maestro.estado)
                # no ceiling split while the mic is cut waiting for her reply: a split would open a window with no audio
                df.max_quadros = None if self.maestro._mic_fechado else round(self.cfg["turn_max_s"] / 0.08)
                for linha in linhas:
                    print(json.dumps(linha), flush=True)
                if postar:
                    self.loop.call_soon_threadsafe(self.evento, "fala_quem_chamou")
            else:
                df.max_quadros = None
            modo_t, decidiu = self._turnos_antes(df, prob_fala, com_musica)
            fala = df.alimentar(prob_fala)
            fala, fala_loc = self._turnos_depois(df, fala, decidiu)
            if fala == "fala_comecou":
                turn_start = seq_q
            elif fala_loc == "fala_parou" and turn_start is not None:
                if self.maestro.estado in ESTADOS_DE_CONVERSA:  # not for every sound heard in the room all day
                    print(json.dumps({"turn_s": round((seq_q - turn_start) * 0.08, 2)}), flush=True)
                turn_start = None
            if ouvido is not None and fala_loc:
                payload, linhas = ouvido.fala(fala_loc, agora, df.parou_por_teto, *self._beam_deg())
                self._fim_payload = payload if payload is not None else self._fim_payload
                for linha in linhas:
                    print(json.dumps(linha), flush=True)
            t = pico.alimentar(fala_loc, *quadro, extras=extras_pred or None)
            if t:
                reg_falas.escrever(registro_palavra.linha_fala(t))
            self._postar_fala(df, fala, modo_t, decidiu)
            if self.conexao:
                # spec 2026-11-04: "ela falando" = escreveu no aplay há menos de 0,3 s. O portão (padrão None = desligado)
                # só zera o que está abaixo do limiar nesse intervalo; o medidor sempre vê o áudio cru.
                ult = self.alto.ultimo_envio
                ela_falando = ult is not None and time.monotonic() - ult < 0.3
                # 18/11: XVF = canal 0 deste quadro; Jabra = o canal único (pareado na fila). 26/12: na abertura e com
                # música o canal 0 some com a voz de quem fala: vai o canal 1 (conversation_channel.py)
                if ela_falando:  # 21/11: o medidor roda também com o microfone fechado (nada vai ao Gemini então)
                    self.medidor_eco.alimentar(conversa or pcm)
                if self.microfone_aberto or self.guardando_pausa:  # a pausa guarda o áudio na conexão
                    saida = self.canal.pick(pcm, conversa, time.monotonic(), self.alto.ultima_voz)
                    self.loop.call_soon_threadsafe(self.conexao.enviar, portao_eco(saida, ela_falando, self.cfg.get("eco_portao_db")))

    def botao(self):
        if self._botao_cls is None:  # XVF3800: o botão da placa corta o microfone em hardware, sem evento aqui
            return
        b = self._botao_cls(self.det_botao)
        while True:
            cor = b.esperar_toque()
            self.loop.call_soon_threadsafe(self.evento, "botao", cor)

    def teclas(self):
        """Botões +/− do Jabra. Falha aqui NÃO derruba o programa: sem ela só se perde a sincronia do volume."""
        if self._botao_cls is None:  # XVF3800 não tem teclas de volume
            return
        try:
            t = TeclasVolume()
            while True:
                d = t.esperar()
                self.loop.call_soon_threadsafe(self.apertou_volume, d)
        except Exception as e:
            print(json.dumps({"teclas_volume_parou": f"{type(e).__name__}: {e}"}), flush=True)


async def principal():
    loop = asyncio.get_running_loop()
    cfgmod.promover_versao(os.path.dirname(os.path.abspath(__file__)))
    await asyncio.to_thread(mic_sets.at_start)  # 29/12: the voices and thresholds of the microphone plugged in now
    s = Satelite(loop)
    try:
        cfgmod.exigir_endereco(s.cfg)
    except cfgmod.ConfiguracaoIncompleta as e:
        print(json.dumps({"erro_fatal": str(e)}, ensure_ascii=False), flush=True)
        raise SystemExit(2)
    interrompidas = s._limpar_aprendizagem_interrompida()
    s.arranque_do_anel()
    s.volume.iniciar()  # M5: aplica o volume gravado (o último real, da voz ou do botão)
    s.evento("nao_perturbe_inicial", s.cfg["nao_perturbe"])  # arranque: aplica o estado, sem som de confirmação
    morreu = asyncio.Event()
    parar = asyncio.Event()  # 18/12: SIGTERM/SIGINT (systemctl stop, o update) param de forma limpa; antes matavam seco
    for sinal in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sinal, parar.set)
        except (NotImplementedError, RuntimeError, ValueError):
            pass

    def em_thread(fn):
        def corpo():
            try:
                fn()
            except Exception as e:
                print(json.dumps({"erro_fatal": f"{type(e).__name__}: {e}"}), flush=True)
                loop.call_soon_threadsafe(morreu.set)
        threading.Thread(target=corpo, daemon=True).start()

    em_thread(s.captura); em_thread(s.botao)
    if s.doa_livre is not None:  # 17/11: DOA v0 — leitura contínua da direção (só no XVF)
        threading.Thread(target=doa.ler_continuo, args=(s.xvf, s.doa_livre, threading.Event()), daemon=True,
                         kwargs={"energia": s.energia, "ativo": s._escuta_dois_feixes}).start()
    presenca = asyncio.ensure_future(s.disputa.laco_presenca())  # spec 2026-11-16: quantos outros satélites estão online
    threading.Thread(target=s.teclas, daemon=True).start()
    threading.Thread(target=s.duck_laco, daemon=True).start()
    musica = asyncio.ensure_future(s.laco_musica())  # 27/11: palavra tolerante à música
    await porta_local.iniciar(CFG, s.estado_publico, s.ao_mudar_config, s.cfg["porta_local"], s.campainha,
                             palavras_fn=s.palavras_carregadas, comando_fn=s.comando_porta, musica_fn=s._musica_agora,
                             anuncio_fn=s.anuncio, anuncio_dir=ANUNCIOS,
                             anuncio_tem_fn=s.maestro.anuncio_conhecido, timer_voz_dir=TIMER_VOZ,
                             timer_ativo_fn=s.timer_ativo, announce_token_fn=s.player.token)
    print(json.dumps({"iniciado": s.sid}), flush=True)
    # só agora: o aviso também é falado aqui, e para isso a porta local precisa estar de pé
    aviso_interrompidas = asyncio.ensure_future(s._avisar_interrompidas(interrompidas))  # noqa: F841 - guarda a tarefa
    player_start = asyncio.ensure_future(s.player.start())  # numa tarefa: o programa nunca espera o player
    s.carregar_timers()
    s._limpar_timer_voz()
    while not morreu.is_set() and not parar.is_set():
        s.tique()
        try:
            await asyncio.wait_for(morreu.wait(), timeout=0.2)
        except asyncio.TimeoutError:
            pass
    s.encerrar()  # primeiro: a música não espera pelo fechamento da disputa
    presenca.cancel()
    musica.cancel()
    player_start.cancel()
    await s.player.close()
    await s.disputa.fechar()
    sys.exit(0 if parar.is_set() and not morreu.is_set() else 2)


if __name__ == "__main__":
    asyncio.run(principal())
