"""
Lists trade.xyz perps on private companies such as OpenAI and Stripe, on mainnet.
Shows implied valuation, move since the first trade, spread, and order book depth.
Needs no key, account, or .env file. Uses the official Hyperliquid public API:
Chainstack nodes serve perpDexs, perpCategories and perpAnnotation, but not
metaAndAssetCtxs, l2Book, or candleSnapshot.
"""

import asyncio
import os
import time

from dotenv import load_dotenv
import httpx

load_dotenv()

BASE_URL = os.getenv("HYPERLIQUID_PUBLIC_BASE_URL") or "https://api.hyperliquid.xyz"
DEX = "xyz"
FUNDING_MULTIPLIER = 0.005
UNIT = "billions of USD"
DEPTH_BAND = 0.01
BOOK_LEVELS = 20


async def ask(client: httpx.AsyncClient, **payload):
    response = await client.post(f"{BASE_URL}/info", json=payload)
    response.raise_for_status()
    return response.json()


def candidates(universe: list, multipliers: list) -> set:
    """Return the open markets that share the private-company funding multiplier"""
    multipliers = dict(multipliers)
    return {
        asset["name"]
        for asset in universe
        if float(multipliers.get(asset["name"], 1)) == FUNDING_MULTIPLIER
        and not asset.get("isDelisted")
    }


def is_valuation(about: dict | None) -> bool:
    """Keep new markets, which have no description yet, and drop prices per share"""
    return about is None or UNIT in about["description"]


def book_summary(bids: list, asks: list) -> tuple:
    """Return the spread and each side's depth within the band, or None without a mid price"""
    if not bids or not asks:
        return None, None
    bid, ask_price = float(bids[0]["px"]), float(asks[0]["px"])
    mid = (bid + ask_price) / 2

    def within(level: dict) -> bool:
        return abs(float(level["px"]) / mid - 1) <= DEPTH_BAND

    depth = tuple(
        (
            sum(float(level["px"]) * float(level["sz"]) for level in side if within(level)),
            len(side) >= BOOK_LEVELS and within(side[-1]),
        )
        for side in (bids, asks)
    )
    return (ask_price - bid) / mid, depth


def depth_text(depth: tuple | None) -> str:
    """Format both sides, with a plus sign where the snapshot ends inside the band"""
    if depth is None:
        return "-"
    return " / ".join(f"${usd:,.0f}{'+' if cut else ''}" for usd, cut in depth)


async def get_market(client: httpx.AsyncClient, coin: str, ctx: dict) -> dict | None:
    """Return one market's numbers, or None if its price is not a valuation"""
    about = await ask(client, type="perpAnnotation", coin=coin)
    if not is_valuation(about):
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

    spread, depth = book_summary(bids, asks)

    return {
        "coin": coin if about else f"{coin} *",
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
        (meta, contexts), dexes, categories = await asyncio.gather(
            ask(client, type="metaAndAssetCtxs", dex=DEX),
            ask(client, type="perpDexs"),
            ask(client, type="perpCategories"),
        )
        dex = next(d for d in dexes if d and d["name"] == DEX)
        private = candidates(meta["universe"], dex["assetToFundingMultiplier"])
        listed = list(zip(meta["universe"], contexts))
        markets = await asyncio.gather(
            *(
                get_market(client, asset["name"], ctx)
                for asset, ctx in listed
                if asset["name"] in private
            )
        )

    print("Private-company perps on trade.xyz (Hyperliquid mainnet)\n")
    print(
        f"{'Market':<16}{'Valuation':>11}{'Since start':>13}{'Spread':>9}"
        f"{'Bids / asks within 1%':>25}{'Open interest':>15}{'24h volume':>13}"
    )
    for m in sorted(filter(None, markets), key=lambda m: -m["valuation"]):
        print(
            f"{m['coin']:<16}{f'${m['valuation']:,.1f}B':>11}"
            f"{percent(m['move'], '+.1%'):>13}{percent(m['spread'], '.2%'):>9}"
            f"{depth_text(m['depth']):>25}{f'${m['open_interest']:,.0f}':>15}{f'${m['volume']:,.0f}':>13}"
        )

    categories = dict(categories)
    closed = [
        asset["name"].removeprefix(f"{DEX}:")
        for asset, _ in listed
        if asset.get("isDelisted") and asset["name"] not in categories
    ]
    print(f"\nListed but closed, with no category yet: {', '.join(closed) or 'none'}")
    if any(m and m["coin"].endswith("*") for m in markets):
        print("\n* New market that trade.xyz has not described yet: check it before you trade")
    print(
        f"\nDepth comes from the top {BOOK_LEVELS} price levels per side. A plus sign means the"
        "\nlevels ended inside the 1% band, so the real depth is higher."
        "\n\nThe price is the implied valuation. A perp gives you no shares, and there is"
        "\nno public share price behind it. Thin books mean large orders move the price."
    )


if __name__ == "__main__":
    asyncio.run(main())
