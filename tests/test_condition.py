import pytest

import orpheus_graph as orp
from orpheus_graph import C, K, R, S, X
from orpheus_graph.graph.condition import evaluate, references, render, structural_problems


class Env:
    def __init__(self, values=None, sensitive=(), functions=None):
        self.values = values or {}
        self.sensitive = set(sensitive)
        self.functions = functions or {}

    def lookup(self, name):
        return self.values.get(name)

    def call_function(self, name):
        return self.functions[name]()

    def is_sensitive(self, name):
        return name in self.sensitive


def check(condition, **values):
    return evaluate(condition.expr, Env(values))


def test_comparisons():
    assert check(S("n") > 8, n=9)
    assert not check(S("n") > 8, n=8)
    assert check(S("n") <= 8, n=8)
    assert check(S("a") == "x", a="x")
    assert check(S("a") != "x", a="y")


def test_empty_slot_compares_false_never_errors():
    assert not check(S("n") > 8)
    assert not check(S("n") == 8)
    assert not check(S("n") != 8)
    assert check(C.not_(S("n") > 8))  # documented consequence


def test_no_javascript_coercion():
    assert not check(S("n") == "8", n=8)
    assert not check(S("n") > "3", n=8)
    assert not check(S("flag") == 1, flag=True)
    assert not check(S("flag").is_(True), flag=1)
    assert check(S("flag").is_(True), flag=True)
    assert check(S("x").empty())


def test_membership_and_contains():
    assert check(S("seat").in_(["a", "b"]), seat="a")
    assert check(S("seat").not_in(["a", "b"]), seat="c")
    assert check(S("tags").contains("x"), tags=["x", "y"])
    assert not check(S("tags").contains("x"))


def test_filled_empty():
    assert check(S("d").filled(), d="2026-01-01")
    assert check(S("d").empty())
    assert not check(S("d").filled())


def test_combinators_and_always():
    assert check(C.all(S("a").filled(), S("a") > 1), a=2)
    assert check(C.any(S("a").is_(True), S("b").is_(True)), b=True)
    assert check(C.always())


def test_matches_uses_search_and_rejects_non_text():
    assert check(S("t").matches("^ab"), t="abc")
    assert not check(S("t").matches("^ab"), t=5)


def test_context_constant_runtime_namespaces():
    env = Env({"$context.branch": "north", "$constants.max": 8, "$runtime.attempts": 2})
    assert evaluate((X("branch") == "north").expr, env)
    assert evaluate((S("n") > K("max")).expr, Env({"n": 9, "$constants.max": 8}))
    assert evaluate((R.attempts >= 2).expr, env)
    assert R.visits("pick_date").name == "$runtime.visits.pick_date"


def test_opaque_condition_calls_function():
    cond = C.py("holiday", reads=["date"], label="public holiday")
    assert evaluate(cond.expr, Env(functions={"holiday": lambda: True}))
    assert references(cond.expr).opaque
    assert references(cond.expr).slots == {"date"}


def test_condition_has_no_truth_value():
    with pytest.raises(TypeError, match=r"C\.all"):
        bool(S("n") > 3)
    with pytest.raises(TypeError):
        8 < S("n") < 40  # noqa: B015
    with pytest.raises(TypeError):
        bool(S("n"))


def test_references_collects_everything():
    cond = C.all(S("a") > K("k"), X("c") == "x", R.attempts > 1, S("b").filled())
    refs = references(cond.expr)
    assert refs.slots == {"a", "b"}
    assert refs.constants == {"k"}
    assert refs.context == {"c"}
    assert refs.runtime == {"attempts"}


def test_malformed_input_raises_condition_error():
    with pytest.raises(orp.ConditionError):
        evaluate({"nope": [1, 2]}, Env())
    with pytest.raises(orp.ConditionError):
        evaluate({"<": [1]}, Env())
    with pytest.raises(orp.ConditionError):
        evaluate({"a": 1, "b": 2}, Env())


def test_depth_limit():
    expr = {"var": "x"}
    for _ in range(40):
        expr = {"!": [expr]}
    with pytest.raises(orp.ConditionError):
        evaluate(expr, Env())
    assert any("nested" in p for p in structural_problems(expr))


@pytest.mark.parametrize("pattern", ["(a+)+$", "(a*)*b", "(x{1,5})+", r"(a)\1", "(?=a)b", "(?<!a)b"])
def test_unsafe_patterns_rejected(pattern):
    assert structural_problems(S("t").matches(pattern).expr)


def test_safe_patterns_accepted():
    assert not structural_problems(S("t").matches(r"^\d{3}-\d{4}$").expr)
    assert not structural_problems(S("t").matches("(ab|cd)").expr)


def test_long_text_is_capped():
    assert check(S("t").matches("z$"), t="a" * 5000 + "z") is False


def test_render_with_values_and_masking():
    cond = S("party_size") > 8
    assert render(cond.expr) == "party_size > 8"
    assert render(cond.expr, Env({"party_size": 6})) == "party_size(6) > 8"
    assert render(cond.expr, Env({"party_size": 6}, sensitive={"party_size"})) == "party_size(***) > 8"
    assert render(S("d").filled().expr) == "d filled"
    assert "py:holiday" in render(C.py("x", label="holiday").expr)


def test_serialised_form_is_jsonlogic():
    assert C.all(S("date").filled(), S("n") <= 8).expr == \
        {"and": [{"filled": "date"}, {"<=": [{"var": "n"}, 8]}]}


def test_not_in_is_false_on_an_empty_slot_like_not_equal():
    from orpheus_graph.graph.condition import evaluate

    class Empty:
        def lookup(self, name):
            return None

        def call_function(self, name):
            raise AssertionError

        def is_sensitive(self, name):
            return False

    assert evaluate(S("x").not_in(["a"]).expr, Empty()) is False
    assert evaluate((S("x") != "a").expr, Empty()) is False


def test_is_none_is_refused_in_favor_of_empty():
    import pytest

    with pytest.raises(ValueError, match="empty"):
        S("x").is_(None)
