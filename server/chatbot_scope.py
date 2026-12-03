"""Server-owned MCP capabilities. Never read scope from request headers."""
from contextvars import ContextVar
from contextlib import contextmanager
import secrets

current = ContextVar("chatbot_mcp_scope", default=None)
_tokens = {}

@contextmanager
def bind(ids):
    token = current.set(frozenset(ids) if ids is not None else None)
    try:
        yield
    finally:
        current.reset(token)

def issue_token(bot_id):
    token = secrets.token_urlsafe(32)
    _tokens[token] = bot_id
    return token

def token_scope(token):
    import chatbot_store
    bot_id = _tokens.get(token)
    if bot_id is None:
        return None
    bot = chatbot_store.get_bot(bot_id)
    return frozenset((bot or {}).get("allowed_mcp_ids") or ())

def permits(conn, scope=None):
    scope = current.get() if scope is None else scope
    return scope is None or conn.get("id") in scope
