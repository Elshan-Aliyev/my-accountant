"""HST arithmetic: integer cents, rational rates, one rounding per transaction, half away from zero."""
import pytest

from accounting.tax import calculate


def test_hst_included_at_13_percent_splits_gross_exactly():
    result = calculate(11300, "debit", "included", 1300)
    assert result == {"withdrawal_hst_minor": 11300, "deposit_hst_minor": 0, "withdrawal_ex_hst_minor": 10000, "deposit_ex_hst_minor": 0,
                      "hst_amount_minor": -1300, "net_amount_minor": -10000, "hst_treatment": "included", "tax_rate_bp": 1300,
                      "method": "included_rate"}


@pytest.mark.parametrize("gross,rate_bp,hst", [
    (1, 1300, 0),          # 0.115 cent -> 0
    (100, 1300, 12),       # 11.504... -> 12
    (5650, 1300, 650),     # 50.00 + 6.50
    (3, 2000, 1),          # exactly 0.5 cent -> away from zero (bankers' rounding would give 0)
    (9, 2000, 2),          # exactly 1.5 -> 2
    (15, 2000, 3),         # exactly 2.5 -> 3 (bankers' would give 2)
    (11500, 1500, 1500),   # 15%
    (999_999_999_999, 1300, 115_044_247_787),  # large amounts stay exact (no floating point)
])
def test_rounding_happens_once_per_transaction(gross, rate_bp, hst):
    result = calculate(gross, "debit", "included", rate_bp)
    assert -result["hst_amount_minor"] == hst
    assert result["withdrawal_ex_hst_minor"] + hst == gross  # the pairs always reconcile to the gross amount


def test_a_refund_reverses_the_cash_flow_and_hst_signs():
    result = calculate(11300, "credit", "included", 1300)
    assert (result["withdrawal_hst_minor"], result["deposit_hst_minor"], result["withdrawal_ex_hst_minor"], result["deposit_ex_hst_minor"]) == (0, 11300, 0, 10000)
    assert (result["hst_amount_minor"], result["net_amount_minor"]) == (1300, 10000)


@pytest.mark.parametrize("treatment", ["zero_rated", "exempt"])
def test_zero_rated_and_exempt_have_a_known_zero_hst(treatment):
    result = calculate(4250, "debit", treatment, None)
    assert (result["hst_amount_minor"], result["withdrawal_ex_hst_minor"], result["net_amount_minor"]) == (0, 4250, -4250)
    assert result["hst_treatment"] == treatment and result["tax_rate_bp"] is None and result["method"] == "no_tax"


def test_undetermined_or_missing_inputs_calculate_nothing():
    assert calculate(11300, "debit", "undetermined", None) is None
    assert calculate(None, "debit", "included", 1300) is None   # unknown amount: unknown tax, never 0
    assert calculate(11300, None, "included", 1300) is None     # unknown direction


@pytest.mark.parametrize("args", [
    (0, "debit", "included", 1300), (-5, "debit", "included", 1300), (100, "debit", "included", None),
    (100, "debit", "included", 0), (100, "debit", "included", 5001), (100, "debit", "zero_rated", 1300),
    (100, "debit", "additional", 1300), (100, "sideways", "included", 1300), (100.0, "debit", "included", 1300),
    (100, "debit", "included", 13.0),
])
def test_contradictory_or_unsupported_inputs_are_refused(args):
    with pytest.raises(ValueError):
        calculate(*args)
