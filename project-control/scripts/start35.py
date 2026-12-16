from pathlib import Path
import json
def args():
    f=Path(__file__).with_name('isolated35.md').resolve()
    if not f.is_file():raise ValueError('Missing independent brief')
    compact=[v for k in ('agents.enabled','skills.include_instructions','tools.update_plan.enabled','include_environment_context','include_apps_instructions','include_collaboration_mode_instructions','include_permissions_instructions') for v in ('-c',k+'=false')]
    return compact+[v for k in ('collaboration_modes','goals','browser_use','in_app_browser','code_mode_host','tool_call_mcp_elicitation','mcp_shared_repl_cwd','computer_use','unified_exec','sleep_tool','tool_suggest') for v in ('--disable',k)]+['-c','model_instructions_file='+json.dumps(f.as_posix()),'-c','web_search="disabled"','--disable','view_image','--disable','shell_snapshot']

