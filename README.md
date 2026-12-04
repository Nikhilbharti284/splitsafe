# SplitSafe — Everyday Solana Pay Bill-Split & Token-2022 Payment Guard

**SplitSafe** is a zero-key consumer web app that lets everyday Solana users split bills in `USD / INR / EUR / GBP`, preview **exactly what the payer sends, what Token-2022 transfer fee is deducted, and what the receiver gets net**, check live CoinGecko Analyst+ holder/liquidity signals, and generate a scannable **Solana Pay v1 QR code**.

- **Live Zero-Key Consumer App:** https://nikhilbharti284.github.io/splitsafe/
- **Hackathon Track:** Consumer Apps (CoinGecko API × Superteam *Long Tail* Solana Hackathon, Dec 2026)

## How CoinGecko API Is Used
SplitSafe integrates 4 live CoinGecko Analyst+ API endpoints (`src/splitsafe/collector.py`):
1. **`GET /simple/price`** — Live reference conversions across `USD`, `INR`, `EUR`, and `GBP`.
2. **`GET /onchain/networks/solana/tokens/multi/{addresses}?include=top_pools`** — Live USD price, reported pool reserves, 24h volume, and top-pool 24h price change across 6 Solana tokens (including a live thin long-tail discovery via `/onchain/pools/megafilter`).
3. **`GET /onchain/networks/solana/tokens/{address}/top_holders` (Analyst+ Exclusive)** — Derives Top-1 and Top-10 holder concentration shares (transparently noting inclusion of LPs, treasuries, and custodians).
4. **`GET /onchain/networks/solana/tokens/{address}/holders_chart?days=7` (Analyst+ Exclusive)** — Computes 7-day holder count % change in Python `Decimal`.

## How Solana Is Used
- **Solana Mainnet RPC (`getEpochInfo` + `getAccountInfo` `jsonParsed`):** Verifies every mint's token program (`SPL` vs `Token-2022`), exact `decimals`, epoch-aware `transferFeeConfig` (`transferFeeBasisPoints` AND `maximumFee` atomic cap), `pausableConfig`, and `defaultAccountState`, with clickable Solscan mint proofs.
- **Exact `spl-token-2022-interface` Integer Gross-Up:** Computes `min(ceil(N * 10000 / (10000 - bps)), N + max_fee_atomic)` so capped fees are never overcharged.
- **Solana Pay v1 Specification + Solflare/Phantom Connect:** Generates spec-compliant `solana:<recipient>?amount=...` transfer-request URIs (omitting `spl-token` for native SOL) rendered as scannable QR codes, with 1-click Solflare/Phantom wallet connect.

## Quickstart
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # add COINGECKO_API_KEY
PYTHONPATH=src pytest -v
PYTHONPATH=src python3 -m splitsafe.collector
```

## Screenshots
### Split Bill & Scannable Solana Pay QR
![SplitSafe Solana Pay QR & Bill Split](docs/screenshots/01-split-qr.png)

### Live Token Safety Directory
![Live CoinGecko Analyst+ Token Safety Directory](docs/screenshots/02-token-directory.png)

## Data Attribution
Market and onchain holder data powered by [CoinGecko API](https://www.coingecko.com/en/api) and Solana Mainnet RPC.
