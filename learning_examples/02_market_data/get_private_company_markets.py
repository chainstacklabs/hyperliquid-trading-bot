"""
Lists trade.xyz perps on private companies such as OpenAI and Stripe, on mainnet.
Shows implied valuation, move since the first trade, spread, and order book depth.
Needs no key, account, or .env file. Uses the official Hyperliquid public API,
because Chainstack nodes do not serve these requests.
"""

import asyncio
import os
import time

from dotenv import load_dotenv
import httpx

load_dotenv()

BASE_URL = os.getenv("HYPERLIQUID_PUBLIC_BASE_URL") or "https://api.hyperliquid.xyz"
DEX = "xyz"
CATEGORY = "preipo"
UNIT = "billions of USD"
DEPTH_BAND = 0.01


async def ask(client: httpx.AsyncClient, **payload):
    response = await client.post(f"{BASE_URL}/info", json=payload)
    response.raise_for_status()
    return response.json()


async def get_market(client: httpx.AsyncClient, coin: str, ctx: dict) -> dict | None:
    """Return one market's numbers, or None if its price is not a valuation"""
    about = await ask(client, type="perpAnnotation", coin=coin)
    if UNIT not in about["description"]:
        return None

    candle_request = {
        "coin": coin,
        "interval": "1d",
        "startTime": 0,
        "endTime": int(time.time() * 1000),
    }
    candles = await ask(client, type="candleSnapshot", req=candle_request)
    bids, asks = (await ask(client, type="l2Book", coin=coin))["levels"]
    price = float(ctx["markPx"])

    spread, depth = None, (0.0, 0.0)
    if bids and asks:
        bid, ask_price = float(bids[0]["px"]), float(asks[0]["px"])
        mid = (bid + ask_price) / 2
        spread = (ask_price - bid) / mid
        depth = tuple(
            sum(
                float(level["px"]) * float(level["sz"])
                for level in side
                if abs(float(level["px"]) / mid - 1) <= DEPTH_BAND
            )
            for side in (bids, asks)
        )

    return {
        "coin": coin,
        "valuation": price,
        "move": price / float(candles[0]["o"]) - 1 if candles else None,
        "spread": spread,
        "depth": depth,
        "open_interest": float(ctx["openInterest"]) * price,
        "volume": float(ctx["dayNtlVlm"]),
    }


def percent(value: float | None, spec: str) -> str:
    return "-" if value is None else format(value, spec)


async def main() -> None:
    async with httpx.AsyncClient(timeout=20) as client:
        (meta, contexts), categories = await asyncio.gather(
            ask(client, type="metaAndAssetCtxs", dex=DEX),
            ask(client, type="perpCategories"),
        )
        categories = dict(categories)
        listed = list(zip(meta["universe"], contexts))
        markets = await asyncio.gather(
            *(
                get_market(client, asset["name"], ctx)
                for asset, ctx in listed
                if categories.get(asset["name"]) == CATEGORY
                and not asset.get("isDelisted")
            )
        )

    print("Private-company perps on trade.xyz (Hyperliquid mainnet)\n")
    print(
        f"{'Market':<14}{'Valuation':>11}{'Since start':>13}{'Spread':>9}"
        f"{'Bids / asks within 1%':>25}{'Open interest':>15}{'24h volume':>13}"
    )
    for m in sorted(filter(None, markets), key=lambda m: -m["valuation"]):
        depth = " / ".join(f"${side:,.0f}" for side in m["depth"])
        print(
            f"{m['coin']:<14}{f'${m['valuation']:,.1f}B':>11}"
            f"{percent(m['move'], '+.1%'):>13}{percent(m['spread'], '.2%'):>9}"
            f"{depth:>25}{f'${m['open_interest']:,.0f}':>15}{f'${m['volume']:,.0f}':>13}"
        )

    closed = [
        asset["name"].removeprefix(f"{DEX}:")
        for asset, _ in listed
        if asset.get("isDelisted") and asset["name"] not in categories
    ]
    print(f"\nListed but closed, with no category yet: {', '.join(closed) or 'none'}")
    print(
        "\nThe price is the implied valuation. A perp gives you no shares, and there is"
        "\nno public share price behind it. Thin books mean large orders move the price."
    )


if __name__ == "__main__":
    asyncio.run(main())
