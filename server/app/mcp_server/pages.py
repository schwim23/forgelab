"""The two small pages a person sees while connecting an AI client."""

from __future__ import annotations

from html import escape

from starlette.responses import HTMLResponse

STYLE = """
:root{color-scheme:light dark;--bg:#f6f5f2;--card:#fff;--ink:#1b1b1a;--soft:#62605a;--line:#dddad2}
@media (prefers-color-scheme:dark){:root{--bg:#121211;--card:#1d1d1b;--ink:#f2f0ea;--soft:#a5a29a;--line:#35342f}}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;padding:20px;background:var(--bg);color:var(--ink);
font:17px/1.5 -apple-system,system-ui,sans-serif}
main{width:100%;max-width:420px;background:var(--card);border:1px solid var(--line);border-radius:16px;padding:28px}
h1{font-size:24px;line-height:1.25;margin:0 0 12px}p,ul{margin:0 0 16px}ul{padding-left:20px}
dl{margin:0 0 20px;padding:12px 0;border:solid var(--line);border-width:1px 0;font-size:15px}
dt{color:var(--soft)}dd{margin:0 0 8px;overflow-wrap:anywhere}dd:last-child{margin:0}
button{width:100%;min-height:48px;border-radius:10px;font:600 17px -apple-system,system-ui,sans-serif;cursor:pointer}
.go{background:var(--ink);color:var(--card);border:0;margin-bottom:10px}
.no{background:none;color:var(--ink);border:1px solid var(--line)}
button:focus-visible{outline:3px solid #3b82f6;outline-offset:2px}
"""


def _page(title: str, body: str, status: int = 200, forms_to: str = "") -> HTMLResponse:
    html = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{escape(title)}</title>'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><style>{STYLE}</style></head>'
            f"<body><main><h1>{escape(title)}</h1>{body}</main></body></html>")
    return HTMLResponse(html, status, headers={
        "Cache-Control": "no-store",
        # A browser also checks where a form's answer redirects to, hence forms_to.
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
                                   f"frame-ancestors 'none'; form-action {forms_to or chr(39) + 'none' + chr(39)}",
        "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin"})


def consent(request_id: str, csrf: str, name: str, who: str, back_to: str, forms_to: str) -> HTMLResponse:
    return _page(f"Let {name} use your Forge Lab?", f"""
<p>It will be able to read:</p>
<ul><li>your workouts, and how they felt</li><li>your goals, equipment and body weight</li>
<li>your resting heart rate, heart rate variability and VO2 max, if you connected Apple Health</li>
<li>your coach’s notes</li></ul>
<p>And when you ask it to:</p>
<ul><li>build you a workout, and save it</li><li>save an equipment profile, which everyone in your household can
use</li></ul>
<p>It can’t change or delete your workouts, goals or anything else.</p>
<dl><dt>Who’s asking</dt><dd>{escape(who)}</dd><dt>Sends you back to</dt><dd>{escape(back_to)}</dd></dl>
<form method="post" action="/oauth/consent">
<input type="hidden" name="request" value="{escape(request_id)}"><input type="hidden" name="csrf" value="{escape(csrf)}">
<button class="go" name="answer" value="yes">Continue with Apple</button>
<button class="no" name="answer" value="no">Cancel</button></form>""", forms_to=forms_to)


def problem(text: str, status: int) -> HTMLResponse:
    return _page("That didn’t work", f"<p>{escape(text)}</p>", status)
