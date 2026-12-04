import pytest
from splitsafe.engine import compute_token2022_gross_up_atomic, build_solana_pay_uri, evaluate_payment_request


def test_token2022_capped_gross_up_exact_auditor_case():
    # Exact spl-token-2022-interface case: net=10000, fee=1% (100 bps), max_fee=3 -> gross=10003 (NOT 10102)
    res = compute_token2022_gross_up_atomic(10000, 100, max_fee_atomic=3)
    assert res["gross_atomic"] == 10003
    assert res["fee_atomic"] == 3
    assert res["net_received_atomic"] == 10000


def test_token2022_uncapped_gross_up_delivers_at_least_net():
    res = compute_token2022_gross_up_atomic(10000, 200, max_fee_atomic=None)
    assert res["net_received_atomic"] >= 10000
    assert res["gross_atomic"] - res["fee_atomic"] == res["net_received_atomic"]


def test_solana_pay_uri_native_sol_omits_spl_token():
    uri = build_solana_pay_uri("85dYVCWv7WnVfHevFw7WCyRsWKK6YFs75cE2GWtVprVG", "0.5", "So11111111111111111111111111111111111111112", True)
    assert uri.startswith("solana:85dYVCWv7WnVfHevFw7WCyRsWKK6YFs75cE2GWtVprVG?")
    assert "amount=0.5" in uri
    assert "spl-token=" not in uri


def test_solana_pay_uri_spl_includes_mint():
    mint = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
    uri = build_solana_pay_uri("85dYVCWv7WnVfHevFw7WCyRsWKK6YFs75cE2GWtVprVG", "40", mint, False)
    assert f"spl-token={mint}" in uri


def test_missing_price_or_reserves_returns_insufficient_data():
    res = evaluate_payment_request("UNK", "11111111111111111111111111111111", False, 6, 120.0, "USD", 1.0, 3, None, None, None, None, None, None)
    assert res["verdict"] == "INSUFFICIENT_DATA"
    assert res["solana_pay_uri"] is None


def test_thin_reserves_flags_high_risk_review():
    res = evaluate_payment_request("THIN", "11111111111111111111111111111111", False, 6, 120.0, "USD", 1.0, 3, 0.01, 4000.0, 2.0, 12.0, 35.0, 1.5)
    assert res["verdict"] == "HIGH_RISK_REVIEW"
    assert "REPORTED_RESERVES_UNDER_10K" in res["reasons"]


def test_token2022_fee_and_wallet_compat_flags_caution():
    res = evaluate_payment_request("FEE", "11111111111111111111111111111111", False, 6, 120.0, "USD", 1.0, 3, 1.0, 500000.0, 0.2, 8.0, 20.0, 2.0, is_token_2022=True, transfer_fee_bps=100, max_fee_atomic=5000000)
    assert res["verdict"] == "CAUTION_REVIEW"
    assert "TOKEN2022_TRANSFER_FEE_100BPS_GROSSED_UP" in res["reasons"]
    assert float(res["payer_sends_ui"]) > float(res["receiver_gets_ui"])


def test_clean_liquid_token_returns_ready_to_request():
    res = evaluate_payment_request("USDC", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", False, 6, 120.0, "USD", 1.0, 3, 1.0, 50000000.0, 0.01, 5.0, 18.0, 0.4)
    assert res["verdict"] == "READY_TO_REQUEST"
    assert res["payer_sends_ui"] == "40"
    assert res["receiver_gets_ui"] == "40"


def test_inr_currency_conversion_split():
    res = evaluate_payment_request("USDC", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", False, 6, 3000.0, "INR", 0.0108, 3, 1.0, 50000000.0, 0.0, 5.0, 15.0, 0.2)
    assert res["per_person_local"] == "1000.00"
    assert res["per_person_usd"] == "10.80"


def test_invalid_inputs_raise():
    with pytest.raises(ValueError):
        compute_token2022_gross_up_atomic(-1, 100)
    with pytest.raises(ValueError):
        build_solana_pay_uri("short", "1", "mint", True)


def test_token2022_100pct_capped_fee_no_div_zero():
    res = compute_token2022_gross_up_atomic(10000, 10000, max_fee_atomic=5)
    assert res["gross_atomic"] == 10005
    assert res["fee_atomic"] == 5
    assert res["net_received_atomic"] == 10000


def test_scaled_ui_amount_blocks_payable_qr():
    res = evaluate_payment_request("SPYx", "XsoCS1TfEyfFhfvj8EtZ528L3CaKBDBRqRapnBbDF2W", False, 8, 120.0, "USD", 1.0, 3, 736.0, 2500000.0, 0.5, 25.0, 60.0, -4.0, is_token_2022=True, has_scaled_ui_amount=True)
    assert res["verdict"] == "UNSUPPORTED_EXTENSION"
    assert res["solana_pay_uri"] is None


def test_exact_cent_split_reconciliation_10_div_3():
    res = evaluate_payment_request("USDC", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", False, 6, 10.0, "USD", 1.0, 3, 1.0, 50000000.0, 0.0, 5.0, 15.0, 0.1)
    sh = res["split_shares"]
    assert sh["base_share"] == "3.33"
    assert sh["remainder_share"] == "3.34"
    assert sh["remainder_payers"] == 1
    assert sh["reconciled_total"] == "10.00"


def test_blank_or_invalid_recipient_produces_no_uri():
    res = evaluate_payment_request("USDC", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", False, 6, 120.0, "USD", 1.0, 3, 1.0, 50000000.0, 0.0, 5.0, 15.0, 0.1, recipient="bad")
    assert res["solana_pay_uri"] is None
