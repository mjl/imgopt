# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""tools.run: spawning a tool, its exit status and output."""

import threading

from imgopt.tools import run


def test_exit_status():
    assert run("sh", "-c", "exit 0")
    assert not run("sh", "-c", "exit 3")
    assert not run("no-such-tool-imgopt")


def test_stdout(tmp_path):
    out = tmp_path / "out"
    out.write_text("old and longer")
    assert run("sh", "-c", "echo hi; echo err >&2", stdout=out)
    assert out.read_text() == "hi\n"                       # truncated; stderr not in it
    assert not run("sh", "-c", "echo hi", stdout=tmp_path / "missing" / "out")


def test_stdin_is_empty():
    assert run("sh", "-c", 'test -z "$(cat)"')


def test_sigpipe_default():
    # Python ignores SIGPIPE; a tool must not inherit that
    assert not run("sh", "-c", "kill -PIPE $$")


def test_parallel(tmp_path):
    results = []
    threads = [threading.Thread(target=lambda i=i: results.append(run("sh", "-c", f"exit {i % 2}")))
               for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [False] * 8 + [True] * 8
