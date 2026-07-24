"""脚手架冒烟测试：验证包可导入、配置可加载、路由可用。"""
from __future__ import annotations

from hermes_feishu import __version__
from hermes_feishu.config import AgentRoute, Settings
from hermes_feishu.router import Router


def test_version_string():
    assert isinstance(__version__, str) and __version__


def test_settings_defaults():
    settings = Settings()
    assert settings.multica_bin == "multica"
    assert settings.log_level == "INFO"
    assert settings.state_dir == "./state"
    assert settings.feishu_app_id == ""
    assert settings.feishu_app_secret == ""


def test_agent_route_model():
    route = AgentRoute(feishu_app_id="cli_x", multica_agent_id="agent-1")
    assert route.feishu_app_id == "cli_x"
    assert route.multica_agent_id == "agent-1"


def test_router_resolve():
    routes = [
        AgentRoute(feishu_app_id="cli_a", multica_agent_id="agent-a"),
        AgentRoute(feishu_app_id="cli_b", multica_agent_id="agent-b"),
    ]
    router = Router(routes)
    assert len(router) == 2
    assert router.resolve("cli_a") == "agent-a"
    assert router.resolve("cli_b") == "agent-b"
    assert router.resolve("cli_unknown") is None


def test_settings_load_routes_from_yaml():
    settings = Settings()
    routes = settings.load_routes()
    assert len(routes) == 1
    assert routes[0].feishu_app_id == "cli_xxxxxxxxxxxxxxxx"
    assert routes[0].multica_agent_id == "00000000-0000-0000-0000-000000000000"
