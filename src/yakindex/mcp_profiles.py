"""Standard SDK transport profiles; authentication is independent."""
PROFILES=("streamable","streamable-json","stateless","stateless-json","legacy-sse")
def profile(config):
    value=config.get("transport_profile","streamable")
    if value not in PROFILES:raise ValueError("Unknown MCP transport profile")
    return value
def endpoint(config):
    return "/sse" if profile(config)=="legacy-sse" else "/mcp"
def is_protocol_path(config,path):
    return path==endpoint(config) or (profile(config)=="legacy-sse" and path=="/messages/")
def app(server,config):
    selected=profile(config)
    if selected=="legacy-sse":
        return server.sse_app(host="127.0.0.1",sse_path="/sse",message_path="/messages/",max_request_body_size=131072)
    return server.streamable_http_app(host="127.0.0.1",max_sessions=16,max_request_body_size=131072,json_response=selected.endswith("-json"),stateless_http=selected.startswith("stateless"))
