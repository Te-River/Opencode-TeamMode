"""Budget state machine: unlimited by default, optional human ceiling, no reset."""

from computeruse.safety import ActionBudget


def test_budget_counts_up_to_the_limit_then_refuses():
    budget = ActionBudget(3)
    assert [budget.try_consume() for _ in range(3)] == [True, True, True]
    assert budget.try_consume() is False
    assert budget.try_consume() is False  # a refusal never consumes
    assert budget.used == 3
    assert budget.exhausted is True


def test_budget_snapshot_is_the_authoritative_reading():
    budget = ActionBudget(200)
    budget.try_consume()
    budget.try_consume()
    snapshot = budget.snapshot()
    assert snapshot == {
        "used": 2,
        "limit": 200,
        "remaining": 198,
        "exhausted": False,
        "unlimited": False,
    }


def test_budget_zero_or_negative_means_unlimited():
    for value in (0, -5):
        budget = ActionBudget(value)
        assert budget.limit == 0
        assert budget.unlimited is True
        for _ in range(1000):
            assert budget.try_consume() is True
        assert budget.used == 1000
        assert budget.exhausted is False
        snapshot = budget.snapshot()
        assert snapshot["unlimited"] is True
        assert snapshot["remaining"] == -1
        assert snapshot["exhausted"] is False


def test_budget_default_is_unlimited():
    budget = ActionBudget()
    assert budget.limit == 0
    assert budget.unlimited is True


def test_finite_budget_refuses_the_eighth_call_when_limit_is_seven():
    budget = ActionBudget(7)
    assert [budget.try_consume() for _ in range(7)] == [True] * 7
    assert budget.try_consume() is False
    snapshot = budget.snapshot()
    assert snapshot["limit"] == 7
    assert snapshot["unlimited"] is False
    assert snapshot["used"] == 7
    assert snapshot["exhausted"] is True


def test_budget_has_no_reset_path():
    # The point of a finite budget is that a human has to come back: the class
    # must not grow a method that clears it.
    budget = ActionBudget(1)
    budget.try_consume()
    public = [name for name in dir(budget) if not name.startswith("_")]
    assert "reset" not in public
