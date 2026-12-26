"""cd /homeassistant/tools/satelite/programa && python3 -m unittest test_verificador -v"""
import unittest
import verificador as vf


def clipe(cat, grupo, base, rotulo, nota=0.0, vad=0.9):
    return {"cat": cat, "grupo": grupo, "base": base, "vad": [vad] * len(base), "rotulo": rotulo,
            "quadros": vf.quadros_positivos(base) if rotulo else list(range(len(base))), "nota": nota}


class TestMotivoFalado(unittest.TestCase):
    """Desk-check B6: the reason is read aloud: short, in plain words, nothing about the parts inside."""

    def test_cada_criterio_tem_um_motivo_em_palavras_simples(self):
        cats = {"nova": [1, 10], "falsas": [30, 31], "pessoa:ana": [0, 10], "verdadeiras": [1, 100],
                "historico": [1, 60], "fala_livre": [9, 1]}
        base = {"falsas": [31, 31], "verdadeiras": [100, 100], "historico": [50, 60], "fala_livre": [0, 1]}
        textos = [t for _, t in vf.criterios(cats, {"ana": 9}, base)] + ["o limiar 0.42 não foi avaliado"]
        self.assertEqual(len(textos), 7)
        for t in textos:
            m = vf.motivo_falado(t)
            self.assertNotEqual(m, t)
            self.assertLessEqual(len(m), 200)
            for interno in ("satélite", "modelo", "verificador", "servidor", "cérebro", "limiar", "disparo", "trein"):
                self.assertNotIn(interno, m.lower(), t)


class TestDobras(unittest.TestCase):
    def test_mesmo_grupo_mesma_dobra_e_rodizio(self):
        self.assertEqual(vf.dobras(["b", "a", "c", "a", "d", "e", "f"], k=5),
                         {"a": 0, "b": 1, "c": 2, "d": 3, "e": 4, "f": 0})


class TestQuadros(unittest.TestCase):
    def test_positivos(self):
        self.assertEqual(vf.quadros_positivos([0.1, 0.3, 0.29, 0.8]), [1, 3])

    def test_fala_livre_tira_a_vizinhanca_da_palavra(self):
        base = [0.0] * 40
        base[20] = 0.9
        q = vf.quadros_fala_livre(base)
        self.assertNotIn(20, q); self.assertNotIn(8, q); self.assertNotIn(32, q)
        self.assertIn(7, q); self.assertIn(33, q)


class TestAceita(unittest.TestCase):
    def test_verificador_decide_acima_do_limiar_base(self):
        base, vad = [0.0, 0.35, 0.0], [0.9] * 3
        self.assertTrue(vf.aceita(base, [0.0, 0.9, 0.0], vad, 0.3, 0.5, 0.6))
        self.assertFalse(vf.aceita(base, [0.0, 0.2, 0.0], vad, 0.3, 0.5, 0.6))

    def test_abaixo_do_limiar_base_vale_a_nota_base(self):
        self.assertFalse(vf.aceita([0.0, 0.35, 0.0], [0.9] * 3, [0.9] * 3, 0.4, 0.5, 0.6))

    def test_paciencia_pede_quadros_seguidos(self):
        vad = [0.9] * 4
        um, dois = [0.0, 0.9, 0.0, 0.0], [0.0, 0.9, 0.9, 0.0]
        self.assertFalse(vf.aceita(um, um, vad, 0.3, 0.5, 0.6, paciencia=2))
        self.assertTrue(vf.aceita(dois, dois, vad, 0.3, 0.5, 0.6, paciencia=2))

    def test_avaliar_usa_a_paciencia_com_e_sem_verificador(self):
        c = clipe("nova", "g1", [0.0, 0.9, 0.0], 1, nota=0.9)
        tabela = vf.avaliar([c], lambda lista: None, lambda m, c: [c["nota"]] * len(c["base"]), 0.6, paciencia=2)
        self.assertEqual(tabela[("base", 0.5)]["nova"], [0, 1])
        self.assertEqual(tabela[(vf.ENTRADA_VERIFICADOR, 0.5)]["nova"], [0, 1])

    def test_porta_de_voz(self):
        self.assertFalse(vf.aceita([0.0, 0.9, 0.0], [0.9] * 3, [0.1] * 3, 0.3, 0.5, 0.6))


class TestAvaliar(unittest.TestCase):
    def test_cada_clipe_avaliado_so_pelo_modelo_que_nao_o_viu(self):
        clipes = [clipe("nova", f"k:{i}", [0.0, 0.4, 0.0], 1, nota=0.9) for i in range(10)] + \
                 [clipe("falsas", f"f:{i}", [0.0, 0.6, 0.0], 0, nota=0.1) for i in range(5)]
        treinos = []

        def treinar(lista):
            grupos = {c["grupo"] for c in lista}
            treinos.append(grupos)
            return grupos

        def notas_de(modelo, c):
            assert c["grupo"] not in modelo
            return [c["nota"]] * len(c["base"])

        t = vf.avaliar(clipes, treinar, notas_de, 0.6)
        self.assertEqual(len(treinos), 5)
        self.assertEqual(t[(0.2, 0.5)]["nova"], [10, 10])
        self.assertEqual(t[(0.2, 0.5)]["falsas"], [0, 5])
        self.assertEqual({k[0] for k in t}, {0.2, "base"})  # a entrada do verificador é fixa
        # a referência (detector de hoje) não treina nada: nota = base, nos mesmos clipes
        self.assertEqual(len(treinos), 5)
        self.assertEqual(t[("base", 0.5)]["nova"], [0, 10])    # a base 0,4 < 0,5 NÃO dispara: 0 de 10
        self.assertEqual(t[("base", 0.5)]["falsas"], [5, 5])   # a base 0,6 dispara nas 5 falsas


class TestEscolher(unittest.TestCase):
    """Portão D17, revisado em 15/10: a referência é o detector de hoje (só a base, nota 0,5/0,6/0,7) nos MESMOS
    clipes, não números absolutos de contagens ao vivo. Medido: base 28/31 falsas, 104/105 verdadeiras, 30/60 antigas."""

    def tabela(self, nova, falsas, verd=(104, 105), hist=(30, 60), base=None):
        base = dict({"falsas": (28, 31), "verdadeiras": (104, 105), "historico": (30, 60)}, **(base or {}))
        cats = {"nova": nova, "falsas": falsas, "verdadeiras": verd, "historico": hist}
        t = {(vf.ENTRADA_VERIFICADOR, lp): {k: list(v) for k, v in cats.items()} for lp in vf.LIMIARES_PALAVRA}
        for lp in vf.LIMIARES_PALAVRA:
            t[("base", lp)] = {k: list(v) for k, v in base.items()}
        return t

    def test_aprova_quando_cumpre_tudo(self):
        ok, combo, textos, falhou = vf.escolher(self.tabela((9, 10), (3, 31), hist=(39, 60)), {}, 0.5)
        self.assertTrue(ok); self.assertIsNone(falhou)
        self.assertIn("disparos falsos que sobraram: 3 de 31 (hoje 28)", textos)

    def test_o_portao_antigo_reprovava_a_tabela_de_15_10_e_o_novo_aprova(self):
        # avaliação prévia (0,2; 0,6): falsas 2/31, verdadeiras 101/105, histórico 39/60; base 28/104/30
        ok, _, _, falhou = vf.escolher(self.tabela((9, 10), (2, 31), verd=(101, 105), hist=(39, 60)), {}, 0.5)
        self.assertTrue(ok, falhou)

    def test_julga_na_entrada_fixa_e_no_limiar_dado(self):
        ok, (lv, lp), _, _ = vf.escolher(self.tabela((9, 10), (3, 31), hist=(39, 60)), {}, 0.25)
        self.assertEqual((lv, lp), (0.2, 0.25))

    def test_reprova_com_o_primeiro_criterio_que_falhou(self):
        ok, _, _, falhou = vf.escolher(self.tabela((7, 10), (3, 31), hist=(39, 60)), {}, 0.5)
        self.assertFalse(ok)
        self.assertEqual(falhou, "tentativas da pessoa nova aceitas: 7 de 10")

    def test_falsas_relativas_a_base(self):
        # base aceita 28; o verificador pode deixar passar no máximo 20% disso (5)
        self.assertTrue(vf.escolher(self.tabela((9, 10), (5, 31), hist=(39, 60)), {}, 0.5)[0])
        ok, _, _, falhou = vf.escolher(self.tabela((9, 10), (6, 31), hist=(39, 60)), {}, 0.5)
        self.assertFalse(ok); self.assertIn("disparos falsos", falhou)

    def test_verdadeiras_perdem_no_maximo_a_tolerancia(self):
        self.assertTrue(vf.escolher(self.tabela((9, 10), (3, 31), verd=(101, 105), hist=(39, 60)), {}, 0.5)[0])  # base 104 − 3
        ok, _, _, falhou = vf.escolher(self.tabela((9, 10), (3, 31), verd=(100, 105), hist=(39, 60)), {}, 0.5)
        self.assertFalse(ok); self.assertIn("verdadeiras", falhou)

    def test_a_referencia_e_sempre_o_detector_de_hoje_nao_o_do_mesmo_limiar(self):
        # 15/10: com a base medida em cada limiar da palavra, o 0,7 (base 90) passava perdendo 4 chamadas verdadeiras
        # em relação à produção (0,5; base 104). A referência é a de produção.
        t = self.tabela((9, 10), (3, 31), verd=(100, 105), hist=(39, 60))
        t[(0.2, 0.5)]["verdadeiras"] = [97, 105]
        t[("base", 0.7)]["verdadeiras"] = [90, 105]
        ok, (lv, lp), _, falhou = vf.escolher(t, {}, 0.5)
        self.assertFalse(ok); self.assertIn("verdadeiras", falhou)

    def test_historico_nao_pode_ficar_abaixo_da_base(self):
        ok, _, _, falhou = vf.escolher(self.tabela((9, 10), (3, 31), hist=(29, 60)), {}, 0.5)
        self.assertFalse(ok); self.assertIn("antigas", falhou)
        self.assertTrue(vf.escolher(self.tabela((9, 10), (3, 31), hist=(30, 60)), {}, 0.5)[0])

    def test_pessoa_ja_cadastrada_nao_pode_perder_mais_de_uma(self):
        t = self.tabela((9, 10), (3, 31), hist=(39, 60))
        for k, cats in t.items():
            if k[0] != "base":
                cats["pessoa:jose"] = [7, 10]
        ok, _, _, falhou = vf.escolher(t, {"jose": 9}, 0.5)
        self.assertFalse(ok); self.assertIn("jose", falhou)

    def test_fala_livre_nao_pode_ganhar_disparos(self):
        t = self.tabela((9, 10), (3, 31), hist=(39, 60))
        for k, cats in t.items():
            cats["fala_livre"] = [0, 1] if k[0] == "base" else [2, 1]
        ok, _, _, falhou = vf.escolher(t, {}, 0.5)
        self.assertFalse(ok); self.assertIn("fala livre", falhou)

    def test_limiar_fora_da_faixa_e_avaliado(self):
        # o limiar em uso antes (ex.: 0,42) entra na tabela para poder ser mantido
        t = vf.avaliar([clipe("nova", f"n{i}", [0.1, 0.45, 0.1], 1, nota=0.9) for i in range(5)],
                       lambda l: None, lambda m, c: [c["nota"]] * len(c["base"]), 0.6, limiares_palavra=(0.42,))
        self.assertIn((0.2, 0.42), t); self.assertIn(("base", 0.5), t)


class TestEscolherLimiar(unittest.TestCase):
    """Task 11b (dono, 15/12): a VM aplica a regra (o menor limiar com até 0,03 disparo sem a palavra por hora, com o
    freio dos 95% das chamadas); a Pi usa a proposta, exceto com o limiar do dono ou mudança dentro do ruído da medida."""

    def sala(self, **p):
        return {"ok": True, "hours": 300, "proposal": {"threshold": 0.3, "rate": 0.02, "reason": "ceiling", **p}}

    def test_uses_the_room_proposal(self):
        self.assertEqual(vf.escolher_limiar(self.sala(), 0.42), (0.3, None))
        self.assertEqual(vf.escolher_limiar(self.sala(threshold=0.2, reason="brake", braked=True), 0.55), (0.2, None))

    def test_a_move_inside_the_noise_keeps_the_value(self):
        """26/12: the data split between 0.4 and 0.5, so neither is a reason to move away from the value in use."""
        sup = {"0.4": 0.42, "0.5": 0.58}
        for anterior, proposto in ((0.42, 0.4), (0.42, 0.5), (0.5, 0.4), (0.4, 0.5)):
            self.assertEqual(vf.escolher_limiar(self.sala(threshold=proposto, support=sup), anterior),
                             (anterior, vf.MOTIVO_RUIDO), (anterior, proposto))

    def test_a_clear_move_is_applied(self):
        sup = {"0.35": 0.04, "0.5": 0.96}
        self.assertEqual(vf.escolher_limiar(self.sala(threshold=0.5, support=sup), 0.42), (0.5, None))
        # the shares of one side add up, and 0.9 is enough (floats: 0.6 + 0.3)
        sup = {"0.25": 0.6, "0.3": 0.3, "0.5": 0.1}
        self.assertEqual(vf.escolher_limiar(self.sala(threshold=0.25, support=sup), 0.5), (0.25, None))

    def test_a_threshold_equal_to_the_value_in_use_counts_for_no_side(self):
        sup = {"0.4": 0.2, "0.5": 0.8}
        self.assertEqual(vf.escolher_limiar(self.sala(threshold=0.5, support=sup), 0.4), (0.4, vf.MOTIVO_RUIDO))

    def test_a_bad_start_moves_even_when_the_support_is_split_below_it(self):
        sup = {"0.4": 0.42, "0.5": 0.58}
        self.assertEqual(vf.escolher_limiar(self.sala(threshold=0.5, support=sup), 0.7), (0.5, None))

    def test_without_a_usable_support_or_previous_value_as_before(self):
        for sup in (None, {}, [], "x", {"x": 0.5}, {"0.4": "0.5"}, {"0.4": True}, {"0.4": 1.5}, {"0.4": -0.1},
                    {"0.4": float("nan")}):
            self.assertEqual(vf.escolher_limiar(self.sala(threshold=0.3, support=sup), 0.42), (0.3, None), sup)
        self.assertEqual(vf.escolher_limiar(self.sala(support={"0.5": 1.0}), None), (0.3, None))

    def test_manual_wins_over_the_support(self):
        sala = self.sala(threshold=0.5, support={"0.5": 1.0})
        self.assertEqual(vf.escolher_limiar(sala, 0.2, manual=True), (0.2, "manual"))

    def test_no_measure_keeps_current(self):
        for sala in (None, {"ok": False}, {"ok": True}, {"ok": True, "proposal": "x"}):
            lim, motivo = vf.escolher_limiar(sala, 0.42)
            self.assertEqual(lim, 0.42); self.assertTrue(motivo)

    def test_empty_proposal_keeps_current_with_its_reason(self):
        for reason in ("room_audio", "not_judged", "no_calls", "outro"):
            lim, motivo = vf.escolher_limiar(self.sala(threshold=None, reason=reason), 0.42)
            self.assertEqual(lim, 0.42); self.assertTrue(motivo)
        self.assertIn("juiz", vf.escolher_limiar(self.sala(threshold=None, reason="not_judged"), 0.42)[1])

    def test_without_previous_and_without_measure_uses_today_reference(self):
        self.assertEqual(vf.escolher_limiar(None, None)[0], vf.REFERENCIA_PALAVRA)

    def test_manual_threshold_is_never_changed(self):
        self.assertEqual(vf.escolher_limiar(self.sala(), 0.2, manual=True), (0.2, "manual"))

    def test_range_and_constants(self):
        self.assertEqual(vf.LIMIARES_PALAVRA, (0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.6, 0.7))
        self.assertEqual((vf.ENTRADA_VERIFICADOR, vf.TETO_DISPAROS_H, vf.MIN_HORAS_AMBIENTE), (0.2, 0.03, 34))


class TestDecidir(unittest.TestCase):
    def tabela(self, nova):
        return {(0.2, lp): {"nova": list(nova), "falsas": [0, 5]} for lp in vf.LIMIARES_PALAVRA + (0.42,)} | {
            ("base", lp): {"falsas": [5, 5]} for lp in vf.LIMIARES_PALAVRA}

    def test_learning_keeps_the_value_when_the_move_is_inside_the_noise(self):
        sala = {"ok": True, "proposal": {"threshold": 0.3, "rate": 0.0, "support": {"0.3": 0.6, "0.5": 0.4}}}
        r = vf.decidir(self.tabela((9, 10)), {}, sala, 0.42, False)
        self.assertTrue(r["aprovado"])  # the criteria are checked at the value that stays
        self.assertEqual((r["limiar_palavra"], r["limiar_motivo"], r["taxa"]), (0.42, vf.MOTIVO_RUIDO, None))
        av, _ = vf.avisos_do_limiar(r, "Friday", 0.42, False, None, False)
        self.assertEqual(av, [])

    def test_decide_with_rates(self):
        r = vf.decidir(self.tabela((9, 10)), {}, {"ok": True, "proposal": {"threshold": 0.3, "rate": 0.0}}, 0.42, False)
        self.assertTrue(r["aprovado"]); self.assertEqual((r["limiar_verificador"], r["limiar_palavra"]), (0.2, 0.3))
        self.assertEqual(r["numeros"]["nova"], "9/10")

    def test_refused_keeps_the_reason(self):
        r = vf.decidir(self.tabela((5, 10)), {}, None, 0.42, False)
        self.assertFalse(r["aprovado"]); self.assertEqual(r["motivo"], "entendi poucas das tentativas")
        self.assertIn("pessoa nova", " ".join(r["numeros"]["textos"])); self.assertEqual(r["limiar_palavra"], 0.42)

    def test_previous_missing_from_table_is_refused_not_crashed(self):
        r = vf.decidir(self.tabela((9, 10)), {}, None, 0.47, False)
        self.assertFalse(r["aprovado"])


class TestTabelaJson(unittest.TestCase):
    def test_round_trip(self):
        t = {(0.2, 0.42): {"nova": [9, 10]}, ("base", 0.5): {"falsas": [1, 2]}}
        import json
        self.assertEqual(vf.tabela_de_json(json.loads(json.dumps(vf.tabela_para_json(t)))), t)


class TestFinalizar(unittest.TestCase):
    def treino(self, nova=(9, 10)):
        t = {(0.2, lp): {"nova": list(nova)} for lp in vf.LIMIARES_PALAVRA + (0.42,)}
        return {"palavra": "friday", "tabela": vf.tabela_para_json(t), "modelo_tmp": "/tmp/x.pkl", "negativos": {}}

    def test_asks_the_room_rates_with_the_new_verifier(self):
        pedidos, apagados = [], []
        r = vf.finalizar(self.treino(), {}, 0.42, False,
                         lambda tmp: pedidos.append(tmp) or {"ok": True, "hours": 300, "rates": {"0.25": 0.0},
                                                             "proposal": {"threshold": 0.25, "rate": 0.0}},
                         apagados.append)
        self.assertEqual(pedidos, ["/tmp/x.pkl"]); self.assertEqual(apagados, [])
        self.assertTrue(r["aprovado"]); self.assertEqual(r["limiar_palavra"], 0.25); self.assertNotIn("tabela", r)
        self.assertEqual(r["sala"], {"ok": True, "hours": 300})

    def test_manual_does_not_ask_the_room(self):
        r = vf.finalizar(self.treino(), {}, 0.42, True, lambda tmp: self.fail("asked"), lambda p: None)
        self.assertEqual((r["limiar_palavra"], r["limiar_motivo"]), (0.42, "manual"))

    def test_room_failure_keeps_current(self):
        r = vf.finalizar(self.treino(), {}, 0.42, False, lambda tmp: {"ok": False, "error": "http 500"}, lambda p: None)
        self.assertTrue(r["aprovado"]); self.assertEqual(r["limiar_palavra"], 0.42)

    def test_refused_deletes_the_temporary_model(self):
        apagados = []
        r = vf.finalizar(self.treino((5, 10)), {}, 0.42, False, lambda tmp: {"ok": False}, apagados.append)
        self.assertFalse(r["aprovado"]); self.assertEqual(apagados, ["/tmp/x.pkl"]); self.assertNotIn("modelo_tmp", r)

    def test_early_refusal_passes_through(self):
        r = vf.finalizar({"aprovado": False, "motivo": "faltam negativos"}, {}, 0.42, False, lambda t: None, lambda p: None)
        self.assertEqual(r["motivo"], "faltam negativos")


class TestAvisosDoLimiar(unittest.TestCase):
    """Task 11b (dono, 15/12): aviso quando o processo automático muda o limiar; uma vez quando falta som da sala."""
    R = {"aprovado": True, "limiar_palavra": 0.3, "taxa": 0.012}

    def test_changed_threshold_is_notified_with_its_rate(self):
        av, nf = vf.avisos_do_limiar(self.R, "Friday", 0.55, False, None, False)
        self.assertEqual(av, [{"aviso": "wake_threshold_changed", "word": "Friday", "old": 0.55, "new": 0.3,
                               "rate": 0.012}])

    def test_nothing_when_the_value_does_not_change(self):
        self.assertEqual(vf.avisos_do_limiar(dict(self.R, limiar_palavra=0.55), "Friday", 0.55, False, None, False)[0], [])
        self.assertEqual(vf.avisos_do_limiar(self.R, "Friday", 0.3, False, None, False)[0], [])
        self.assertEqual(vf.avisos_do_limiar(dict(self.R, aprovado=False), "Friday", 0.55, False, None, False)[0], [])
        self.assertEqual(vf.avisos_do_limiar(self.R, "Friday", 0.55, True, None, False)[0], [])  # manual

    def test_short_room_audio_notified_once_and_rearmed_after_a_full_run(self):
        curto = {"ok": True, "queued": False, "hours": 20.0}
        av, nf = vf.avisos_do_limiar(dict(self.R, limiar_palavra=0.55), "Friday", 0.55, False, curto, False)
        self.assertEqual(av, [{"aviso": "wake_threshold_no_room_audio", "word": "Friday", "hours": 20.0,
                               "min_hours": 34}])
        self.assertTrue(nf)
        self.assertEqual(vf.avisos_do_limiar(dict(self.R, limiar_palavra=0.55), "Friday", 0.55, False, curto, nf)[0], [])
        _, nf = vf.avisos_do_limiar(dict(self.R, limiar_palavra=0.55), "Friday", 0.55, False,
                                    {"ok": True, "queued": True, "hours": 50.0}, nf)
        self.assertFalse(nf)
        self.assertTrue(vf.avisos_do_limiar(dict(self.R, limiar_palavra=0.55), "Friday", 0.55, False, curto, nf)[0])

    def test_failed_upload_keeps_the_mark(self):
        self.assertEqual(vf.avisos_do_limiar(self.R, "Friday", 0.3, False, {"ok": False}, True), ([], True))

    def test_decidir_carries_the_rate_of_the_chosen_threshold(self):
        t = {(0.2, lp): {"nova": [9, 10]} for lp in vf.LIMIARES_PALAVRA}
        r = vf.decidir(t, {}, {"ok": True, "proposal": {"threshold": 0.3, "rate": 0.01}}, 0.5, False)
        self.assertEqual((r["limiar_palavra"], r["taxa"]), (0.3, 0.01))


class TestApoio(unittest.TestCase):
    def test_ouviu_mal(self):
        self.assertEqual(vf.ouviu_mal([[0.1, 0.2], [0.4], [0.0]]), 2)

    def test_dez_tentativas(self):
        r = vf.recortes_tentativas(65.5)
        self.assertEqual(len(r), 10)
        self.assertEqual(r[0], (1.7, 7.3))
        self.assertEqual(r[5][0], round(1.5 + 30 + 4.9 + 0.2, 2))

    def test_vinte_tentativas_cabem_na_gravacao(self):
        r = vf.recortes_tentativas(126.0)
        self.assertEqual(len(r), 20)
        self.assertLessEqual(r[-1][1], 126.0)
        self.assertTrue(all(a < b for a, b in r))
