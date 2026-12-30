from tracediff.cli import main


def test_no_command_auto_demo_or_own_runs(tmp_path, monkeypatch):
    from tracediff import trace_node, trace_run

    monkeypatch.setenv("TRACEDIFF_DIR", str(tmp_path))
    calls = []
    monkeypatch.setattr("tracediff.server.serve", lambda **kw: calls.append(kw))
    assert main([]) == 0
    assert calls[-1]["demo"] and calls[-1]["open_browser"]
    with trace_run("first", strict=True), trace_node("calc"):
        pass
    assert main([]) == 0
    assert not calls[-1]["demo"]
