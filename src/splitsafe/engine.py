import re
from decimal import Decimal, ROUND_HALF_UP, ROUND_CEILING, ROUND_DOWN
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

D = lambda x: Decimal(str(x))
Q2 = lambda x: x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
BASE58_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def is_valid_solana_address(addr: str) -> bool:
    return bool(addr and BASE58_RE.match(addr.strip()))


def compute_split_shares(bill_total_local: float, split_count: int) -> Dict[str, Any]:
    """Reconcile bill split to the exact cent (e.g. $10.00 / 3 -> 2x $3.33 + 1x $3.34 = $10.00)."""
    total_cents = int((D(bill_total_local) * D(100)).to_integral_value(rounding=ROUND_HALF_UP))
    base_cents, rem_cents = divmod(total_cents, split_count)
    base_dec = (Decimal(base_cents) / D(100)).quantize(Decimal("0.01"))
    rem_dec = (Decimal(base_cents + 1) / D(100)).quantize(Decimal("0.01"))
    return {
        "base_share": str(base_dec),
        "remainder_share": str(rem_dec) if rem_cents > 0 else str(base_dec),
        "remainder_payers": rem_cents,
        "base_payers": split_count - rem_cents,
        "reconciled_total": str((Decimal(total_cents) / D(100)).quantize(Decimal("0.01"))),
    }


def compute_token2022_gross_up_atomic(
    net_atomic: int, fee_bps: int, max_fee_atomic: Optional[int] = None
) -> Dict[str, int]:
    """
    Exact spl-token-2022-interface transfer fee inverse in integer atomic units.
    Supports capped 100% (10,000 bps) fee cleanly without division by zero.
    """
    if net_atomic < 0 or fee_bps < 0 or fee_bps > 10000:
        raise ValueError("Invalid net_atomic or fee_bps (0..10000)")
    if net_atomic == 0 or fee_bps == 0:
        return {"gross_atomic": net_atomic, "fee_atomic": 0, "net_received_atomic": net_atomic}

    if fee_bps == 10000:
        if max_fee_atomic is None or max_fee_atomic < 0:
            raise ValueError("Uncapped 100% (10,000 bps) transfer fee cannot deliver positive net amount")
        gross = net_atomic + max_fee_atomic
        return {"gross_atomic": gross, "fee_atomic": max_fee_atomic, "net_received_atomic": net_atomic}

    denom = 10000 - fee_bps
    g_uncapped = (net_atomic * 10000 + denom - 1) // denom
    if max_fee_atomic is not None and max_fee_atomic >= 0:
        gross = min(g_uncapped, net_atomic + max_fee_atomic)
    else:
        gross = g_uncapped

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
    rec = recipient.strip()
    if not is_valid_solana_address(rec):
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
    decimals: Optional[int],
    bill_total_local: float,
    currency: str,
    fx_usd_per_local: Optional[float],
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
    has_scaled_ui_amount: bool = False,
    onchain_paused: bool = False,
    default_account_frozen: bool = False,
    recipient: str = "85dYVCWv7WnVfHevFw7WCyRsWKK6YFs75cE2GWtVprVG",
    label: str = "SplitSafe",
) -> Dict[str, Any]:
    if bill_total_local <= 0 or split_count < 1 or split_count > 50:
        raise ValueError("Invalid bill amount or split count (1-50)")

    shares = compute_split_shares(bill_total_local, split_count)
    per_person_local = D(shares["base_share"])

    if fx_usd_per_local is None or fx_usd_per_local <= 0 or decimals is None or token_price_usd is None or token_price_usd <= 0 or reserve_usd is None:
        return {
            "symbol": symbol, "mint": mint, "currency": currency.upper(),
            "split_shares": shares, "per_person_local": str(per_person_local), "per_person_usd": None,
            "payer_sends_ui": None, "fee_ui": None, "receiver_gets_ui": None, "solana_pay_uri": None,
            "verdict": "INSUFFICIENT_DATA", "reasons": ["MISSING_LIVE_PRICE_FX_OR_MINT_METADATA"],
        }

    per_person_usd = Q2(per_person_local * D(fx_usd_per_local))

    if has_scaled_ui_amount:
        return {
            "symbol": symbol, "mint": mint, "currency": currency.upper(),
            "split_shares": shares, "per_person_local": str(per_person_local), "per_person_usd": str(per_person_usd),
            "payer_sends_ui": None, "fee_ui": None, "receiver_gets_ui": None, "solana_pay_uri": None,
            "verdict": "UNSUPPORTED_EXTENSION",
            "reasons": ["TOKEN2022_SCALED_UI_AMOUNT_NOT_PAYABLE_VIA_QR"],
        }

    px = D(token_price_usd)
    res = D(reserve_usd)
    scale = Decimal(10) ** decimals
    net_atomic = int(((per_person_usd / px) * scale).to_integral_value(rounding=ROUND_CEILING))
    fee_calc = compute_token2022_gross_up_atomic(net_atomic, int(transfer_fee_bps), max_fee_atomic)
    payer_ui = atomic_to_ui_str(fee_calc["gross_atomic"], decimals)
    fee_ui = atomic_to_ui_str(fee_calc["fee_atomic"], decimals)
    recv_ui = atomic_to_ui_str(fee_calc["net_received_atomic"], decimals)

    uri = None
    if is_valid_solana_address(recipient):
        uri = build_solana_pay_uri(
            recipient=recipient, amount_ui_str=payer_ui, mint=mint, is_native_sol=is_native_sol,
            label=label, message=f"SplitSafe {per_person_local} {currency.upper()} ({symbol})",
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
        verdict, reasons = "HIGH_RISK_REVIEW", high_risk + caution
    elif caution:
        verdict, reasons = "CAUTION_REVIEW", caution
    else:
        verdict, reasons = "READY_TO_REQUEST", ["ALL_DATA_DRIVEN_CHECKS_PASSED"]

    return {
        "symbol": symbol, "mint": mint, "currency": currency.upper(),
        "split_shares": shares, "per_person_local": str(per_person_local), "per_person_usd": str(per_person_usd),
        "payer_sends_ui": payer_ui, "fee_ui": fee_ui, "receiver_gets_ui": recv_ui,
        "solana_pay_uri": uri, "verdict": verdict, "reasons": reasons,
    }
