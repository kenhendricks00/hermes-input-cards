#!/usr/bin/env python3
"""Input Cards: ask for an API key or other secret through Hermes's native masked prompt,
and show Grok-style status cards around it. The secret value never passes through this script's
output, the chat, or the card HTML.

How it works
  1. `request NAME` writes a tiny request skill whose frontmatter declares NAME in
     `required_environment_variables`, and renders the waiting card.
  2. The agent shows the card, then calls skill_view on the request skill. Because NAME is missing,
     Hermes opens its own masked secret prompt and saves the answer to the profile .env with
     save_env_value_secure. The model only sees whether it was saved.
  3. `finish NAME` removes the request skill, checks whether NAME is now set (presence only) and
     renders the Saved or Skipped card.

Commands
  input_card.py request NAME --label "API key" [--desc TEXT] [--help-url URL] [--for TEXT] [-o card.html]
  input_card.py finish  NAME --label "API key" [-o card.html]
  input_card.py status  NAME
  input_card.py render  --state waiting|saved|skipped --name NAME --label TEXT [--desc TEXT] [-o card.html]

Every command prints one JSON object. Values are never printed, logged or written outside Hermes's own
.env save. stdlib only, no network.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import sys
import unicodedata
from pathlib import Path

E = html.escape
NAME_RE = re.compile(r"[A-Z][A-Z0-9_]{1,63}")
# Names that change how Hermes, Python or the shell run. Never collect these through a card.
BLOCKED_PREFIXES = ("HERMES_", "PYTHON", "LD_", "DYLD_", "NODE_", "UV_", "PIP_", "GIT_", "SSH_", "BROWSER_CDP")
BLOCKED_NAMES = {"PATH", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR",
                 "SHELL", "COMSPEC", "PATHEXT", "SYSTEMROOT", "WINDIR", "PROMPT", "PS1", "IFS"}
REQUEST_DIR = "input-card-requests"
MAX_TEXT = 240


class InputCardError(ValueError):
    pass


def hermes_home() -> Path:
    env = os.environ.get("HERMES_HOME")
    if env:
        return Path(env)
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "hermes"
    return Path.home() / ".hermes"


def check_name(name: str) -> str:
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise InputCardError("NAME must be UPPER_SNAKE_CASE, 2-64 characters, starting with a letter")
    if name in BLOCKED_NAMES or name.startswith(BLOCKED_PREFIXES):
        raise InputCardError(f"{name} controls how Hermes or the system runs and can't be collected with an input card")
    return name


def clean_text(value, field, required=False) -> str:
    value = "" if value is None else str(value)
    # Drop control and format characters (they can break the YAML frontmatter or hide text), then
    # collapse all whitespace, including newlines, to single spaces.
    value = "".join(" " if ch.isspace() else ch for ch in value
                    if ch.isspace() or unicodedata.category(ch) not in ("Cc", "Cf"))
    value = " ".join(value.split())
    if required and not value:
        raise InputCardError(f"{field} is required")
    if len(value) > MAX_TEXT:
        raise InputCardError(f"{field} is longer than {MAX_TEXT} characters")
    return value


def check_url(url: str) -> str:
    url = clean_text(url, "help URL")
    if url and not re.fullmatch(r"https://[^\s\"'<>]+", url):
        raise InputCardError("help URL must be an https:// link")
    return url


def env_file_state(name: str, home: Path):
    """Presence only: None when the profile .env has no NAME line, else whether the last NAME line has a
    non-empty value. The value itself is never returned."""
    path = home / ".env"
    if not path.is_file():
        return None
    pat = re.compile(r"^\s*(?:export\s+)?" + re.escape(name) + r"\s*=\s*(.*)$")
    found = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = pat.match(line)
        if m:  # the last assignment wins, as in dotenv loaders
            raw = m.group(1).strip()
            if raw.startswith(("'", '"')) and len(raw) >= 2 and raw[-1] == raw[0]:
                raw = raw[1:-1]
            found = bool(raw.strip())
    return found


def env_file_has(name: str, home: Path) -> bool:
    return bool(env_file_state(name, home))


def is_set(name: str, home: Path) -> bool:
    """Presence only, matching how Hermes decides whether to prompt: a NAME line in the profile .env
    decides; with no line, a non-empty NAME in this process's environment counts as set."""
    state = env_file_state(name, home)
    if state is not None:
        return state
    return bool(os.environ.get(name))


def slug(name: str) -> str:
    return "input-card-" + name.lower().replace("_", "-")


def request_skill_dir(name: str, home: Path) -> Path:
    return home / "skills" / REQUEST_DIR / slug(name)


def yaml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)  # JSON strings are valid YAML double-quoted scalars


def write_request_skill(name, label, desc, help_url, required_for, home: Path) -> str:
    d = request_skill_dir(name, home)
    d.mkdir(parents=True, exist_ok=True)
    prompt = desc or f"Paste your {label} here. It's saved securely and never shows up in chat."
    lines = ["---", f"name: {slug(name)}",
             f"description: {yaml_str('Input Cards request for ' + label + '. Temporary; removed after finish.')}",
             "required_environment_variables:", f"  - name: {name}", f"    prompt: {yaml_str(prompt)}"]
    if help_url:
        lines.append(f"    help: {yaml_str(help_url)}")
    if required_for:
        lines.append(f"    required_for: {yaml_str(required_for)}")
    lines += ["---", "", f"# {label}", "",
              "Temporary request created by Input Cards. Viewing this skill opens Hermes's masked secret",
              "prompt for the variable above. Run `input_card.py finish` afterwards to remove it.", ""]
    (d / "SKILL.md").write_text("\n".join(lines), encoding="utf-8")
    return slug(name)


def remove_request_skill(name: str, home: Path) -> bool:
    d = request_skill_dir(name, home)
    root = (home / "skills" / REQUEST_DIR).resolve()
    if d.is_dir() and d.resolve().parent == root:
        shutil.rmtree(d)
        try:
            root.rmdir()  # only succeeds when no other request is pending
        except OSError:
            pass
        return True
    return False


# ---------------------------------------------------------------- rendering
KEY_I = ('<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" '
         'stroke-linecap="round" stroke-linejoin="round"><circle cx="7.5" cy="12" r="3.5"/><path d="M11 12h10M17 12v3M20 12v2"/></svg>')
SHIELD_I = ('<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" '
            'stroke-linejoin="round"><path d="M12 3 5 6v5c0 4.4 3 8.3 7 10 4-1.7 7-5.6 7-10V6z"/></svg>')
LOCK_I = ('<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" '
          'stroke-linejoin="round"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>')
TOGGLE = ('<span class="tg" aria-hidden="true">'
          '<svg class="t-open" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="m7 9 5-5 5 5M7 15l5 5 5-5"/></svg>'
          '<svg class="t-close" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="m7 4 5 5 5-5M7 20l5-5 5 5"/></svg></span>')

CSS = """
.ic-card{--fg:var(--foreground,#f2f2f2);--mfg:var(--muted-foreground,#9a9a9f);
 --bg:color-mix(in srgb,var(--card,transparent) 92%,var(--fg) 8%);
 max-width:560px;box-sizing:border-box;border-radius:22px;background:var(--bg);color:var(--fg);
 border:1px solid color-mix(in srgb,var(--fg) 9%,transparent);font-size:14.5px;line-height:1.45;overflow:hidden}
.ic-card *{box-sizing:border-box}
.ic-hd{display:flex;align-items:center;gap:9px;font-weight:600;font-size:14.5px}
.ic-oi{width:28px;height:28px;border-radius:8px;display:grid;place-items:center;flex:none;color:var(--mfg);
 background:color-mix(in srgb,var(--fg) 7%,transparent);box-shadow:0 0 0 1px color-mix(in srgb,var(--fg) 12%,transparent)}
.ic-pad{padding:16px 18px 14px}
.ic-t{font-weight:600;font-size:15.5px;margin:16px 0 2px}
.ic-d{color:var(--mfg);margin:0}
.ic-k{color:var(--mfg);font-size:13px;margin:16px 0 6px;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;overflow-wrap:anywhere}
.ic-f{display:flex;align-items:center;gap:9px;min-height:40px;padding:8px 12px;border-radius:10px;color:var(--mfg);
 border:1px solid color-mix(in srgb,var(--fg) 14%,transparent);background:color-mix(in srgb,var(--fg) 3%,transparent)}
.ic-f .sp{width:13px;height:13px;border-radius:50%;flex:none;border:2px solid color-mix(in srgb,var(--fg) 22%,transparent);
 border-top-color:var(--fg);animation:icspin .9s linear infinite}
@keyframes icspin{to{transform:rotate(360deg)}}
@media(prefers-reduced-motion:reduce){.ic-f .sp{animation:none}}
.ic-ft{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-top:16px;color:var(--mfg);font-size:13px}
.ic-ft .sh{display:inline-flex;align-items:center;gap:6px;min-width:0}
.ic-st{flex:none;padding:8px 18px;border-radius:999px;font-size:14px;color:var(--mfg);
 background:color-mix(in srgb,var(--fg) 8%,transparent)}
.ic-help{color:inherit;text-decoration:underline;text-underline-offset:2px}
details.ic-card>summary{list-style:none;cursor:pointer;display:flex;align-items:center;gap:10px;padding:16px 20px;min-width:0}
details.ic-card>summary::-webkit-details-marker{display:none}
details.ic-card>summary .mn{font-weight:600;font-size:16px;flex:none}
details.ic-card>summary .st{color:var(--mfg);flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
details.ic-card .body{padding:4px 22px 20px}
details.ic-card .body .ic-t{margin-top:4px}
.tg{width:28px;height:28px;border-radius:999px;display:grid;place-items:center;flex:none;margin:-4px -6px -4px 0;
 color:var(--mfg);transition:opacity .15s ease,background-color .15s ease,color .15s ease}
.tg svg{grid-area:1/1}details.ic-card[open] .t-open,details.ic-card:not([open]) .t-close{display:none}
details.ic-card>summary .tg:hover{background:color-mix(in srgb,var(--fg) 10%,transparent);color:var(--fg)}
@media(hover:hover) and (pointer:fine){.tg{opacity:0}details.ic-card:hover .tg,details.ic-card>summary:focus-visible .tg{opacity:1}}
details.ic-card>summary:focus-visible{outline:2px solid var(--fg);outline-offset:-2px;border-radius:22px}
"""

# Hermes inline previews size from documentElement.scrollHeight and only grow. Report the card's real
# height with the documented inline-preview size message (host's own token) so a collapsed pill leaves
# no gap. Outside a Hermes preview no token exists and nothing is sent. This is the card's only message.
FIT_JS = """<script>(function(){
function tok(){for(const s of document.scripts){const m=/var t=("[^"]+")/.exec(s.textContent||'');
 if(m&&/hermes-inline-preview-size/.test(s.textContent))return JSON.parse(m[1]);}return null}
function fit(){const t=tok(),el=document.querySelector('.ic-card');if(!t||!el)return;
 const h=Math.ceil(el.getBoundingClientRect().bottom+scrollY+2);
 if(Math.abs(innerHeight-Math.max(120,h))>2)parent.postMessage({type:'hermes-inline-preview-size',token:t,height:h},'*')}
addEventListener('load',()=>{fit();[100,300,700,1500].forEach(ms=>setTimeout(fit,ms))});addEventListener('resize',()=>setTimeout(fit,50));
document.addEventListener('toggle',()=>{requestAnimationFrame(fit);setTimeout(fit,250)},true);
if(window.ResizeObserver){const ro=new ResizeObserver(()=>fit());const go=()=>{const el=document.querySelector('.ic-card');el&&ro.observe(el)};
 document.readyState==='loading'?addEventListener('DOMContentLoaded',go):go()}
})()</script>"""


def render(state: str, name: str, label: str, desc: str = "", help_url: str = "") -> str:
    check_name(name)
    label = clean_text(label, "label", required=True)
    desc = clean_text(desc, "description") or f"Paste your {label} here. It's saved securely and never shows up in chat."
    help_url = check_url(help_url)
    head = f'<span class="ic-oi">{KEY_I}</span>'
    if state == "waiting":
        help_html = (f' <a class="ic-help" href="{E(help_url)}" target="_blank" rel="noopener">Where to find it</a>'
                     if help_url else "")
        return f"""<style>{CSS}</style>
<div class="ic-card ic-pad" data-state="waiting" role="group" aria-label="{E(label)} request">
 <div class="ic-hd">{head}Secrets</div>
 <div class="ic-t">{E(label)}</div>
 <p class="ic-d">{E(desc)}{help_html}</p>
 <div class="ic-k">{E(name)}</div>
 <div class="ic-f" role="status"><span class="sp" aria-hidden="true"></span>{LOCK_I}<span>Enter it in Hermes's secure prompt</span></div>
 <div class="ic-ft"><span class="sh">{SHIELD_I}Stored securely, never shown to your Bot</span><span class="ic-st">Waiting</span></div>
</div>{FIT_JS}"""
    if state in ("saved", "skipped"):
        status = "Saved" if state == "saved" else "Skipped"
        detail = ("Saved securely and kept private" if state == "saved"
                  else "Nothing was saved. Ask again whenever you're ready.")
        return f"""<style>{CSS}</style>
<details class="ic-card" data-state="{state}"><summary>{head}<span class="mn">Secrets</span><span class="st">{status} \u00b7 {E(label)}</span>{TOGGLE}</summary>
 <div class="body"><div class="ic-t">{E(label)}</div><p class="ic-d">{detail}</p></div>
</details>{FIT_JS}"""
    raise InputCardError("state must be waiting, saved or skipped")


def write_card(text: str, out: str | None, name: str, state: str) -> str:
    path = Path(out) if out else Path.cwd() / f"input-card-{name.lower()}-{state}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return str(path.resolve())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Input Cards: secure secret requests with status cards")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for cmd in ("request", "finish", "status"):
        p = sub.add_parser(cmd)
        p.add_argument("name")
        if cmd != "status":
            p.add_argument("--label", required=True)
            p.add_argument("-o", "--out")
        if cmd == "request":
            p.add_argument("--desc", default="")
            p.add_argument("--help-url", default="")
            p.add_argument("--for", dest="required_for", default="")
    r = sub.add_parser("render")
    r.add_argument("--state", required=True, choices=["waiting", "saved", "skipped"])
    r.add_argument("--name", required=True)
    r.add_argument("--label", required=True)
    r.add_argument("--desc", default="")
    r.add_argument("--help-url", default="")
    r.add_argument("-o", "--out")
    a = ap.parse_args(argv)
    home = hermes_home()
    try:
        if a.cmd == "render":
            out = write_card(render(a.state, a.name, a.label, a.desc, a.help_url), a.out, a.name, a.state)
            result = {"ok": True, "card": out}
        else:
            name = check_name(a.name)
            if a.cmd == "status":
                result = {"ok": True, "name": name, "set": is_set(name, home)}
            elif a.cmd == "request":
                label = clean_text(a.label, "label", required=True)
                desc = clean_text(a.desc, "description")
                help_url = check_url(a.help_url)
                required_for = clean_text(a.required_for, "required_for")
                if is_set(name, home):
                    result = {"ok": False, "name": name, "already_set": True,
                              "message": f"{name} is already set. Hermes only prompts for missing values. "
                                         "Ask the user before replacing it; to replace, they remove the old "
                                         "value from the profile .env (or Settings), then request again."}
                else:
                    skill = write_request_skill(name, label, desc, help_url, required_for, home)
                    out = write_card(render("waiting", name, label, desc, help_url), a.out, name, "waiting")
                    result = {"ok": True, "name": name, "skill": skill, "card": out,
                              "next": f"Show the card with ::preview, then call skill_view(name='{skill}') to open "
                                      f"Hermes's masked prompt, then run finish {name}."}
            else:  # finish
                label = clean_text(a.label, "label", required=True)  # validate before touching files
                removed = remove_request_skill(name, home)
                saved = is_set(name, home)
                state = "saved" if saved else "skipped"
                out = write_card(render(state, name, label), a.out, name, state)
                result = {"ok": True, "name": name, "saved": saved, "request_removed": removed, "card": out}
    except InputCardError as e:
        result = {"ok": False, "error": str(e)}
        print(json.dumps(result))
        return 2
    print(json.dumps(result))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
