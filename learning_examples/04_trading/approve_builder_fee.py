"""
Shows the builder fee an account has approved for a builder, and approves one with --approve.
A builder code lets an app or bot operator earn a fee on the fills it sends for a user.
The approval must be signed by the main wallet, not an agent / API wallet.
Runs on testnet. The fee is in tenths of a basis point: 10 = 0.01%.
"""

import argparse
import os

from dotenv import load_dotenv
from eth_account import Account
from hyperliquid.exchange import Exchange
from hyperliquid.info import Info

load_dotenv()

BASE_URL = os.getenv("HYPERLIQUID_TESTNET_PUBLIC_BASE_URL") or "https://api.hyperliquid-testnet.xyz"
MAX_PERP_FEE = 100


def approved_fee(info: Info, user: str, builder: str) -> int:
    """Return the approved maximum fee in tenths of a basis point"""
    return info.post("/info", {"type": "maxBuilderFee", "user": user, "builder": builder})


def main() -> None:
    parser = argparse.ArgumentParser(description="Check or approve a builder fee on testnet")
    parser.add_argument("builder", help="Builder address (0x...)")
    parser.add_argument("fee", type=int, help="Fee in tenths of a basis point, 10 = 0.01%%")
    parser.add_argument("--approve", action="store_true", help="Sign and send the approval")
    args = parser.parse_args()

    if not 1 <= args.fee <= MAX_PERP_FEE:
        parser.error(f"fee must be from 1 to {MAX_PERP_FEE} (0.1%, the maximum on perps)")

    private_key = os.getenv("HYPERLIQUID_TESTNET_PRIVATE_KEY")
    if not private_key:
        print("Set HYPERLIQUID_TESTNET_PRIVATE_KEY in your .env file")
        return

    wallet = Account.from_key(private_key)
    builder = args.builder.lower()
    info = Info(BASE_URL, skip_ws=True)
    print(f"Approved now: {approved_fee(info, wallet.address, builder)} (tenths of a basis point)")

    if not args.approve:
        print("Nothing sent. Add --approve to approve the fee.")
        return

    max_fee_rate = f"{args.fee / 1000:.3f}%"
    result = Exchange(wallet, BASE_URL).approve_builder_fee(builder, max_fee_rate)
    print(f"Approval of {max_fee_rate}: {result}")
    print(f"Approved now: {approved_fee(info, wallet.address, builder)} (tenths of a basis point)")


if __name__ == "__main__":
    main()
