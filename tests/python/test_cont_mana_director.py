"""Director UX and scope regression tests; no credentials or live services."""
from _paths import SERVER
import ast
import asyncio
import json
import importlib
import re
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest
import chatbot_scope as scope
import chatbot_store
import cont_mana_director_bot as director
import mcp_hub
import mcp_client


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    # The required legacy script leaves its discovery fake installed at collection.
    if mcp_hub.discover_all.__module__ != "mcp_hub":
        importlib.reload(mcp_hub)
    monkeypatch.setattr(director.config, "STATE_DIR", tmp_path)
    monkeypatch.setenv("CONT_MANA_DIRECTOR_TELEGRAM_USER_IDS", "101,202")
    monkeypatch.delenv("CONT_MANA_MCP_URL", raising=False)
    monkeypatch.setenv("CONT_MANA_MCP_TOKEN", "fake-mcp")
    monkeypatch.setenv("CONT_MANA_DIRECTOR_TELEGRAM_BOT_TOKEN", "fake-dedicated")
    monkeypatch.setattr(director.config, "read_settings", lambda: {})
    monkeypatch.setattr(scope, "_tokens", {})


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("commands", [director.COMMANDS, director.OWNER_MENU_COMMANDS])
def test_director_command_objects(commands):
    assert isinstance(commands, list) and commands
    for command in commands:
        assert isinstance(command, dict)
        assert set(command) == {"command", "description"}
        assert re.fullmatch(r"[a-z0-9_]{1,32}", command["command"])
        assert isinstance(command["description"], str)
        assert 3 <= len(command["description"]) <= 256
    assert len({c["command"] for c in commands}) == len(commands)
    reports = ["menu", "briefing", "cashflow", "debts", "stock", "shipping", "expiring", "kpi", "settings"]
    assert [c["command"] for c in director.OWNER_MENU_COMMANDS] == reports + ["cm"]
    assert [c["command"] for c in director.COMMANDS] == ["start"] + reports + ["reset"]


@pytest.mark.parametrize("chat_id", ["5968416708", ""])
def test_shared_per_chat_command_menus(chat_id, monkeypatch):
    from telegram_bot import TelegramBot
    monkeypatch.setenv("CONT_MANA_DIRECTOR_TELEGRAM_USER_IDS", "999,5968416708")
    bot = TelegramBot("fake", chat_id, AsyncMock(), director_shared=True)
    client = SimpleNamespace(post=AsyncMock(return_value=Mock(json=lambda: {"ok": True})))
    run(bot._day_menu_lenh(client))
    payloads = [call.kwargs["json"] for call in client.post.await_args_list]
    assert all(call.args[0] == bot._url("setMyCommands") for call in client.post.await_args_list)
    assert payloads[:3] == [
        {"commands": bot.commands},
        {"commands": bot.commands, "scope": {"type": "all_private_chats"}},
        {"commands": bot.commands, "scope": {"type": "all_group_chats"}},
    ]
    assert [p["scope"]["chat_id"] for p in payloads[3:]] == [5968416708, 999]
    owner_menu, director_menu = [p["commands"] for p in payloads[3:]]
    if chat_id:
        names = {c["command"] for c in director.OWNER_MENU_COMMANDS}
        assert owner_menu == director.OWNER_MENU_COMMANDS + [
            c for c in bot.commands if isinstance(c, dict) and c.get("command") not in names]
        assert len({c["command"] for c in owner_menu}) == len(owner_menu)
    else:
        assert owner_menu == director.COMMANDS
    assert director_menu == director.COMMANDS
    assert not {"brain", "status", "cli"} & {c["command"] for c in director_menu}
    assert bot.loi_menu_lenh == ""


@pytest.mark.parametrize("failure,reason", [
    ({"ok": False, "description": "rejected"}, "rejected"),
    (None, "HTTP 503"),
    (RuntimeError("offline"), "RuntimeError: offline"),
])
def test_shared_per_chat_command_errors(failure, reason, monkeypatch):
    from telegram_bot import TelegramBot
    monkeypatch.setenv("CONT_MANA_DIRECTOR_TELEGRAM_USER_IDS", "101,202")
    bot = TelegramBot("fake", "101", AsyncMock(), director_shared=True)
    success = Mock(json=lambda: {"ok": True})
    failed = failure if isinstance(failure, Exception) else Mock(json=lambda: failure, status_code=503)
    client = SimpleNamespace(post=AsyncMock(side_effect=[success, success, success, failed, success]))
    run(bot._day_menu_lenh(client))
    assert f"chat:101: {reason}" in bot.loi_menu_lenh
    assert client.post.await_count == 5


def test_command_menus_without_director_sharing(monkeypatch):
    from telegram_bot import TelegramBot
    monkeypatch.setattr(director, "whitelist", Mock(side_effect=AssertionError("must not inspect director")))
    bot = TelegramBot("fake", "101", AsyncMock())
    client = SimpleNamespace(post=AsyncMock(return_value=Mock(json=lambda: {"ok": True})))
    run(bot._day_menu_lenh(client))
    assert client.post.await_count == 3
    assert bot.loi_menu_lenh == ""


def test_store_scope_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(chatbot_store, "STORE_PATH", tmp_path / "bots.json")
    bid, err = chatbot_store.create_bot({"name": "Director", "agent_slug": "exec", "brain": "test",
                                       "token": "1:fake", "allowed_mcp_ids": [" cont-mana-exec ", "", 3]})
    assert not err
    assert chatbot_store.get_bot(bid)["allowed_mcp_ids"] == ["cont-mana-exec"]
    assert chatbot_store.update_bot(bid, {"allowed_mcp_ids": ["other", "other"]})[0]
    assert chatbot_store.get_bot(bid)["allowed_mcp_ids"] == ["other"]
    assert chatbot_store.update_bot(bid, {"allowed_mcp_ids": None})[0]
    assert chatbot_store.get_bot(bid)["allowed_mcp_ids"] is None


@pytest.fixture
def catalog(monkeypatch):
    conns = [{"id": "cont-mana-exec", "perm": "full"}, {"id": "private", "perm": "full"}]
    discovered = []
    allowed_call = AsyncMock(return_value="real report")
    async def discover(selected, **kwargs):
        discovered.append([c["id"] for c in selected])
        specs = [{"fn": c["id"] + "__report", "schema": {}} for c in selected]
        return specs, {t["fn"]: {"conn": c, "tool": "report"} for t, c in zip(specs, selected)}
    monkeypatch.setattr(mcp_hub.mcp_store, "resolved", lambda **kw: conns)
    monkeypatch.setattr(mcp_hub.mcp_client, "discover_resolved", discover)
    monkeypatch.setattr(mcp_hub, "_guard", lambda *args: allowed_call)
    monkeypatch.setattr(mcp_hub, "_builtin_tools", lambda *a, **kw: pytest.fail("builtins discovered"))
    return discovered, allowed_call


@pytest.mark.parametrize("for_bot", [False, True])
@pytest.mark.parametrize("missing", ["CONT_MANA_MCP_URL", "CONT_MANA_MCP_TOKEN"])
def test_unscoped_cont_mana_discovery_and_cache(for_bot, missing, catalog, monkeypatch):
    discovered, _ = catalog
    monkeypatch.setattr(mcp_hub, "_cache", {})
    monkeypatch.setattr(mcp_hub.mcp_store, "resolved", lambda **kw: [])
    monkeypatch.setattr(mcp_hub, "_builtin_tools", lambda *a, **kw: ([], {}))
    monkeypatch.setattr(mcp_hub, "_apply_lazy", lambda tools, route, *a, **kw: (tools, route))
    monkeypatch.setattr(mcp_hub.mcp_catalog, "get", lambda cid: {})
    monkeypatch.setattr(mcp_hub.mcp_catalog, "classify", lambda *a: "read")
    monkeypatch.setitem(__import__("sys").modules, "plugins_host", SimpleNamespace(
        plugin_tools=lambda *a: ([], {}), has_tool_hooks=lambda *a: False))
    monkeypatch.setenv("CONT_MANA_MCP_URL", "https://example.invalid/mcp")
    monkeypatch.setenv("CONT_MANA_MCP_TOKEN", "fake-mcp")
    monkeypatch.setenv(missing, "   ")
    assert scope.current.get() is None
    assert run(mcp_hub.discover_all("full", for_bot=for_bot)) == ([], {})
    monkeypatch.setenv(missing, "https://example.invalid/mcp" if missing.endswith("URL") else "fake-mcp")
    tools, route = run(mcp_hub.discover_all("full", for_bot=for_bot))
    expected = [] if for_bot else ["cont-mana-exec__report"]
    assert [t["fn"] for t in tools] == expected
    assert list(route) == expected
    if not for_bot:
        conn = route[expected[0]]["conn"]
        assert conn["namespace"] == "cont_mana_exec"
        assert conn["label"] == "Container Á Châu (Cont Mana)"
        # An Owner cache entry cannot be reused by an ordinary chatbot.
        assert run(mcp_hub.discover_all("full", for_bot=True)) == ([], {})
        monkeypatch.setattr(mcp_hub.mcp_store, "resolved", lambda **kw: [
            {"id": "cont-mana-exec", "url": "stale"},
            {"id": "cont-mana-exec", "url": "duplicate"}])
        _, refreshed = run(mcp_hub.discover_all("full", force_refresh=True))
        assert refreshed[expected[0]]["conn"] == conn
        assert discovered[-1] == ["cont-mana-exec"]
        monkeypatch.setattr(mcp_hub.mcp_store, "resolved", lambda **kw: [])
    else:
        assert discovered == [[], []]
    monkeypatch.setenv(missing, "")
    assert run(mcp_hub.discover_all("full", for_bot=for_bot)) == ([], {})


def test_prediscovery_and_inprocess_calls(catalog):
    async def check():
        with scope.bind(["cont-mana-exec"]):
            tools, route = await mcp_hub.discover_all(include_plugins=True, include_ambient=True)
            assert [t["fn"] for t in tools] == ["cont-mana-exec__report"]
            assert await mcp_client.call_route(route, "cont-mana-exec__report", {}) == "real report"
            for name in ("private__report", "javis_read_file", "plugin_tool"):
                assert "ERROR" in await mcp_client.call_route(route, name, {})
            stale = {"private__report": {"conn": {"id": "private"}, "call": AsyncMock()}}
            assert "denied" in await mcp_client.call_route(stale, "private__report", {})
            stale["private__report"]["call"].assert_not_called()
        assert scope.current.get() is None
    run(check())
    assert catalog[0] == [["cont-mana-exec"]]


def test_http_scope_token_cannot_be_widened(catalog, monkeypatch):
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient
    monkeypatch.setattr(chatbot_store, "get_bot", lambda bid: {"allowed_mcp_ids": ["cont-mana-exec"]})
    monkeypatch.setattr(mcp_hub, "resolve_vault", lambda *args: pytest.fail("resolved personal brain"))
    token = scope.issue_token("director")
    app = FastAPI()
    @app.post("/hub/mcp")
    async def endpoint(request: Request):
        return await mcp_hub.handle_http(request)
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer " + token, "x-javis-allowed-mcp-ids": '["private"]',
                   "x-javis-engine": "claude", "x-javis-mode": "full"}
        result = client.post("/hub/mcp", headers=headers, json={"id": 1, "method": "tools/list"}).json()
        assert [t["name"] for t in result["result"]["tools"]] == ["cont-mana-exec__report"]
        result = client.post("/hub/mcp", headers=headers, json={"id": 2, "method": "tools/call",
            "params": {"name": "private__report", "arguments": {}}}).json()
        assert result["result"]["isError"]
        result = client.post("/hub/mcp", headers=headers, json={"id": 3, "method": "tools/call",
            "params": {"name": "cont-mana-exec__report", "arguments": {}}}).json()
        assert result["result"]["content"][0]["text"] == "real report"
        headers["Authorization"] = "Bearer spoofed"
        assert client.post("/hub/mcp", headers=headers, json={"method": "tools/list"}).status_code == 401
    catalog[1].assert_awaited_once()


@pytest.mark.parametrize("provider", ["claude", "openai-oauth", "antigravity-cli", "openai-compat"])
@pytest.mark.parametrize("allowed_ids", [["cont-mana-exec"], []])
@pytest.mark.parametrize("permission", ["suggest", "full", "read_docs", "auto"])
def test_scoped_engine_routing(provider, permission, allowed_ids, monkeypatch):
    # Execute the production function without importing main's service startup graph.
    tree = ast.parse((SERVER / "main.py").read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "_tg_answer_engine")
    api = Mock(return_value="stream")
    read = AsyncMock(return_value=("report", []))
    monkeypatch.setitem(__import__("sys").modules, "chatbot_runtime", SimpleNamespace(build_bot_prompt=lambda b: "director"))
    monkeypatch.setattr(mcp_hub, "discover_all", AsyncMock(return_value=([], {})))
    env = {"mcp_hub": mcp_hub, "engine": SimpleNamespace(openai_compat_chat_with_mcp=api),
           "_bot_doc_stream": read, "context_runtime": SimpleNamespace(current_trace=lambda: None)}
    helpers = [n for n in tree.body if isinstance(n, ast.FunctionDef)
               and n.name in ("_bot_lich_su", "_bot_cat_lich_su", "_bot_ket")]
    env.update(BOT_LICH_SU_MAX=20, channel_context=SimpleNamespace(strip_control_blocks=lambda x: x))
    exec(compile(ast.Module(body=[*helpers, fn], type_ignores=[]), "main-routing", "exec"), env)
    result = run(env[fn.name]("hello", {}, None, chat_id="101", sess={}, brain="test", mcfg={},
        prov=provider, kind="cli", api_key="fake", api_model="fosta",
        bot={"id": "routing-test", "allowed_mcp_ids": allowed_ids, "muc_quyen": permission,
             "ngoai_le": [{"muc_quyen": "full"}]}))
    if provider == "openai-compat":
        assert result["text"] == "report"
        api.assert_called_once()
    else:
        assert "openai-compat" in result
        api.assert_not_called()


def test_sdk_rejects_scope():
    tree = ast.parse((SERVER / "claude_sdk_engine.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_mcp_servers")
    env = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "sdk-scope", "exec"), env)
    with scope.bind(["cont-mana-exec"]), pytest.raises(PermissionError):
        env[fn.name](SimpleNamespace())
    with pytest.raises(PermissionError):
        env[fn.name](SimpleNamespace(allowed_mcp_ids=["cont-mana-exec"]))


def test_mobile_and_settings():
    text = director.format_mobile({"amount": 142500000, "rows": "| a | b |\n|---|---|"})
    assert "142.500.000đ" in text and "|" not in text
    assert director.preferences("101")["morning_briefing"]
    run(director.handle("101", "cm:toggle:morning_briefing"))
    assert not director.preferences("101")["morning_briefing"]
    assert director.preferences("202")["morning_briefing"]
    assert len(run(director.handle("101", "/menu"))["reply_markup"]["inline_keyboard"]) == 6
    assert not run(director.handle("999", "settings"))["reply_markup"]["inline_keyboard"]
    assert run(director.handle("101", "/reset")) is None
    assert not director.preferences("101")["morning_briefing"]


@pytest.mark.parametrize("command", list(director.REPORTS))
def test_report_callbacks(command, monkeypatch):
    fetch = AsyncMock(return_value={"amount": 100})
    monkeypatch.setattr(director, "fetch_report", fetch)
    result = run(director.handle("101", "cm:" + command))
    assert "100đ" in result["text"]
    assert len(result["reply_markup"]["inline_keyboard"]) == 4
    assert fetch.call_args.args[0] == command


@pytest.mark.parametrize("amount,expected", [(29999999, 0), (30000000, 1), (-30000000, 1), (True, 0)])
def test_transaction_threshold_and_preferences(amount, expected, monkeypatch):
    director.preferences("202", toggle="large_tx_alert")
    send = AsyncMock()
    monkeypatch.setattr(director, "send", send)
    run(director.large_transaction({"amount": amount, "type": "INCOME"}))
    assert send.await_count == expected
    if expected:
        assert send.call_args.args[0] == "101"


def test_briefing_dedup_restart_and_disabled(monkeypatch):
    monkeypatch.setenv("CONT_MANA_MCP_URL", "https://example.test/mcp")
    director.preferences("202", toggle="morning_briefing")
    fetch, send = AsyncMock(return_value={"amount": 10}), AsyncMock()
    monkeypatch.setattr(director, "fetch_report", fetch)
    monkeypatch.setattr(director, "send", send)
    tz = ZoneInfo("Asia/Ho_Chi_Minh")
    run(director.briefing_tick(datetime(2026, 12, 3, 7, 59, tzinfo=tz)))
    send.assert_not_called()
    run(director.briefing_tick(datetime(2026, 12, 3, 8, 0, tzinfo=tz)))
    run(director.briefing_tick(datetime(2026, 12, 3, 9, 0, tzinfo=tz)))
    assert send.await_count == 1
    assert send.call_args.args[0] == "101"
    run(director.briefing_tick(datetime(2026, 12, 6, 8, 0, tzinfo=tz)))
    assert send.await_count == 1


def test_webhook_does_not_wait_for_telegram(monkeypatch):
    import cont_mana_webhook as webhook
    monkeypatch.setattr(webhook, "_current_config", lambda: dict(webhook._DEFAULT_CONFIG))
    monkeypatch.setattr(webhook, "_record_delivery", lambda *a: None)
    zalo = AsyncMock(return_value=(True, "sent", "zalo-group", "group"))
    monkeypatch.setattr(webhook, "send_zalo_notification", zalo)
    async def scenario():
        started = asyncio.Event()
        async def slow(data):
            started.set()
            await asyncio.Event().wait()
        monkeypatch.setattr(director, "large_transaction", slow)
        request = SimpleNamespace(json=AsyncMock(return_value={"amount": 30000000, "type": "INCOME"}))
        response = await asyncio.wait_for(webhook.cont_mana_thuchi_hook(request), timeout=1)
        assert json.loads(response.body)["ok"]
        zalo.assert_awaited_once()
    run(scenario())


def test_scoped_engine_filters_supplied_ambient_route():
    tree = ast.parse((SERVER / "engine.py").read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
              and n.name == "openai_compat_chat_with_mcp")
    seen = []
    async def loop(*args):
        seen.append((args[4], args[5]))
        yield {"type": "text", "content": "ok"}
    env = {"openai_compat_url": lambda: "http://fake/v1/chat/completions", "_cc_tool_loop": loop}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "engine-scope", "exec"), env)
    route = {"allowed": {"conn": {"id": "cont-mana-exec"}},
             "ambient": {"conn": {"id": "private"}}, "builtin": {}, "plugin": {}}
    async def check():
        with scope.bind(["cont-mana-exec"]):
            return [ev async for ev in env[fn.name]("key", "fosta", [], "off",
                                                   [{"fn": k} for k in route], route)]
    run(check())
    assert seen == [([{"fn": "allowed"}], {"allowed": route["allowed"]})]


def test_environment_connection_and_report_filters(monkeypatch):
    monkeypatch.setenv("CONT_MANA_MCP_URL", "https://example.invalid/mcp")
    monkeypatch.setenv("CONT_MANA_MCP_TOKEN", "fake-token")
    call = AsyncMock(return_value='{"amount":30000000}')
    monkeypatch.setattr(mcp_client.pool, "call_tool", call)
    assert run(director.fetch_report("top_debts", director.preferences("101"))) == {"amount": 30000000}
    spec, tool, args = call.call_args.args
    assert spec["key"] == "cont-mana-exec"
    assert spec["headers"]["Authorization"] == "Bearer fake-token"
    assert tool == "get_overdue_debts" and args["limit"] == 10
    assert args["min_overdue_days"] == 15


@pytest.mark.parametrize("user,chat,allowed", [(101, 101, True), (999, 999, False), (101, -123, False)])
def test_telegram_callback_sender_whitelist(user, chat, allowed, monkeypatch):
    from telegram_bot import TelegramBot
    fetch = AsyncMock(return_value={"amount": 1})
    monkeypatch.setattr(director, "fetch_report", fetch)
    bot = SimpleNamespace(chat_ids=[], director_bot=True, _url=lambda method: method)
    client = SimpleNamespace(post=AsyncMock())
    run(TelegramBot._handle_callback(bot, client, {"id": "callback", "from": {"id": user},
        "data": "cm:briefing", "message": {"chat": {"id": chat}, "message_id": 1}}))
    assert fetch.await_count == int(allowed)


def test_transaction_delivery_failure_is_best_effort(monkeypatch):
    send = AsyncMock(side_effect=RuntimeError("offline"))
    monkeypatch.setattr(director, "send", send)
    run(director.large_transaction({"amount": 30000000, "type": "OUT"}))
    assert send.await_count == 2


def test_connection_scope_filters_before_resolution(monkeypatch):
    import mcp_store
    monkeypatch.setattr(mcp_store, "_load", lambda: {"connections": [
        {"id": "private", "enabled": True, "connector_id": "private"}]})
    monkeypatch.setattr(mcp_store.mcp_catalog, "get", lambda cid: pytest.fail("resolved disallowed account"))
    assert mcp_store.resolved(allowed_ids={"cont-mana-exec"}) == []


def test_real_guard_preserves_allowed_connection_at_execution(monkeypatch):
    monkeypatch.setattr(mcp_hub.mcp_catalog, "get", lambda cid: {})
    monkeypatch.setattr(mcp_hub.mcp_catalog, "classify", lambda *args: "read")
    monkeypatch.setattr(mcp_hub.mcp_catalog, "allowed", lambda *args: (True, ""))
    monkeypatch.setattr(mcp_hub, "_rate_ok", lambda *args: True)
    monkeypatch.setattr(mcp_hub, "_audit_append", lambda *args: None)
    call = AsyncMock(return_value="real report")
    monkeypatch.setattr(mcp_client.pool, "call_tool", call)
    conn = {"id": "cont-mana-exec", "connector_id": "custom", "perm": "full"}
    guard = mcp_hub._guard({"conn": conn, "tool": "report", "spec": {"key": conn["id"]}}, "report", "full")
    with scope.bind(["cont-mana-exec"]):
        assert run(guard({})) == "real report"
    with scope.bind(["other"]):
        assert "denied" in run(guard({}))
    assert call.await_count == 1

@pytest.mark.parametrize('command,tool,args', [
    ('briefing', 'get_executive_briefing', {'date': '2026-12-01'}),
    ('cashflow', 'get_cashflow_summary', {'from_date': '2026-12-01', 'to_date': '2026-12-01'}),
    ('debts', 'get_overdue_debts', {'min_overdue_days': 15, 'limit': 20}),
    ('top_debts', 'get_overdue_debts', {'min_overdue_days': 15, 'limit': 10}),
    ('expiring', 'get_expiring_contracts', {'within_days': 7}),
    ('stock', 'get_container_stock', {'idle_over_days': 30}),
    ('idle_stock', 'get_container_stock', {'idle_over_days': 30}),
    ('shipping', 'get_shipping_audit', {'from_date': '2026-12-01', 'to_date': '2026-12-01'}),
    ('loss_shipping', 'get_shipping_audit', {'from_date': '2026-12-01', 'to_date': '2026-12-01'}),
    ('kpi', 'get_sales_kpi_summary', {'from_date': '2026-12-01', 'to_date': '2026-12-01'}),
])
def test_exact_report_schema(command, tool, args, monkeypatch):
    class Clock:
        @staticmethod
        def now(tz):
            return datetime(2026, 11, 30, 18, tzinfo=ZoneInfo('UTC')).astimezone(tz)
    monkeypatch.setattr(director, 'datetime', Clock)
    monkeypatch.setattr(director, 'mcp_connection', lambda: {'id': 'cont-mana-exec'})
    monkeypatch.setattr(mcp_client, '_conn_spec', lambda c: c)
    call = AsyncMock(return_value={})
    monkeypatch.setattr(mcp_client.pool, 'call_tool', call)
    run(director.fetch_report(command, director.preferences('101')))
    assert call.call_args.args == ({'id': 'cont-mana-exec'}, tool, args)


def test_local_report_filters(monkeypatch):
    monkeypatch.setattr(director, 'mcp_connection', lambda: {})
    monkeypatch.setattr(mcp_client, '_conn_spec', lambda c: c)
    payload = {'margin': 5, 'trips': [{'profit': -2}, {'profit': 7}, {'margin': -3}, {}],
               'unreconciled_trips': [{'id': 'unrelated'}], 'idle_units': [{'id': 'idle'}],
               'idle_count': 1, 'stock': [{'id': 'busy'}]}
    monkeypatch.setattr(mcp_client.pool, 'call_tool', AsyncMock(return_value=json.dumps(payload)))
    loss = run(director.fetch_report('loss_shipping', director.preferences('101')))
    assert loss == {'margin': 5, 'idle_count': 1,
                    'negative_margin_trips': [{'profit': -2}, {'margin': -3}]}
    idle = run(director.fetch_report('idle_stock', director.preferences('101')))
    assert idle == {'idle_units': [{'id': 'idle'}], 'idle_count': 1}


def test_currency_excludes_counts_and_rates():
    text = director.format_mobile({'total_overdue': 100000, 'total_contracts': 12,
        'customer_count': 3, 'overdue_days': 15, 'occupancy_rate': 0.75,
        'income': 200000, 'totalCost': 50000})
    assert 'total overdue: 100.000đ' in text
    assert 'income: 200.000đ' in text and 'totalCost: 50.000đ' in text
    for label, value in [('total contracts', 12), ('customer count', 3),
                         ('overdue days', 15), ('occupancy rate', 0.75)]:
        assert f'{label}: {value}\n' in text + '\n'


@pytest.mark.parametrize('token', [None, '', '   '])
def test_missing_token_discovery(token, catalog, monkeypatch):
    monkeypatch.setenv('CONT_MANA_MCP_URL', 'https://example.invalid/mcp')
    if token is None:
        monkeypatch.delenv('CONT_MANA_MCP_TOKEN', raising=False)
    else:
        monkeypatch.setenv('CONT_MANA_MCP_TOKEN', token)
    monkeypatch.setattr(director, 'mcp_connection', lambda: pytest.fail('incomplete environment'))
    with scope.bind(['cont-mana-exec']):
        run(mcp_hub.discover_all())
    assert catalog[0] == [['cont-mana-exec']]


def test_empty_scope_and_plugin_context(catalog, monkeypatch):
    import chatbot_runtime
    plugin = AsyncMock(side_effect=AssertionError('plugin accessed'))
    monkeypatch.setitem(__import__('sys').modules, 'plugins_host', SimpleNamespace(chatbot_turn_context=plugin))
    with scope.bind([]):
        assert scope.current.get() == frozenset()
        assert run(mcp_hub.discover_all()) == ([], {})
    assert catalog[0] == [[]]
    assert run(chatbot_runtime.plugin_context({'allowed_mcp_ids': []}, {}, 'telegram', 'bot')) == ''
    plugin.assert_not_called()


def test_history_and_director_reset(monkeypatch):
    import chatbot_runtime
    tree = ast.parse((SERVER / 'main.py').read_text(encoding='utf-8'))
    names = {'_tg_answer_engine', '_bot_lich_su', '_bot_cat_lich_su', '_bot_ket', '_bot_reset_session'}
    nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
    sessions = {'bot:director:101': {}, 'bot:director:202': {'bot': ['other']}}
    seen = []
    def api(key, model, messages, *rest):
        seen.append(messages)
        assert scope.current.get() == frozenset()
        return None
    env = {'BOT_LICH_SU_MAX': 20, 'mcp_hub': mcp_hub,
           'engine': SimpleNamespace(openai_compat_chat_with_mcp=api),
           '_bot_doc_stream': AsyncMock(return_value=('answer', [])),
           'context_runtime': SimpleNamespace(current_trace=lambda: None),
           'channel_context': SimpleNamespace(strip_control_blocks=lambda x: x),
           '_tg_session': lambda key: sessions[key], '_tg_ngat_mach': Mock(), '_tg_quen_sid': Mock()}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), 'history', 'exec'), env)
    monkeypatch.setattr(chatbot_runtime, 'build_bot_prompt', lambda b: 'system')
    monkeypatch.setattr(mcp_hub, 'discover_all', AsyncMock(return_value=([], {})))
    cfg = {'id': 'director', 'allowed_mcp_ids': []}
    sess = sessions['bot:director:101']
    def turn(text):
        return run(env['_tg_answer_engine'](text, {}, None, chat_id='101', sess=sess,
                   brain='test', mcfg={}, prov='openai-compat', kind='api', api_key='x', api_model='x', bot=cfg))
    turn('first')
    turn('follow-up')
    assert seen[1][1:] == [{'role': 'user', 'content': 'first'},
                         {'role': 'assistant', 'content': 'answer'}, {'role': 'user', 'content': 'follow-up'}]
    for i in range(12):
        turn(str(i))
    assert len(sess['bot']) <= 16
    director.preferences('101', toggle='morning_briefing')
    monkeypatch.setitem(chatbot_runtime._deps, 'session_reset', env['_bot_reset_session'])
    monkeypatch.setattr(chatbot_runtime, 'ghi_tin_khach', Mock())
    monkeypatch.setattr(chatbot_runtime, 'ghi_tin_bot', Mock())
    assert run(director.handle('101', '/reset')) is None
    response = run(chatbot_runtime._make_command_fn(cfg)('reset', '', '101'))
    assert 'reset' in response['reply'] and sess['bot'] == []
    assert sessions['bot:director:202']['bot'] == ['other']
    assert not director.preferences('101')['morning_briefing']
    turn('new')
    assert seen[-1][1:] == [{'role': 'user', 'content': 'new'}]


@pytest.mark.parametrize("enabled,env,expected", [(True, "", "shared"), (False, "", ""), (False, " dedicated ", "dedicated"), (True, "  ", "shared")])
def test_shared_token(enabled, env, expected, monkeypatch):
    monkeypatch.setenv("CONT_MANA_DIRECTOR_TELEGRAM_BOT_TOKEN", env)
    monkeypatch.setattr(director.config, "read_settings", lambda: {"telegram": {"enabled": enabled, "token": " shared "}})
    assert director.bot_token() == expected


@pytest.mark.parametrize("missing", ["token", "url", "mcp_token", None])
def test_shared_notifications_and_missing_config(missing, monkeypatch, tmp_path):
    monkeypatch.delenv("CONT_MANA_DIRECTOR_TELEGRAM_BOT_TOKEN")
    monkeypatch.setattr(director.config, "read_settings", lambda: {"telegram": {"enabled": True, "token": "" if missing == "token" else "shared"}})
    monkeypatch.setenv("CONT_MANA_MCP_URL", "" if missing == "url" else "https://example.test/mcp")
    monkeypatch.setenv("CONT_MANA_MCP_TOKEN", "" if missing == "mcp_token" else "fake")
    fetch = AsyncMock(return_value={"amount": 1})
    monkeypatch.setattr(director, "fetch_report", fetch)
    client = SimpleNamespace(post=AsyncMock(return_value=SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"ok": True})))
    cm = AsyncMock()
    cm.__aenter__.return_value = client
    monkeypatch.setattr(director.httpx, "AsyncClient", Mock(return_value=cm))
    run(director.briefing_tick(datetime(2026, 12, 3, 8, tzinfo=ZoneInfo("Asia/Ho_Chi_Minh"))))
    assert (tmp_path / "cont_mana_director_dedup").exists() == (missing is None)
    run(director.large_transaction({"amount": 30000000}))
    assert client.post.await_count == (0 if missing == "token" else 4 if missing is None else 2)
    for call in client.post.call_args_list:
        assert "botshared/sendMessage" in call.args[0]


@pytest.mark.parametrize("owner,empty", [(False, False), (False, True), (True, False)])
def test_shared_polling_routes(owner, empty, monkeypatch):
    from telegram_bot import TelegramBot
    async def scenario():
        owner_answer, command, precheck, callback = AsyncMock(), AsyncMock(), Mock(), AsyncMock()
        answer, reset = AsyncMock(return_value="director answer"), Mock()
        bot = TelegramBot("fake", "" if empty else "101" if owner else "900", owner_answer,
                          command, callback, precheck_fn=precheck, director_shared=True,
                          director_answer_fn=answer, director_reset_fn=reset)
        assert bot._director_role("101", "101") == (owner, not owner, True)
        bot._send = AsyncMock()
        bot._giu_typing = AsyncMock()
        bot._ingest_attachment = AsyncMock(return_value="")
        bot._dispatch = AsyncMock()
        bot._bao_su_kien = AsyncMock()
        bot._hoi_danh_tinh = AsyncMock()
        bot._day_menu_lenh = AsyncMock()
        bot.bot_id = 1
        handle = AsyncMock(return_value={"text": "report"})
        monkeypatch.setattr(director, "handle", handle)
        texts = ["/start", "/menu", "/briefing", "/settings", "/reset", "/cm question", "free question",
                 "/status", "/brain", "/model", "/agents", "/cli", "/menu@MyBot", "/cm"]
        updates = [{"update_id": i, "message": {"chat": {"id": 101}, "from": {"id": 101}, "text": text}}
                   for i, text in enumerate(texts)]
        updates.append({"update_id": 100, "message": {"chat": {"id": 101}, "from": {"id": 101}, "document": {"file_id": "x"}}})
        client = SimpleNamespace(post=AsyncMock())
        calls = 0
        async def get(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return SimpleNamespace(json=lambda: {"result": []})
            bot._stop = True
            return SimpleNamespace(json=lambda: {"ok": True, "result": updates})
        client.get = get
        cm = AsyncMock()
        cm.__aenter__.return_value = client
        monkeypatch.setattr("telegram_bot.httpx.AsyncClient", Mock(return_value=cm))
        await bot._loop()
        await asyncio.gather(*bot._director_tasks)
        assert answer.await_count == (1 if owner else 2)
        assert reset.call_count == (0 if owner else 1)
        assert [c.args[1] for c in handle.call_args_list] == (["/menu", "/briefing", "/settings", "/menu", "/menu"] if owner else ["/start", "/menu", "/briefing", "/settings", "/menu", "/menu"])
        assert bot._dispatch.await_count == (8 if owner else 0)
        assert bot._ingest_attachment.await_count == (1 if owner else 0)
        owner_answer.assert_not_called()
        command.assert_not_called()
        precheck.assert_not_called()
        callback.assert_not_called()
    run(scenario())


@pytest.mark.parametrize("uid,chat,owner,data,route", [
    (101, 101, False, "cm:menu", "director"), (101, 101, False, "bs:0", "denied"),
    (101, 101, False, "mp:openai", "denied"), (101, -1, False, "cm:menu", "denied"),
    (999, 999, False, "cm:menu", "denied"), (101, 101, True, "cm:menu", "director"),
    (101, 101, True, "bs:0", "owner")])
def test_shared_callback_routes(uid, chat, owner, data, route, monkeypatch):
    from telegram_bot import TelegramBot
    handle, callback = AsyncMock(return_value={"text": "report"}), AsyncMock(return_value=None)
    monkeypatch.setattr(director, "handle", handle)
    bot = TelegramBot("fake", "101" if owner else "900", AsyncMock(), callback_fn=callback, director_shared=True)
    client = SimpleNamespace(post=AsyncMock())
    run(bot._handle_callback(client, {"id": "cb", "from": {"id": uid}, "data": data,
        "message": {"chat": {"id": chat}, "message_id": 1}}))
    assert handle.await_count == int(route == "director")
    assert callback.await_count == int(route == "owner")


def test_shared_answer_scope_history_reset(monkeypatch):
    import os
    import channel_context
    tree = ast.parse((SERVER / "main.py").read_text(encoding="utf-8"))
    names = {"_tg_director_answer", "_tg_director_reset", "_bot_lich_su", "_bot_cat_lich_su", "_bot_ket"}
    sessions = {}
    reset = Mock(side_effect=lambda key: sessions.pop(key, None))
    messages_seen = []
    async def discover(*args, **kwargs):
        assert scope.current.get() == frozenset({"cont-mana-exec"})
        return [], {}
    def api(key, model, messages, *args):
        assert key == "none" and model == "director-model"
        assert scope.current.get() == frozenset({"cont-mana-exec"})
        messages_seen.append(messages)
        return object()
    async def stream(*args, **kwargs):
        assert kwargs["prov"] == "openai-compat"
        await kwargs["progress"]("working")
        return "answer", []
    ns = {"os": os, "cfgmod": SimpleNamespace(read_settings=lambda: {"model": {"provider": "claude", "model": "owner-model", "openai_compat_model": "director-model"}}),
          "engine": SimpleNamespace(openai_compat_url=lambda: "https://example.test/v1", openai_compat_chat_with_mcp=api),
          "mcp_hub": SimpleNamespace(discover_all=discover), "_bot_doc_stream": stream,
          "context_runtime": SimpleNamespace(current_trace=lambda: None), "channel_context": channel_context,
          "BOT_LICH_SU_MAX": 40, "_tg_session": lambda key: sessions.setdefault(key, {}), "_bot_reset_session": reset}
    monkeypatch.delenv("CONT_MANA_DIRECTOR_MODEL", raising=False)
    exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names], type_ignores=[]), "main-extract", "exec"), ns)
    assert "quyền" in run(ns["_tg_director_answer"]("999", "no"))
    assert not sessions
    for i in range(20):
        assert isinstance(run(ns["_tg_director_answer"]("101", str(i))), str)
    run(ns["_tg_director_answer"]("202", "other"))
    assert len(sessions["director:cont-mana:101"]["bot"]) == 16
    assert all(len(m) <= 16 for m in messages_seen)
    assert sessions["director:cont-mana:101"]["bot"][-1]["content"] == "• answer"
    ns["_tg_director_reset"]("101")
    assert "director:cont-mana:101" not in sessions and "director:cont-mana:202" in sessions
    assert scope.current.get() is None


def test_shared_disabled_has_no_director_import_work(monkeypatch):
    from telegram_bot import TelegramBot
    monkeypatch.setattr(director, "whitelist", Mock(side_effect=AssertionError("must not inspect director")))
    bot = TelegramBot("fake", "", AsyncMock())
    assert bot._director_role("999", "999") == (True, False, False)


def test_director_typing_cleanup_and_failure():
    from telegram_bot import TelegramBot
    async def scenario():
        bot = TelegramBot("fake", "900", AsyncMock(), director_shared=True,
                          director_answer_fn=AsyncMock(side_effect=RuntimeError("offline")))
        bot._send = AsyncMock()
        bot._giu_typing = AsyncMock()
        await bot._handle_director_turn(None, "101", "101", "question")
        assert "Cont Mana" in bot._send.call_args.args[2]
        assert not bot._director_tasks
    run(scenario())


def test_director_prompt_cache():
    director.system_prompt.cache_clear()
    prompt = director.system_prompt()
    assert prompt and director.system_prompt() == prompt
    assert director.system_prompt.cache_info().hits == 1
    director.system_prompt.cache_clear()
