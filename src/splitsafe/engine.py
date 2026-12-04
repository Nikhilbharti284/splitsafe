from decimal import Decimal, ROUND_HALF_UP, ROUND_CEILING
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

D = lambda x: Decimal(str(x))
Q2 = lambda x: x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def compute_token2022_gross_up_atomic(
    net_atomic: int, fee_bps: int, max_fee_atomic: Optional[int] = None
) -> Dict[str, int]:
    """
    Exact SPL Token-2022 transfer fee inverse in integer atomic units.
    Forward fee: fee(G) = min(ceil(G * bps / 10000), max_fee_atomic).
    Inverse for target net N: G = min(ceil(N * 10000 / (10000 - bps)), N + max_fee_atomic).
    """
    if net_atomic < 0 or fee_bps < 0 or fee_bps >= 10000:
        raise ValueError("Invalid net_atomic or fee_bps (0..9999)")
    if net_atomic == 0 or fee_bps == 0:
        return {"gross_atomic": net_atomic, "fee_atomic": 0, "net_received_atomic": net_atomic}

    denom = 10000 - fee_bps
    g_uncapped = (net_atomic * 10000 + denom - 1) // denom
    if max_fee_atomic is not None and max_fee_atomic >= 0:
        gross = min(g_uncapped, net_atomic + max_fee_atomic)
    else:
        gross = g_uncapped

    # Forward verification per spl-token-2022-interface
    raw_fee = (gross * fee_bps + 9999) // 10000
    fee = min(raw_fee, max_fee_atomic) if (max_fee_atomic is not None and max_fee_atomic >= 0) else raw_fee
    net_received = gross - fee
    if net_received < net_atomic:
        gross += (net_atomic - net_received)
        raw_fee = (gross * fee_bps + 9999) // 10000
        fee = min(raw_fee, max_fee_atomic) if (max_fee_atomic is not None and max_fee_atomic >= 0) else raw_fee
        net_received = gross - fee

    return {"gross_atomic": gross, "fee_atomic": fee, "net_received_atomic": net_received}


def atomic_to_ui_str(atomic: int, decimals: int) -> str:
    """Format atomic integer as clean non-scientific decimal UI string."""
    scale = Decimal(10) ** decimals
    val = (Decimal(atomic) / scale).normalize()
    s = format(val, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def build_solana_pay_uri(
    recipient: str,
    amount_ui_str: str,
    mint: str,
    is_native_sol: bool,
    label: str = "SplitSafe",
    message: str = "Bill split via SplitSafe",
) -> str:
    """Build Solana Pay v1 spec-compliant transfer-request URI."""
    rec = recipient.strip()
    if len(rec) < 32:
        raise ValueError("Recipient must be a valid Solana Base58 wallet address")
    params: Dict[str, str] = {"amount": amount_ui_str}
    if not is_native_sol:
        params["spl-token"] = mint
    if label:
        params["label"] = label
    if message:
        params["message"] = message
    return f"solana:{rec}?{urlencode(params)}"


def evaluate_payment_request(
    symbol: str,
    mint: str,
    is_native_sol: bool,
    decimals: int,
    bill_total_local: float,
    currency: str,
    fx_usd_per_local: float,
    split_count: int,
    token_price_usd: Optional[float],
    reserve_usd: Optional[float],
    price_change_24h_pct: Optional[float],
    top1_holder_pct: Optional[float],
    top10_holder_pct: Optional[float],
    holders_7d_change_pct: Optional[float],
    is_token_2022: bool = False,
    transfer_fee_bps: int = 0,
    max_fee_atomic: Optional[int] = None,
    onchain_paused: bool = False,
    default_account_frozen: bool = False,
    recipient: str = "85dYVCWv7WnVfHevFw7WCyRsWKK6YFs75cE2GWtVprVG",
    label: str = "SplitSafe",
) -> Dict[str, Any]:
    """Deterministic consumer bill-split, Token-2022 gross-up, and payment-readiness evaluator."""
    if bill_total_local <= 0 or split_count < 1 or split_count > 50 or fx_usd_per_local <= 0:
        raise ValueError("Invalid bill amount, split count (1-50), or FX rate")

    per_person_local = Q2(D(bill_total_local) / D(split_count))
    per_person_usd = Q2(per_person_local * D(fx_usd_per_local))

    reasons: List[str] = []
    if token_price_usd is None or token_price_usd <= 0 or reserve_usd is None:
        return {
            "symbol": symbol,
            "mint": mint,
            "currency": currency.upper(),
            "per_person_local": str(per_person_local),
            "per_person_usd": str(per_person_usd),
            "payer_sends_ui": None,
            "fee_ui": None,
            "receiver_gets_ui": None,
            "solana_pay_uri": None,
            "verdict": "INSUFFICIENT_DATA",
            "reasons": ["MISSING_LIVE_PRICE_OR_RESERVE_DATA"],
        }

    px = D(token_price_usd)
    res = D(reserve_usd)
    scale = Decimal(10) ** decimals
    net_tokens_dec = per_person_usd / px
    net_atomic = int((net_tokens_dec * scale).to_integral_value(rounding=ROUND_CEILING))

    fee_calc = compute_token2022_gross_up_atomic(net_atomic, int(transfer_fee_bps), max_fee_atomic)
    payer_ui = atomic_to_ui_str(fee_calc["gross_atomic"], decimals)
    fee_ui = atomic_to_ui_str(fee_calc["fee_atomic"], decimals)
    recv_ui = atomic_to_ui_str(fee_calc["net_received_atomic"], decimals)

    uri = build_solana_pay_uri(
        recipient=recipient,
        amount_ui_str=payer_ui,
        mint=mint,
        is_native_sol=is_native_sol,
        label=label,
        message=f"SplitSafe {per_person_local} {currency.upper()} ({symbol})",
    )

    high_risk: List[str] = []
    caution: List[str] = []

    if onchain_paused:
        high_risk.append("TOKEN2022_PAUSED_ONCHAIN")
    if default_account_frozen:
        high_risk.append("TOKEN2022_DEFAULT_ACCOUNT_FROZEN")
    if res < D(10000):
        high_risk.append("REPORTED_RESERVES_UNDER_10K")
    elif per_person_usd > res * D("0.05"):
        high_risk.append("PAYMENT_EXCEEDS_5PCT_OF_REPORTED_RESERVES")

    if int(transfer_fee_bps) > 0:
        caution.append(f"TOKEN2022_TRANSFER_FEE_{int(transfer_fee_bps)}BPS_GROSSED_UP")
    if is_token_2022:
        caution.append("TOKEN2022_WALLET_COMPATIBILITY_REQUIRED")
    if top1_holder_pct is not None and D(top1_holder_pct) >= D(30):
        caution.append(f"TOP1_HOLDER_SHARE_{Q2(D(top1_holder_pct))}PCT")
    if price_change_24h_pct is not None and abs(D(price_change_24h_pct)) >= D(15):
        caution.append(f"LARGE_24H_PRICE_MOVE_{Q2(D(price_change_24h_pct))}PCT")
    if holders_7d_change_pct is not None and D(holders_7d_change_pct) <= D(-5):
        caution.append(f"HOLDER_COUNT_DROP_7D_{Q2(D(holders_7d_change_pct))}PCT")

    if high_risk:
        verdict = "HIGH_RISK_REVIEW"
        reasons = high_risk + caution
    elif caution:
        verdict = "CAUTION_REVIEW"
        reasons = caution
    else:
        verdict = "READY_TO_REQUEST"
        reasons = ["ALL_DATA_DRIVEN_CHECKS_PASSED"]

    return {
        "symbol": symbol,
        "mint": mint,
        "currency": currency.upper(),
        "per_person_local": str(per_person_local),
        "per_person_usd": str(per_person_usd),
        "payer_sends_ui": payer_ui,
        "fee_ui": fee_ui,
        "receiver_gets_ui": recv_ui,
        "solana_pay_uri": uri,
        "verdict": verdict,
        "reasons": reasons,
    }
