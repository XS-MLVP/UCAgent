"""Compact display projections; structured tool results remain intact."""
import json

def session_summary(content):
    if isinstance(content, str):
        try: content = json.loads(content)
        except (ValueError, TypeError): return content
    if not isinstance(content, dict): return str(content)
    if "duts" in content:
        return "\n".join(f"{row['dut_name']} | {row['kind']} | {row['source_workspace']}" for row in content["duts"]) or "No DUT sources found; specify a source_workspace inside configured roots."
    if "workflows" in content:
        return "\n".join(f"{w['workflow']} | {w['purpose']}" +
                         (f" | unavailable: {w['unavailable']}" if w.get("unavailable") else "")
                         for w in content["workflows"]) or "No workflows available."
    if content and all(isinstance(p, dict) and "backend" in p for p in content.values()):
        return "\n".join(f"{name} | {p['backend'] or 'inherit'} | max Subs: {p.get('max_parallel_subs') or 'inherit'}" for name, p in content.items())
    if "agents" in content:
        return "\n".join(f"{a['task_id']} | {a['status']} | {a.get('display_name') or a.get('task_name') or a.get('dut_name', '')} / {a.get('workflow', '')}" for a in content["agents"]) or "No tasks yet."
    if "task_id" in content and "control" in content:
        control = content["control"]
        return f"{content['task_id']} | {content.get('status', '')} | {control.get('action', 'cancel')}: {control['status']}" + (
            "\n" + control["next_action"] if control.get("next_action") else "")
    if "task_id" in content and "continuation" in content:
        continuation = content["continuation"]
        return f"{content['task_id']} | {content.get('status', '')} | continuation: {continuation['status']} ({continuation['action']})\n{content.get('next_action', continuation['next_action'])}"
    if "task_id" in content:
        return f"{content['task_id']} | {content.get('status', '')} | {content.get('client_id', '')}" + (f"\n{content['error']}" if content.get('error') else "")
    return json.dumps(content, ensure_ascii=False, default=str)[:4000]
