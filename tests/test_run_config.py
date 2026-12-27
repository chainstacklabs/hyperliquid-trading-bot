from pathlib import Path

import yaml

from core.enhanced_config import EnhancedBotConfig
from core.risk_manager import RiskManager
from run_bot import GridTradingBot
from strategies import create_strategy
from interfaces.strategy import MarketData

BASE_CONFIG = Path(__file__).resolve().parents[1] / "bots" / "btc_conservative.yaml"


def engine_config(tmp_path, price_range=None, risk_management=None):
    data = yaml.safe_load(BASE_CONFIG.read_text())
    data["grid"]["price_range"].update(price_range or {})
    data["risk_management"].update(risk_management or {})
    path = tmp_path / "bot.yaml"
    path.write_text(yaml.safe_dump(data))
    bot = GridTradingBot(str(path))
    bot.config = EnhancedBotConfig.from_yaml(path)
    return bot._convert_config()


def grid_prices(config, price):
    strategy = create_strategy("basic_grid", config["strategy"])
    strategy.start()
    market = MarketData(asset="BTC", price=price, volume_24h=0, timestamp=0)
    return [signal.price for signal in strategy.generate_signals(market, [], 0)]


def rule_settings(config):
    return {rule.name: rule.config for rule in RiskManager(config).rules}


def test_manual_range_sets_the_grid_bounds(tmp_path):
    manual = {"mode": "manual", "manual": {"min": 80_000.0, "max": 130_000.0}}
    prices = grid_prices(engine_config(tmp_path, price_range=manual), 100_000)
    assert (round(min(prices)), round(max(prices))) == (80_000, 130_000)


def test_auto_range_ignores_the_manual_bounds(tmp_path):
    auto = {"mode": "auto", "manual": {"min": 80_000.0, "max": 130_000.0}}
    prices = grid_prices(engine_config(tmp_path, price_range=auto), 100_000)
    assert (round(min(prices)), round(max(prices))) == (95_000, 105_000)


def test_risk_limits_reach_the_risk_manager(tmp_path):
    risk = {
        "stop_loss_enabled": True,
        "stop_loss_pct": 7.0,
        "take_profit_enabled": True,
        "take_profit_pct": 33.0,
        "max_drawdown_pct": 11.0,
        "max_position_size_pct": 44.0,
    }
    rules = rule_settings(engine_config(tmp_path, risk_management=risk))
    assert rules["stop_loss"]["loss_pct"] == 7.0
    assert rules["take_profit"]["profit_pct"] == 33.0
    assert rules["max_drawdown"]["max_drawdown_pct"] == 11.0
    assert rules["max_position_size"]["max_position_size_pct"] == 44.0


def test_grouped_mode_reaches_the_engine(tmp_path):
    risk = {"stop_loss_enabled": True, "tpsl_mode": "grouped"}
    config = engine_config(tmp_path, risk_management=risk)
    assert config["risk_management"]["tpsl_mode"] == "grouped"
    assert "stop_loss" not in rule_settings(config)
