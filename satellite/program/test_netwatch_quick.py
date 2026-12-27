import ast, contextlib, io, json, os, shutil, subprocess, tempfile, unittest
from unittest import mock

import net_recovery as nr
import netwatch_quick as nq

BOOT = "boot-1"


class Fake:
    """Injectable `run`: answers nmcli, ip and ping; records every argv. `boom` makes every call raise."""

    def __init__(self, state="connected", gw="192.0.2.1", ping_code=0, boom=None):
        self.state, self.gw, self.ping_code, self.boom = state, gw, ping_code, boom
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if self.boom is not None:
            raise self.boom
        out, code = "", 0
        if argv[0] == "nmcli":
            out, code = (f"{self.state}\n", 0) if self.state is not None else ("", 1)
        elif argv[0] == "ip" and self.gw:
            out = f"default via {self.gw} dev wlan0 proto dhcp src 192.0.2.15 metric 600\n"
        elif argv[0] == "ping":
            code = self.ping_code
        return subprocess.CompletedProcess(argv, code, out, "")


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.state = os.path.join(self.d, "state.json")
        self.boot = os.path.join(self.d, "boot_id")
        with open(self.boot, "w") as f:
            f.write(BOOT + "\n")
        self.write_state(dict(nr.fresh_state(), boot_id=BOOT, last_check=1000.0))

    def write_state(self, st):
        with open(self.state, "w") as f:
            json.dump(st, f)

    def quiet(self, fake=None):
        self.fake = fake or Fake()
        return nq.quiet(self.fake, self.state, self.boot)


class QuietTest(Base):
    def test_rest_state_with_all_checks_passing_is_quiet(self):
        self.assertIs(self.quiet(), True)

    def test_checks_run_cheapest_first(self):
        self.quiet()
        self.assertEqual(self.fake.calls, [["nmcli", "-t", "-f", "STATE", "general"],
                                           ["ip", "-4", "route", "show", "default"],
                                           ["ping", "-c", "1", "-W", "2", "192.0.2.1"]])

    def test_each_state_field_away_from_rest_is_not_quiet(self):
        changes = {"failed_rounds": 1, "step": 1, "failing_since": 1000.0, "last_round": 1000.0,
                   "exhausted": True, "announced": True, "chain_reboots": [{"ts": 900.0, "boot_id": BOOT}],
                   "boot_id": "boot-0"}
        for key, value in changes.items():
            with self.subTest(key=key):
                st = dict(nr.fresh_state(), boot_id=BOOT, last_check=1000.0)
                st[key] = value
                self.write_state(st)
                self.assertIs(self.quiet(), False)
                self.assertEqual(self.fake.calls, [])  # the state is read before any command runs

    def test_wrong_types_are_not_quiet(self):
        wrong = {"failed_rounds": 0.0, "step": False, "exhausted": 0, "announced": None,
                 "chain_reboots": None, "failing_since": "1000", "last_round": 0}
        for key, value in wrong.items():
            with self.subTest(key=key):
                self.write_state(dict(nr.fresh_state(), boot_id=BOOT, last_check=1000.0, **{key: value}))
                self.assertIs(self.quiet(), False)

    def test_missing_key_is_not_quiet(self):
        for key in nr.fresh_state():
            if key == "last_check":
                continue  # the one field a quiet run does write: its absence is no reason to run the full check
            with self.subTest(key=key):
                st = dict(nr.fresh_state(), boot_id=BOOT, last_check=1000.0)
                del st[key]
                self.write_state(st)
                self.assertIs(self.quiet(), False)

    def test_missing_state_file_is_not_quiet(self):
        os.remove(self.state)
        self.assertIs(self.quiet(), False)

    def test_corrupt_or_not_an_object_state_is_not_quiet(self):
        for text in ("{", "[]", "3", ""):
            with self.subTest(text=text):
                with open(self.state, "w") as f:
                    f.write(text)
                self.assertIs(self.quiet(), False)

    def test_unreadable_boot_id_is_not_quiet(self):
        os.remove(self.boot)
        self.assertIs(self.quiet(), False)

    def test_empty_boot_id_is_not_quiet(self):
        with open(self.boot, "w") as f:
            f.write("\n")
        self.write_state(dict(nr.fresh_state(), boot_id="", last_check=1000.0))
        self.assertIs(self.quiet(), False)

    def test_another_boot_is_not_quiet(self):
        with open(self.boot, "w") as f:
            f.write("boot-2\n")
        self.assertIs(self.quiet(), False)

    def test_nmcli_not_connected_is_not_quiet(self):
        self.assertIs(self.quiet(Fake(state="connecting")), False)
        self.assertIs(self.quiet(Fake(state=None)), False)

    def test_no_default_gateway_is_not_quiet(self):
        self.assertIs(self.quiet(Fake(gw=None)), False)

    def test_failing_ping_is_not_quiet(self):
        self.assertIs(self.quiet(Fake(ping_code=1)), False)

    def test_command_that_raises_or_times_out_is_not_quiet(self):
        self.assertIs(self.quiet(Fake(boom=OSError("no nmcli"))), False)
        self.assertIs(self.quiet(Fake(boom=subprocess.TimeoutExpired("nmcli", 15))), False)

    def test_a_quiet_run_would_record_only_last_check(self):
        # the proof that quiet() skips nothing the full check would have written (net_recovery.decide, healthy)
        st = dict(nr.fresh_state(), boot_id=BOOT, last_check=1000.0)
        obs = nr.Observation(has_profile=True, healthy=True, pi_at_fault=False, conversation_open=False,
                             boot_id=BOOT, uptime_s=10_000.0)
        d = nr.decide(st, obs, 2000.0)
        self.assertEqual((d.action, d.speak), (nr.NONE, False))
        strip = lambda s: {k: v for k, v in s.items() if k != "last_check"}
        self.assertEqual(strip(d.state), strip(st))
        self.assertEqual(d.state["last_check"], 2000.0)

    def test_a_stale_last_check_with_no_failure_keeps_the_light_off(self):
        self.write_state(dict(nr.fresh_state(), boot_id=BOOT, last_check=1000.0))
        self.assertIs(self.quiet(), True)  # nothing is written, so last_check stays old
        self.assertIs(nr.read_net_down(10_000.0, self.state), False)


class ModuleTest(unittest.TestCase):
    def test_imports_only_the_standard_modules_it_needs(self):
        path = os.path.join(os.path.dirname(os.path.abspath(nq.__file__)), "netwatch_quick.py")
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module or "")
        self.assertEqual(names, {"json", "os", "subprocess", "sys"})

    def test_paths_are_those_of_the_full_check(self):
        self.assertEqual(nq.STATE_PATH, nr.STATE_PATH)
        self.assertEqual(nq.BOOT_PATH, "/proc/sys/kernel/random/boot_id")
        self.assertTrue(os.path.isfile(nq.FULL))
        self.assertEqual(os.path.basename(nq.FULL), "netwatch.py")


class MainTest(Base):
    def test_quiet_run_execs_nothing_and_prints_nothing(self):
        buf = io.StringIO()
        with mock.patch.object(os, "execv") as execv, contextlib.redirect_stdout(buf):
            nq.main(Fake(), self.state, self.boot)
        execv.assert_not_called()
        self.assertEqual(buf.getvalue(), "")

    def test_not_quiet_execs_the_complete_check_as_today(self):
        with mock.patch.object(os, "execv") as execv:
            nq.main(Fake(ping_code=1), self.state, self.boot)
        execv.assert_called_once_with(nq.sys.executable, [nq.sys.executable, "-u", nq.FULL])

    def test_a_quick_check_that_fails_for_an_unknown_reason_execs_the_complete_check(self):
        with mock.patch.object(os, "execv") as execv:
            nq.main(Fake(boom=RuntimeError("unseen")), self.state, self.boot)
        execv.assert_called_once()


if __name__ == "__main__":
    unittest.main()
