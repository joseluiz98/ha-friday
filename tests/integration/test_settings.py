"""Pure settings spec and validation (no Home Assistant)."""

import pytest

from custom_components.friday import settings as st
from custom_components.friday.protocol import Descriptor


def _caps():
    d = Descriptor
    return [
        d("volume", "number", "Volume", min=0, max=100, step=1),
        d("ducking", "switch", "Ducking", hidden=True),
        d("ducking_level", "number", "Level", min=1, max=50, step=1, hidden=True),
        d("ducking_restore", "number", "Restore", min=0, max=10, step=0.5, hidden=True),
        d("continuous_speech_limit", "number", "Cutoff", min=0, max=120, step=5, hidden=True),
        d("wakeword_friday_mode", "select", "M", options=["active", "shadow", "off"], hidden=True),
        d("wakeword_friday_sensitivity", "number", "T", min=0.05, max=0.99, step=0.01, hidden=True),
    ]


def code(fn, *args):
    with pytest.raises(st.SettingError) as err:
        fn(*args)
    return err.value.code


def test_validate_general_ranges():
    assert st.validate_general("end_of_speech_pause", 1.2) == 1.2
    v = st.validate_general("reply_wait", 9.0)
    assert v == 9 and isinstance(v, int)
    assert code(st.validate_general, "follow_up_window", 0) == "out_of_range"
    assert code(st.validate_general, "follow_up_window", 31) == "out_of_range"
    assert code(st.validate_general, "end_of_speech_pause", 0.4) == "out_of_range"
    assert code(st.validate_general, "no_follow_up_while_music", "yes") == "bad_type"
    assert st.validate_general("no_follow_up_while_music", False) is False
    assert st.GENERAL_SPECS["only_wake_word_interrupts"] == {"type": "bool"}
    assert code(st.validate_general, "only_wake_word_interrupts", "yes") == "bad_type"
    assert st.validate_general("only_wake_word_interrupts", False) is False
    assert code(st.validate_general, "close_mic_awaiting_reply", True) == "unknown_key"


def test_validate_advanced_from_descriptors():
    caps = _caps()
    assert st.validate_advanced(caps, "continuous_speech_limit", 0) == 0
    assert code(st.validate_advanced, caps, "continuous_speech_limit", 3) == "out_of_range"
    v = st.validate_advanced(caps, "continuous_speech_limit", 30.0)
    assert v == 30 and isinstance(v, int)
    assert code(st.validate_advanced, caps, "wakeword_friday_mode", "sleep") == "out_of_range"
    assert st.validate_advanced(caps, "wakeword_friday_mode", "shadow") == "shadow"
    assert code(st.validate_advanced, caps, "wakeword_friday_sensitivity", 1.0) == "out_of_range"
    assert st.validate_advanced(caps, "wakeword_friday_sensitivity", 0.35) == 0.35
    assert code(st.validate_advanced, caps, "ducking_level", 20) == "unknown_key"  # 11/11: on the device page
    assert st.validate_advanced(caps, "ducking_restore", 1.5) == 1.5
    assert code(st.validate_advanced, caps, "wakeword_other_mode", "active") == "unknown_key"
    assert code(st.validate_advanced, caps, "volume", 5) == "unknown_key"
    assert code(st.validate_advanced, caps, "ducking", True) == "unknown_key"


def test_advanced_keys_in_descriptor_order():
    assert st.advanced_keys(_caps()) == [
        "ducking_restore", "continuous_speech_limit",
        "wakeword_friday_mode", "wakeword_friday_sensitivity"]
    assert st.advanced_keys([Descriptor("volume", "number", "V")]) == []


def test_board_settings_and_both_threshold_names_reach_the_advanced_form():
    """A v0.6 satellite announces `_threshold`; a satellite older than 0.6.0 still announces `_sensitivity`."""
    caps = [
        Descriptor("beam_lock", "switch", "Beam lock", hidden=True),
        Descriptor("xvf_sys_delay", "number", "XVF3800 delay", min=0, max=256, step=1, hidden=True),
        Descriptor("wakeword_friday_threshold", "number", "T", min=0.05, max=0.99, step=0.01, hidden=True),
        Descriptor("wakeword_sexta_feira_sensitivity", "number", "T", min=0.05, max=0.99, step=0.01, hidden=True),
    ]
    assert st.advanced_keys(caps) == [
        "beam_lock", "xvf_sys_delay", "wakeword_friday_threshold", "wakeword_sexta_feira_sensitivity"]
    assert st.validate_advanced(caps, "beam_lock", False) is False
    assert st.validate_advanced(caps, "xvf_sys_delay", 20) == 20
    assert st.validate_advanced(caps, "wakeword_friday_threshold", 0.35) == 0.35
    assert code(st.validate_advanced, caps, "wakeword_friday_sensitivity", 0.35) == "unknown_key"


def test_update_channel_is_an_advanced_setting():
    """14/11: the update channel lives in the satellite's Advanced step, not on the device page."""
    caps = _caps() + [Descriptor("ota_channel", "select", "Update channel", options=["stable", "alpha"], hidden=True)]
    assert st.advanced_keys(caps)[-1] == "ota_channel"
    assert st.validate_advanced(caps, "ota_channel", "alpha") == "alpha"
    assert code(st.validate_advanced, caps, "ota_channel", "beta") == "out_of_range"


def test_check_wakewords():
    assert code(st.check_wakewords, {"friday": "off", "sexta_feira": "shadow"}) == "one_active_word"
    st.check_wakewords({"friday": "active", "sexta_feira": "shadow"})


def test_general_plan():
    general = {"reply_wait": 8, "follow_up_window": 7, "end_of_speech_pause": 1.2}
    keys = {"reply_wait", "follow_up_window", "end_of_speech_pause"}
    state = {"reply_wait": 8, "follow_up_window": 5, "end_of_speech_pause": 0.8}
    assert st.general_plan(general, state, keys) == {"follow_up_window": 7, "end_of_speech_pause": 1.2}
    assert st.general_plan(general, dict(state, follow_up_window=0), keys) == {"end_of_speech_pause": 1.2}
    assert st.general_plan(general, state, {"reply_wait"}) == {}


def test_recording_switches_are_advanced_settings():
    """18/11: record_ambient and record_activations live in the satellite's Advanced step."""
    d = Descriptor
    caps = _caps() + [d("record_ambient", "switch", "Record ambient audio", hidden=True),
                      d("record_activations", "switch", "Record activations", hidden=True)]
    keys = st.advanced_keys(caps)
    assert "record_ambient" in keys and "record_activations" in keys
    assert st.validate_advanced(caps, "record_ambient", True) is True
    assert st.validate_advanced(caps, "record_activations", False) is False
    assert code(st.validate_advanced, caps, "record_ambient", "on") == "bad_type"
    assert code(st.validate_advanced, caps, "record_activations", 1) == "bad_type"
    # an old agent that does not announce them: unknown
    assert code(st.validate_advanced, _caps(), "record_ambient", True) == "unknown_key"


def test_two_beam_keys_and_texts_in_all_files():
    import json, pathlib
    keys = ["two_beam_listening", "tv_azimuth", "tv_elevation", "caller_margin", "tv_margin",
            "caller_silence", "turn_ceiling"]
    assert all(k in st.ADVANCED_FIXED for k in keys)
    base = pathlib.Path(st.__file__).parent
    for f in ("strings.json", "translations/en.json", "translations/pt-BR.json"):
        adv = json.loads((base / f).read_text())["config_subentries"]["satellite"]["step"]["advanced"]
        for k in keys:
            assert adv["data"][k] and 0 < len(adv["data_description"][k]) <= 220


def test_kill_switches_are_advanced_settings():
    """I6: the two tv-proof kill switches (hidden, no entity) must be reachable from the Advanced step."""
    import json, pathlib
    d = Descriptor
    caps = _caps() + [d("pi_turns_without_lock", "switch", "Turns without lock", hidden=True),
                      d("listen_beam", "switch", "Listening beam", hidden=True)]
    keys = st.advanced_keys(caps)
    assert "pi_turns_without_lock" in keys and "listen_beam" in keys
    assert st.validate_advanced(caps, "listen_beam", False) is False
    assert st.validate_advanced(caps, "pi_turns_without_lock", True) is True
    assert code(st.validate_advanced, caps, "listen_beam", "off") == "bad_type"
    base = pathlib.Path(st.__file__).parent
    for f in ("strings.json", "translations/en.json", "translations/pt-BR.json"):
        adv = json.loads((base / f).read_text())["config_subentries"]["satellite"]["step"]["advanced"]
        for k in ("pi_turns_without_lock", "listen_beam"):
            assert adv["data"][k] and 0 < len(adv["data_description"][k]) <= 220


def test_wake_word_threshold_fields_explain_automatic():
    """Task 11b (owner 15/12): the "0 = automatic" rule shows right under every wake word threshold field."""
    import json, pathlib
    base = pathlib.Path(st.__file__).parent
    for f in ("strings.json", "translations/en.json", "translations/pt-BR.json"):
        adv = json.loads((base / f).read_text())["config_subentries"]["satellite"]["step"]["advanced"]
        keys = [k for k in adv["data"] if k.startswith("wakeword_") and k.endswith(("_sensitivity", "_threshold"))]
        assert {"wakeword_friday_threshold", "wakeword_sexta_feira_threshold",
                "wakeword_friday_sensitivity", "wakeword_sexta_feira_sensitivity"} <= set(keys)
        for k in keys:
            text = adv["data_description"].get(k, "")
            assert "0" in text and 0 < len(text) <= 220, (f, k)


BOARD_TEXTS = {
    "strings.json": {
        "beam_lock": ("Beam lock", "Holds the listening beam on the caller. It has no effect while two-beam listening is on."),
        "xvf_sys_delay": ("XVF3800 delay", "Audio delay of the board, in samples (factory value 12). A wrong value makes the echo cancellation worse."),
    },
    "translations/en.json": {
        "beam_lock": ("Beam lock", "Holds the listening beam on the caller. It has no effect while two-beam listening is on."),
        "xvf_sys_delay": ("XVF3800 delay", "Audio delay of the board, in samples (factory value 12). A wrong value makes the echo cancellation worse."),
    },
    "translations/pt-BR.json": {
        "beam_lock": ("Trava de feixe", "Mantém o feixe de escuta em quem chamou. Não tem efeito com a escuta por dois feixes ligada."),
        "xvf_sys_delay": ("Atraso da XVF3800", "Atraso de áudio da placa, em amostras (de fábrica, 12). Um valor errado piora o cancelamento de eco."),
    },
}


def test_board_settings_and_threshold_rows_have_the_texts_of_the_brief():
    """The labels and help of the two board settings, and the `_threshold` rows copied from the `_sensitivity` ones."""
    import json, pathlib
    base = pathlib.Path(st.__file__).parent
    for f, texts in BOARD_TEXTS.items():
        adv = json.loads((base / f).read_text())["config_subentries"]["satellite"]["step"]["advanced"]
        for key, (label, help_text) in texts.items():
            assert adv["data"][key] == label, (f, key)
            assert adv["data_description"][key] == help_text, (f, key)
        for word in ("friday", "sexta_feira"):
            for kind in ("data", "data_description"):
                assert adv[kind][f"wakeword_{word}_threshold"] == adv[kind][f"wakeword_{word}_sensitivity"], (f, word, kind)
