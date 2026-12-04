import json, os
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional
import httpx
from dotenv import load_dotenv

from splitsafe.engine import evaluate_payment_request

load_dotenv()
CG_BASE = "https://pro-api.coingecko.com/api/v3"
CG_KEY = os.environ["COINGECKO_API_KEY"]
SOLANA_RPC = os.getenv("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")
TOKEN_2022_PROG = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"

CORE_TOKENS = [
    {"symbol": "USDC", "name": "USD Coin", "mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "is_native_sol": False},
    {"symbol": "SOL", "name": "Solana", "mint": "So11111111111111111111111111111111111111112", "is_native_sol": True},
    {"symbol": "JUP", "name": "Jupiter", "mint": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN", "is_native_sol": False},
    {"symbol": "BONK", "name": "Bonk", "mint": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", "is_native_sol": False},
    {"symbol": "SPYx", "name": "SP500 xStock", "mint": "XsoCS1TfEyfFhfvj8EtZ528L3CaKBDBRqRapnBbDF2W", "is_native_sol": False},
]


def inspect_mint_rpc(client: httpx.Client, mint: str, current_epoch: int) -> Dict[str, Any]:
    res = client.post(SOLANA_RPC, json={
        "jsonrpc": "2.0", "id": 1, "method": "getAccountInfo",
        "params": [mint, {"encoding": "jsonParsed"}]
    }).json().get("result") or {}
    ctx_slot = (res.get("context") or {}).get("slot")
    val = res.get("value") or {}
    owner = val.get("owner") or ""
    info = ((val.get("data") or {}).get("parsed") or {}).get("info") or {}
    exts = info.get("extensions") or []

    fee_bps, max_fee_atomic = 0, None
    paused, def_frozen, scaled_ui = False, False, False
    for ext in exts:
        name = ext.get("extension")
        st = ext.get("state") or {}
        if name == "transferFeeConfig":
            newer = st.get("newerTransferFee") or {}
            older = st.get("olderTransferFee") or {}
            active = newer if int(newer.get("epoch") or 0) <= current_epoch else older
            fee_bps = int(active.get("transferFeeBasisPoints") or 0)
            if active.get("maximumFee") is not None:
                max_fee_atomic = int(active["maximumFee"])
        elif name == "scaledUiAmountConfig":
            scaled_ui = True
        elif name == "pausableConfig":
            paused = bool(st.get("paused"))
        elif name == "defaultAccountState" and str(st.get("accountState", "")).lower() == "frozen":
            def_frozen = True

    return {
        "context_slot": ctx_slot,
        "owner": owner,
        "is_token_2022": owner == TOKEN_2022_PROG,
        "decimals": int(info["decimals"]) if info.get("decimals") is not None else None,
        "has_scaled_ui_amount": scaled_ui,
        "freeze_authority": bool(info.get("freezeAuthority")),
        "transfer_fee_bps": fee_bps,
        "max_fee_atomic": max_fee_atomic,
        "onchain_paused": paused,
        "default_account_frozen": def_frozen,
        "extension_names": [e.get("extension") for e in exts if e.get("extension")],
    }


def collect_snapshot() -> Dict[str, Any]:
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    hdrs = {"x-cg-pro-api-key": CG_KEY, "Accept": "application/json"}

    with httpx.Client(timeout=20, headers=hdrs) as cg, httpx.Client(timeout=20) as rpc:
        ep_info = rpc.post(SOLANA_RPC, json={"jsonrpc": "2.0", "id": 1, "method": "getEpochInfo"}).json().get("result") or {}
        current_epoch = int(ep_info.get("epoch") or 0)

        # 1. CoinGecko /simple/price reference conversion rates (USD, INR, EUR, GBP)
        sp = cg.get(f"{CG_BASE}/simple/price", params={"ids": "usd-coin,solana", "vs_currencies": "usd,inr,eur,gbp"}).json()
        usdc_fx = sp.get("usd-coin") or {}
        fx_usd_per_local = {
            "USD": 1.0,
            "INR": round(float(usdc_fx["usd"]) / float(usdc_fx["inr"]), 6) if (usdc_fx.get("usd") and usdc_fx.get("inr")) else None,
            "EUR": round(float(usdc_fx["usd"]) / float(usdc_fx["eur"]), 6) if (usdc_fx.get("usd") and usdc_fx.get("eur")) else None,
            "GBP": round(float(usdc_fx["usd"]) / float(usdc_fx["gbp"]), 6) if (usdc_fx.get("usd") and usdc_fx.get("gbp")) else None,
        }

        # Discover 1 real thin long-tail Solana token via Megafilter for live HIGH_RISK_REVIEW demo
        tokens = list(CORE_TOKENS)
        try:
            mf = cg.get(f"{CG_BASE}/onchain/pools/megafilter", params={
                "networks": "solana", "reserve_in_usd_min": 500, "reserve_in_usd_max": 7000, "page": 1
            }).json()
            for pool in (mf.get("data") or [])[:5]:
                rel = ((pool.get("relationships") or {}).get("base_token") or {}).get("data") or {}
                tid = rel.get("id", "")
                if tid.startswith("solana_"):
                    thin_mint = tid.replace("solana_", "")
                    if all(t["mint"] != thin_mint for t in tokens):
                        nm = (pool.get("attributes") or {}).get("name", "THIN/SOL").split("/")[0].strip()
                        tokens.append({"symbol": nm[:12], "name": f"{nm} (Thin Long-Tail)", "mint": thin_mint, "is_native_sol": False})
                        break
        except Exception:
            pass

        # 2. CoinGecko /onchain/networks/solana/tokens/multi/{addresses}?include=top_pools
        mints_csv = ",".join(t["mint"] for t in tokens)
        multi = cg.get(f"{CG_BASE}/onchain/networks/solana/tokens/multi/{mints_csv}", params={"include": "top_pools"}).json()
        multi_map = {}
        pool_chg_map = {}
        for inc in (multi.get("included") or []):
            pid = inc.get("id")
            chg = ((inc.get("attributes") or {}).get("price_change_percentage") or {}).get("h24")
            if pid and chg is not None:
                pool_chg_map[pid] = float(chg)
        for item in (multi.get("data") or []):
            attrs = item.get("attributes") or {}
            addr = attrs.get("address")
            top_pools = ((item.get("relationships") or {}).get("top_pools") or {}).get("data") or []
            p24 = None
            for tp in top_pools:
                if tp.get("id") in pool_chg_map:
                    p24 = pool_chg_map[tp["id"]]
                    break
            multi_map[addr] = {
                "price_usd": float(attrs["price_usd"]) if attrs.get("price_usd") else None,
                "reserve_usd": float(attrs["total_reserve_in_usd"]) if attrs.get("total_reserve_in_usd") else None,
                "volume_24h_usd": float((attrs.get("volume_usd") or {}).get("h24") or 0),
                "price_change_24h_pct": p24,
            }

        rpc_slot = None
        enriched = []
        for t in tokens:
            mint = t["mint"]
            mdata = multi_map.get(mint) or {}
            # 3. CoinGecko Analyst+ /top_holders
            top1, top10 = None, None
            try:
                th = cg.get(f"{CG_BASE}/onchain/networks/solana/tokens/{mint}/top_holders").json()
                hs = ((th.get("data") or {}).get("attributes") or {}).get("holders") or []
                if hs:
                    pcts = [float(h.get("percentage") or 0) for h in hs]
                    top1 = round(pcts[0], 2)
                    top10 = round(sum(pcts[:10]), 2)
            except Exception:
                pass

            # 4. CoinGecko Analyst+ /holders_chart?days=7 (compute 7d % change in Python)
            h7d_pct, h_latest = None, None
            try:
                hc = cg.get(f"{CG_BASE}/onchain/networks/solana/tokens/{mint}/holders_chart", params={"days": 7}).json()
                pts = ((hc.get("data") or {}).get("attributes") or {}).get("token_holders_list") or []
                if len(pts) >= 2 and pts[0][1] and pts[0][1] > 0:
                    start_h, end_h = Decimal(str(pts[0][1])), Decimal(str(pts[-1][1]))
                    h_latest = int(end_h)
                    h7d_pct = float(((end_h - start_h) / start_h * Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
            except Exception:
                pass

            rpc_info = inspect_mint_rpc(rpc, mint, current_epoch)
            rpc_slot = rpc_info.get("context_slot") or rpc_slot

            # Precompute default $120 / 3-person ($40/person) payment evaluation
            eval_res = evaluate_payment_request(
                symbol=t["symbol"],
                mint=mint,
                is_native_sol=t["is_native_sol"],
                decimals=rpc_info["decimals"],
                bill_total_local=120.0,
                currency="USD",
                fx_usd_per_local=1.0,
                split_count=3,
                token_price_usd=mdata.get("price_usd"),
                reserve_usd=mdata.get("reserve_usd"),
                price_change_24h_pct=mdata.get("price_change_24h_pct"),
                top1_holder_pct=top1,
                top10_holder_pct=top10,
                holders_7d_change_pct=h7d_pct,
                is_token_2022=rpc_info["is_token_2022"],
                transfer_fee_bps=rpc_info["transfer_fee_bps"],
                has_scaled_ui_amount=rpc_info["has_scaled_ui_amount"],
                max_fee_atomic=rpc_info["max_fee_atomic"],
                onchain_paused=rpc_info["onchain_paused"],
                default_account_frozen=rpc_info["default_account_frozen"],
            )

            enriched.append({
                **t,
                "price_usd": mdata.get("price_usd"),
                "reserve_usd": mdata.get("reserve_usd"),
                "volume_24h_usd": mdata.get("volume_24h_usd"),
                "price_change_24h_pct": mdata.get("price_change_24h_pct"),
                "top1_holder_pct": top1,
                "top10_holder_pct": top10,
                "holders_latest": h_latest,
                "holders_7d_change_pct": h7d_pct,
                "rpc": rpc_info,
                "default_eval": eval_res,
            })

    snap = {
        "project": "SplitSafe",
        "version": "1.1.0",
        "captured_at_iso": now_iso,
        "solana_epoch": current_epoch,
        "rpc_slot": rpc_slot,
        "fx_usd_per_local": fx_usd_per_local,
        "tokens": enriched,
    }
    Path("docs").mkdir(exist_ok=True)
    Path("docs/snapshot.json").write_text(json.dumps(snap, indent=2))
    return snap


if __name__ == "__main__":
    s = collect_snapshot()
    print(f"Captured RPC slot {s['rpc_slot']} (Epoch {s['solana_epoch']}) at {s['captured_at_iso']}")
    print("FX USD/local:", s["fx_usd_per_local"])
    for t in s["tokens"]:
        r = t["default_eval"]
        print(f"  {t['symbol']:10s} | px=${t['price_usd']} | res=${t['reserve_usd']} | top1={t['top1_holder_pct']}% | 7dH={t['holders_7d_change_pct']}% | sends={r['payer_sends_ui']} | {r['verdict']} | {r['reasons']}")
