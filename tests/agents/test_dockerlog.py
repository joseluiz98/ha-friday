import subprocess

from friday_server_agent import dockerlog


def runner(answers, seen):
    def run(cmd, **kw):
        seen.append(cmd)
        code, out = answers(cmd)
        return subprocess.CompletedProcess(cmd, code, out, None)
    return run


def test_readable_log_is_read_with_the_plain_command():
    seen = []
    assert dockerlog.friday_log("6h", run=runner(lambda c: (0, "all\n"), seen)) == "all\n"
    assert seen == [["docker", "logs", "--since", "6h", "friday"]]


def test_corrupt_old_log_falls_back_to_a_shorter_tail():
    """07/12: NUL bytes in a rotated file make `docker logs --since` exit 1; a short tail never reaches them."""
    seen = []

    def answers(cmd):
        if "--tail" in cmd and int(cmd[cmd.index("--tail") + 1]) <= 4000:
            return 0, "pronto: abra\n"
        return 1, "error from daemon in stream: invalid character '\\x00'\n"

    assert dockerlog.friday_log("1796658000", run=runner(answers, seen)) == "pronto: abra\n"
    assert seen[-1] == ["docker", "logs", "--since", "1796658000", "--tail", "4000", "friday"]
    assert len(seen) == 3


def test_log_that_cannot_be_read_at_all_is_none():
    seen = []
    assert dockerlog.friday_log("6h", run=runner(lambda c: (1, "daemon down"), seen)) is None
    assert len(seen) == 5
