from pathlib import Path

import yaml

from core.enhanced_config import EnhancedBotConfig
from core.risk_manager import RiskManager
from interfaces.strategy import MarketData
from run_bot import GridTradingBot
from strategies import create_strategy

BASE_CONFIG = Path(__file__).resolve().parents[1] / "bots" / "btc_conservative.yaml"
MASTER = "0x" + "11" * 20


def engine_config(tmp_path, **sections):
    data = yaml.safe_load(BASE_CONFIG.read_text())
    for section, values in sections.items():
        data[section].update(values)
    path = tmp_path / "bot.yaml"
    path.write_text(yaml.safe_dump(data))
    bot = GridTradingBot(str(path))
    bot.config = EnhancedBotConfig.from_yaml(path)
    return bot._convert_config()


def test_dex_and_account_address_reach_the_engine(tmp_path):
    config = engine_config(
        tmp_path, grid={"symbol": "xyz:NVDA"}, exchange={"account_address": MASTER}
    )
    assert config["exchange"]["dex"] == "xyz"
    assert config["exchange"]["account_address"] == MASTER


def test_manual_range_sets_the_grid_bounds(tmp_path):
    manual = {"mode": "manual", "manual": {"min": 80_000.0, "max": 130_000.0}}
    config = engine_config(tmp_path, grid={"price_range": manual})
    strategy = create_strategy("basic_grid", config["strategy"])
    strategy.start()
    market = MarketData(asset="BTC", price=100_000, volume_24h=0, timestamp=0)
    prices = [signal.price for signal in strategy.generate_signals(market, [], 0)]
    assert (round(min(prices)), round(max(prices))) == (80_000, 130_000)


def test_risk_settings_reach_the_risk_manager(tmp_path):
    risk = {"stop_loss_enabled": True, "stop_loss_pct": 7.0, "max_drawdown_pct": 11.0}
    config = engine_config(tmp_path, risk_management=risk)
    rules = {rule.name: rule.config for rule in RiskManager(config).rules}
    assert rules["stop_loss"]["loss_pct"] == 7.0
    assert rules["max_drawdown"]["max_drawdown_pct"] == 11.0
