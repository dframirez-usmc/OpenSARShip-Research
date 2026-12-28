"""Human-readable OSSDD summaries; JSON receipts remain the machine contract."""
import json
import os
import sys


def color_enabled(stream=None):
    return ("NO_COLOR" not in os.environ and os.environ.get("TERM")!="dumb"
            and (getattr(stream or sys.stdout,"isatty",lambda:False)() or "MSYSTEM" in os.environ))


def title(text):
    return f"\x1b[1;36m{text}\x1b[0m" if color_enabled() else text


def format_value(value):
    if isinstance(value,bool):
        return "yes" if value else "no"
    if isinstance(value,int):
        return f"{value:,}"
    if isinstance(value,float):
        return f"{value:,.6g}"
    if value is None:
        return "unavailable"
    if isinstance(value,list):
        return ", ".join(map(str,value))
    return str(value)


def print_metrics(label,metrics,*,json_output=False,paths=()):
    if json_output:
        print(json.dumps(metrics,indent=2,ensure_ascii=False),flush=True)
    else:
        def human(k):
            return k.replace("_"," ")
        def rows(values,depth=0):
            leaves=[(human(k),v) for k,v in values.items() if not isinstance(v,dict)]
            width=min(52,max((len(k) for k,v in leaves),default=0))
            for k,v in leaves:
                print("  "*depth+f"{k:<{width}} : {format_value(v)}",flush=True)
            for k,v in values.items():
                if isinstance(v,dict):
                    print("\n"+"  "*depth+title(human(k)),flush=True)
                    if {"population","finite_count","null_count","p05","median","p95"}<=set(v):
                        indent="  "*(depth+1)
                        print(indent+f"finite {format_value(v['finite_count'])} / {format_value(v['population'])} | null {format_value(v['null_count'])}",flush=True)
                        print(indent+"P05 "+format_value(v["p05"])+" | Median "+format_value(v["median"])+" | P95 "+format_value(v["p95"]),flush=True)
                    elif v:
                        rows(v,depth+1)
                    else:
                        print("  "*(depth+1)+"(none)",flush=True)
        print("\n"+title(label),flush=True)
        rows(metrics,1)
    for heading,path in paths:
        print("\n"+title(heading)+"\n"+str(path),flush=True)
    print(flush=True)
