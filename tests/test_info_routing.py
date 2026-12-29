from types import SimpleNamespace

import pytest

from core.endpoint_router import HyperliquidEndpointRouter
from exchanges.hyperliquid.routing_info import RoutingInfoClient

PUBLIC_ONLY = ["all_mids", "l2_snapshot", "candles_snapshot", "meta_and_asset_ctxs", "user_fills"]
SERVED = ["meta", "spot_meta", "open_orders", "perp_dexs", "spot_user_state"]


def routed_client(monkeypatch, testnet):
    prefix = "HYPERLIQUID_TESTNET_" if testnet else "HYPERLIQUID_"
    monkeypatch.setenv(f"{prefix}CHAINSTACK_INFO_URL", "https://chainstack.example/info")
    monkeypatch.setenv(f"{prefix}PUBLIC_INFO_URL", "https://public.example/info")
    primary, fallback, unsupported = HyperliquidEndpointRouter(testnet).get_info_routing()
    assert (primary.provider.value, fallback.provider.value) == ("chainstack", "public")
    names = PUBLIC_ONLY + SERVED + ["user_state"]
    clients = [SimpleNamespace(**{name: provider for name in names}) for provider in ("chainstack", "public")]
    return RoutingInfoClient(*clients, unsupported)


@pytest.mark.parametrize("testnet", [True, False])
def test_requests_chainstack_does_not_serve_go_to_the_public_api(monkeypatch, testnet):
    client = routed_client(monkeypatch, testnet)
    assert {name: getattr(client, name) for name in PUBLIC_ONLY} == dict.fromkeys(PUBLIC_ONLY, "public")


@pytest.mark.parametrize("testnet", [True, False])
def test_requests_chainstack_serves_stay_on_chainstack(monkeypatch, testnet):
    client = routed_client(monkeypatch, testnet)
    assert {name: getattr(client, name) for name in SERVED} == dict.fromkeys(SERVED, "chainstack")


def test_account_state_stays_on_chainstack_on_mainnet(monkeypatch):
    assert routed_client(monkeypatch, testnet=False).user_state == "chainstack"
