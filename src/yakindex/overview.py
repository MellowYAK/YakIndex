"""A compact UI/CLI/MCP project overview over canonical records."""
from . import universal_workflow,handoff_context,graph
from . import __version__
def snapshot(s,rid,role):
    c=s.conn;root=dict(s.root(rid));audit=universal_workflow.status(s,rid,role)
    g=c.execute("SELECT revision,commit_id,branch,scanned_at FROM generation WHERE root_id=? ORDER BY revision DESC LIMIT 1",(rid,)).fetchone()
    return {"root":root,"basis_revision":audit["basis_revision"],"server_version":__version__,"role":role,"scope":[rid],"connection":"CONNECTED_RESPONSE","source_identity":dict(g) if g else None,"installed_identity":handoff_context.version_identity(c,rid,"DEPLOYMENT"),"active_identity":handoff_context.version_identity(c,rid,"ACTIVATION"),"technical":audit["technical"],"coverage":audit["functional_coverage"],"deep_review":audit["deep_review"],"localization":audit["localization"],"graph_resolution":graph.resolution_summary(c,rid),"inventory_manifest":audit["inventory_manifest"],"recovery":audit["recovery"],"brain":audit["project_brain"],"workflow_id":audit["workflow_id"],"state":audit["state"],"blocker":audit["blocker"],"next_action":audit["next_action"],"can_continue":audit["can_continue"],"ledger_gaps":audit["ledger_gaps"],"metrics":handoff_context.metrics(s,rid)}
