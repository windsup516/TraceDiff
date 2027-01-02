"""Direct contracts for the argument lifetime planner outside sys.settrace."""

import dis
from types import SimpleNamespace

import pytest

from tracediff.profiling import lifetime
from tracediff.profiling.runner import Function

wordcode = pytest.mark.skipif(
    not (lifetime.SYNC_LOCALS or lifetime.CACHED_LOCALS),
    reason="only the CPython 3.10–3.12 collector decodes argument writes",
)


def _mutate(value, /, *items, flag=True, **extra):
    result = value
    value = 0
    del items
    return result, flag, extra, value


def _readonly(first, second=2, *, named=3, **kwargs):
    return first, second, named, kwargs


def _outer(value):
    def middle():
        def child():
            nonlocal value
            value = None

        return child

    return middle()


def test_only_parameters_are_named_in_frame_order():
    assert lifetime.argument_names(_mutate.__code__) == ("value", "flag", "items", "extra")
    assert lifetime.argument_names(_readonly.__code__) == ("first", "second", "named", "kwargs")
    assert lifetime.argument_names(_outer(None).__code__) == ()


@wordcode
def test_instruction_offsets_match_real_argument_stores_and_deletes():
    code = _mutate.__code__
    writes = dict(lifetime._writes(code, set(lifetime.argument_names(code))))
    assert list(writes.values()) == ["value", "items"]
    assert {
        ins.offset: ins.argval for ins in dis.get_instructions(code) if ins.offset in writes
    } == writes
    assert lifetime.lifetime_plan(code).writes == writes
    assert not lifetime.lifetime_plan(_readonly.__code__).skip
    assert not lifetime.lifetime_plan((lambda: 1).__code__).skip


@wordcode
def test_extended_arg_resets_between_wordcode_instructions():
    namespace = {}
    parameters = ", ".join(f"a{i}" for i in range(270))
    exec(f"def job({parameters}):\n    del a260, a4, a269\n", namespace)
    code = namespace["job"].__code__
    assert [
        arg for _, op, arg in lifetime._instructions(code) if op == dis.opmap["DELETE_FAST"]
    ] == [
        260,
        4,
        269,
    ]
    assert list(lifetime._writes(code, {"a4"})) == [
        (ins.offset, "a4") for ins in dis.get_instructions(code) if ins.argval == "a4"
    ]


@wordcode
def test_cell_argument_local_cell_and_inherited_free_variable_are_distinct():
    def factory(shared):
        def edit(argument):
            nonlocal shared
            local = 1

            def read():
                return argument, local

            argument = 2
            del shared
            return read

        return edit

    code = factory(3).__code__
    assert list(lifetime.lifetime_plan(code).writes.values()) == ["argument", "shared"]
    assert lifetime._child_writes(_outer.__code__, {"value"})
    assert not lifetime._child_writes(_outer.__code__, {"other"})
    assert lifetime.lifetime_plan(_outer.__code__).nested
    assert not lifetime.lifetime_plan(code).nested


@wordcode
def test_sibling_hint_only_affects_a_reader_of_the_same_cell():
    def factory(shared):
        def price(n):
            return shared * n

        return price

    code = factory(4).__code__
    assert not lifetime.lifetime_plan(code, {"n", "other"}).skip
    assert lifetime.lifetime_plan(code, {"shared"}).skip


@wordcode
def test_unsupported_layout_skips_input_instead_of_aborting_the_target(monkeypatch):
    def unavailable(*_):
        raise IndexError("unknown slot")

    monkeypatch.setattr(lifetime, "_writes", unavailable)
    plan = lifetime.lifetime_plan(_readonly.__code__)
    assert plan.skip and not plan.writes


@wordcode
def test_per_step_cache_uses_identity_not_code_equality():
    index = SimpleNamespace(nonlocals={})
    step = Function({"id": "sample.py::job"}, 0)
    code = _mutate.__code__
    first = step.lifetime(code, index)
    assert step.lifetime(code, index) is first
    replacement = code.replace()
    assert replacement == code and replacement is not code
    assert step.lifetime(replacement, index) is not first


@wordcode
def test_sync_plan_is_reused_only_when_needed_and_never_writes_values():
    def task(value):
        del value
        yield 1

    code = task.__code__
    plan = lifetime.lifetime_plan(code)
    notices = set()
    frame = SimpleNamespace(f_code=code, f_locals={})
    for item in (0, 0.5, 1j, False, None, b"plain", "plain"):
        frame.f_locals["value"] = item
        assert plan.sync(frame, notices) is None
    item = object()
    frame.f_locals["value"] = item
    sync = plan.sync(frame, notices)
    assert sync is not None and sync.last == max(plan.writes)
    assert sync.lines[task.__code__.co_firstlineno + 1] == sync.last
    assert plan.sync(frame, notices) is sync
    assert frame.f_locals == {"value": item}
    assert not notices
    assert lifetime.lifetime_plan(_readonly.__code__).sync(frame, notices) is None


@wordcode
def test_only_a_matching_parent_is_refreshed_after_a_nonlocal_write():
    changes = []

    class Parent:
        def __init__(self, name):
            self.f_code = SimpleNamespace(co_freevars=(name,), co_cellvars=())

        @property
        def f_locals(self):
            changes.append(self)
            return {}

    code = _outer(None).__code__
    plan = lifetime.lifetime_plan(code)
    frame = SimpleNamespace(f_code=code, f_locals={"value": object()}, f_lasti=max(plan.writes))
    sync = plan.sync(frame, set())
    reader = Parent("value")
    stack = [{"frame": reader}, {"frame": Parent("unrelated")}, {"frame": frame}]
    sync.refresh(frame, stack)
    assert not changes
    frame.f_lasti += 2
    sync.refresh(frame, stack)
    assert changes == [reader]


@pytest.mark.skipif(not lifetime.SYNC_LOCALS, reason="CPython 3.10 absolute jump layout")
def test_3_10_loop_back_edge_keeps_refresh_active_until_the_loop_finishes():
    def task(item):
        for _ in range(4):
            item = object()
        yield item

    code = task.__code__
    plan = lifetime.lifetime_plan(code)
    frame = SimpleNamespace(f_code=code, f_locals={"item": object()})
    sync = plan.sync(frame, set())
    assert sync.last > max(plan.writes)
    assert code.co_code[sync.last] in dis.hasjabs


@pytest.mark.parametrize(
    "args, expected",
    [
        (["-m", "tracediff"], []),
        (["-B", "-Sm", "tracediff"], ["-B", "-S"]),
        (["-Smtracediff"], ["-S"]),
        (["-S", "-mtracediff"], ["-S"]),
        (["-W", "ignore", "-m", "tracediff"], ["-W", "ignore"]),
        (["-B", "-W", "ignore:spam", "cli.pyz"], ["-B", "-W", "ignore:spam"]),
        (["-I", "-S", "cli.pyz"], ["-I", "-S"]),
        (["-S", "--", "-cli.pyz"], ["-S"]),
        (
            ["--check-hash-based-pycs", "always", "-m", "tracediff"],
            ["--check-hash-based-pycs", "always"],
        ),
        (["-BW", "ignore:spam", "-Smtracediff"], ["-BW", "ignore:spam", "-S"]),
        (["-X", "dev", "-Wignore:spam", "cli.pyz"], ["-X", "dev", "-Wignore:spam"]),
        (["-Xmode=mtracediff", "-B", "cli.pyz"], ["-Xmode=mtracediff", "-B"]),
        (["-Sc", "import runpy; ..."], ["-S"]),
        (["-Ocimport runpy; ..."], ["-O"]),
    ],
)
def test_interpreter_options_are_separated_from_the_cli(monkeypatch, args, expected):
    from tracediff.profiling import environment

    monkeypatch.setattr(environment.sys, "argv", ["tool", "run", "job.py"])
    monkeypatch.setattr(environment.sys, "orig_argv", ["python", *args, "run", "job.py"])
    assert environment.python_prefix(True) == ["python", *expected]
