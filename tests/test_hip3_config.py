from pathlib import Path

import pytest
import yaml

from core.enhanced_config import EnhancedBotConfig
from run_bot import GridTradingBot

BASE_CONFIG = Path(__file__).resolve().parents[1] / "bots" / "btc_conservative.yaml"
MASTER = "0x" + "11" * 20


def engine_exchange_config(tmp_path, symbol="BTC", **exchange):
    data = yaml.safe_load(BASE_CONFIG.read_text())
    data["exchange"].update(exchange)
    data["grid"]["symbol"] = symbol
    path = tmp_path / "bot.yaml"
    path.write_text(yaml.safe_dump(data))
    bot = GridTradingBot(str(path))
    bot.config = EnhancedBotConfig.from_yaml(path)
    return bot._convert_config()["exchange"]


def test_account_address_reaches_the_engine(tmp_path):
    config = engine_exchange_config(tmp_path, account_address=MASTER)
    assert config["account_address"] == MASTER


@pytest.mark.parametrize(
    "symbol, exchange, expected",
    [
        ("BTC", {}, None),
        ("xyz:NVDA", {"dex": "xyz"}, "xyz"),
        ("xyz:NVDA", {}, "xyz"),
    ],
)
def test_dex_reaches_the_engine(tmp_path, symbol, exchange, expected):
    assert engine_exchange_config(tmp_path, symbol, **exchange)["dex"] == expected


@pytest.mark.parametrize("symbol, dex", [("xyz:NVDA", "flx"), ("NVDA", "xyz")])
def test_dex_that_does_not_match_the_symbol_is_rejected(tmp_path, symbol, dex):
    with pytest.raises(ValueError, match=f"{dex}.*{symbol}"):
        engine_exchange_config(tmp_path, symbol, dex=dex)
