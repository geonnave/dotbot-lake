"""Build deck.html (IETF 127 hackathon, site style). Content lives in SLIDES below."""
import os

HERE = os.path.dirname(os.path.abspath(__file__))

# DotBot glyph, same geometry as web/site/app.js (dotbot-v3, mm around the photodiode)
def P(x, y): return (x - 75, y - 71)
OUTLINE = [P(118, 60.5), P(122, 60.5), P(122, 98.5), P(103.5, 98.5), P(103.5, 147.5), P(46.5, 147.5),
           P(46.5, 98.5), P(28, 98.5), P(28, 60.5), P(32, 60.5), P(33, 59.5), P(33, 52.5), P(117, 52.5), P(117, 59.5)]
AX = P(75, 124.5)
def rect(cx, cy, w, l): return [(cx - w/2, cy - l/2), (cx + w/2, cy - l/2), (cx + w/2, cy + l/2), (cx - w/2, cy + l/2)]
WHEELS = [rect(AX[0] - 39, AX[1], 17.5, 43), rect(AX[0] + 39, AX[1], 17.5, 43)]
pts = lambda poly: " ".join(f"{x},{y}" for x, y in poly)

def bot(size, body="var(--ok)", led=None, glow=True, label=None, sub=None, subc=None):
    led = led or body
    g = (f'<circle r="16" fill="{led}" opacity=".22"/>' if glow else "")
    s = (f'<svg class="bot" viewBox="-56 -27 112 112" width="{size}" height="{size}">'
         + "".join(f'<polygon points="{pts(w)}" fill="var(--tyre)" stroke="rgba(0,0,0,.45)" stroke-width="1.2"/>' for w in WHEELS)
         + f'<polygon points="{pts(OUTLINE)}" fill="{body}" stroke="rgba(0,0,0,.45)" stroke-width="1.2" stroke-linejoin="round"/>'
         + f'<circle cx="{AX[0]}" cy="{AX[1]}" r="2.2" fill="#fff" stroke="rgba(0,0,0,.7)" stroke-width="1"/>'
         + g + '<circle r="7.6" fill="rgba(0,0,0,.7)"/>'
         + f'<circle r="5.6" fill="{led}" stroke="rgba(255,255,255,.95)" stroke-width="2"/></svg>')
    if label:
        s = (f'<div class="botl">{s}<b class="mono">{label}</b>'
             + (f'<span style="color:{subc or "var(--muted)"}">{sub}</span>' if sub else "") + '</div>')
    return s

LAKE = '<b class="lk">LAKE</b>'

def slide(n, kicker, title, body, cls=""):
    return (f'<section class="slide {cls}"><header class="sh"><span class="kick mono">{kicker}</span>'
            f'<h2>{title}</h2></header>{body}<footer class="sf"><span>DotBots in the {LAKE}</span>'
            f'<span class="mono">{n}/9</span></footer></section>')

SLIDES = []

# 1 title
SLIDES.append(f'''<section class="slide title">
<div class="t-left">
  <div class="kick mono">IETF 127 hackathon · LAKE WG</div>
  <h1>DotBots<br>in the <b class="lk">LAKE</b></h1>
  <p class="lede">The {LAKE} handshake (EDHOC, RFC 9528) on a swarm of robots, over the air.</p>
  <div class="who"><b>Geovane Fedrecheski</b><span class="mono">geovane.fedrecheski@inria.fr</span></div>
  <div class="where mono">San Francisco · November 2026</div>
</div>
<div class="t-right">
  <div class="grid-bg"></div>
  <div class="trio">{bot(230, "var(--ok)")}{bot(230, "var(--run)")}{bot(230, "var(--msg-up)")}</div>
  <div class="logos"><img src="img/inria.png" style="height:38px"><img src="img/lakelogo.png" style="height:64px"></div>
</div></section>''')

# 2 context
SLIDES.append(slide(2, "Context", "A testbed of up to <em>1,000</em> robots",
f'''<div class="ctx">
  <figure class="photo"><img src="img/swarm.jpg"></figure>
  <div class="ctx-r">
    <div class="big">1,000</div><div class="muted">DotBots in the Inria testbed</div>
    <p class="say">We want IETF protocols to run on <b>all of them</b>.</p>
    <div class="pill mono">pydotbot.readthedocs.io</div>
  </div></div>'''))

# 3 problem
SLIDES.append(slide(3, "Problem", "From one robot to a swarm",
f'''<div class="cols3">
  <div class="card">
    <div class="tag mono">IETF 126 · Vienna</div>
    <h3>One robot, loopback</h3>
    <div class="mini">{bot(70, "var(--idle)", "var(--ok)")}<div class="loop mono">Initiator ⇄ Responder<br><span class="muted">inside one sandbox</span></div></div>
    <div class="stat"><b>813</b> ms</div>
  </div>
  <div class="arrow">→</div>
  <div class="card hl">
    <div class="tag mono">IETF 127 · now</div>
    <h3>A swarm, over the air</h3>
    <div class="mini">{bot(56, "var(--run)")}{bot(56, "var(--run)")}{bot(56, "var(--run)")}</div>
    <p class="muted">each robot with <b style="color:var(--text)">its own key</b></p>
  </div>
</div>
<div class="why"><span class="tag mono">why</span> A charging station must know <b>which robot</b> is charging, to bill it. Next step: <b>ELA</b> (lake-authz).</div>'''))

# 4 approach
PIPE = "".join(f'<div class="step{c}"><b>{a}</b><span>{b}</span></div>' + ('<i>→</i>' if i < 3 else '')
               for i, (a, b, c) in enumerate([("device id", "8 B", ""), ("HKDF", "demo secret", ""),
                                              ("P-256 key", "", " p"), ("CRED_I", "kid = device id", " p")]))
LEDS = "".join(f'<div class="led"><span style="background:{c};box-shadow:0 0 18px {c}"></span><b>{n}</b></div>'
               for c, n in [("var(--msg-up)", "idle"), ("var(--run)", "handshake"), ("var(--ok)", "OK"), ("var(--err)", "fail")])
SLIDES.append(slide(4, "Approach", "Every robot is a LAKE Initiator",
f'''<div class="roles">
  <div class="role p"><span class="mono">robot</span><b>Initiator</b><small>lakers (Rust), in the TrustZone sandbox</small><code>$ cargo add lakers</code></div>
  <div class="role o"><span class="mono">server</span><b>Responder</b><small>lakers-python backend</small><code>$ pip install lakers-python</code></div>
</div>
<div class="lbl mono">per-robot identity</div>
<div class="pipe">{PIPE}<i>→</i><div class="step g"><b>server check</b><span>kid == radio address</span></div></div>
<div class="row2">
  <div><div class="lbl mono">one click</div><div class="runbtn">Run all</div><small class="muted">from the live web page</small></div>
  <div><div class="lbl mono">robot LED</div><div class="leds">{LEDS}</div></div>
</div>'''))

# 5 architecture
SLIDES.append(slide(5, "Architecture", "From robot to browser",
f'''<div class="arch">
  <div class="swarm">{bot(64, "var(--run)")}{bot(64, "var(--run)")}{bot(64, "var(--run)")}<small class="mono">3 DotBots · Initiators</small></div>
  <div class="link"><span>Mari radio</span></div>
  <div class="node">gateway<small>USB</small></div>
  <div class="link"></div>
  <div class="node">broker<small>MQTT / TLS</small></div>
  <div class="link"></div>
  <div class="node o">LAKE Responder<small>lakers-python</small></div>
  <div class="link"></div>
  <div class="node">live page<small>browser</small></div>
</div>
<div class="seq">
  <div class="seqh"><span class="p">Robot (Initiator)</span><span class="o">Server (Responder)</span></div>
  <div class="msg r"><span class="mono">message_1</span><b>37 B</b></div>
  <div class="msg l"><span class="mono">message_2</span><b>45 B</b></div>
  <div class="msg r"><span class="mono">message_3</span><b>28 B</b></div>
  <div class="msg l"><span class="mono">message_4</span><b>9 B</b></div>
</div>'''))

# 6 results
BARS = [("self-test, 1 robot", 813, None, "var(--idle)", "813 ms"),
        ("robot crypto", 405, None, "var(--run)", "~405 ms"),
        ("server side", 700, 1100, "#f59e0b", "0.7 to 1.1 s"),
        ("robot end to end", 1500, 2000, "var(--ok)", "1.5 to 2.0 s")]
K = 0.2
bars = ""
for name, lo, hi, c, v in BARS:
    rng = f'<div class="rng" style="left:{lo*K}px;width:{(hi-lo)*K}px;border-color:{c}"></div>' if hi else ""
    bars += (f'<div class="bar"><span class="bn">{name}</span><div class="bt"><div class="bf" style="width:{lo*K}px;background:{c}"></div>{rng}'
             f'<b class="bv mono" style="left:{(hi or lo)*K + 10}px">{v}</b></div></div>')
ticks = "".join(f'<span style="left:{t*K}px">{t if t else 0}</span>' for t in (0, 500, 1000, 1500, 2000))
SLIDES.append(slide(6, "Results", "A full handshake in <em>under 2 s</em>",
f'''<div class="res">
  <div class="res-l">
    <div class="chart">{bars}<div class="axis">{ticks}<em>ms</em></div></div>
    <div class="facts">
      <div><b class="mono">96 ms</b><span>key derivation</span></div>
      <div><b class="mono">3</b><span>robots</span></div>
      <div><b class="mono">kid</b><span>= radio address</span></div>
      <div><b class="mono">29 s</b><span>OTA flash, 47 KB</span></div>
    </div>
  </div>
  <figure class="photo tall"><img src="img/photo-sf.jpg"><figcaption>measured on DotBots, 15 Nov 2026</figcaption></figure>
</div>'''))

# 7 charging zone (new)
SLIDES.append(slide(7, "New · live on the site", "Charging zone: who is charging?",
f'''<div class="cz">
  <div class="arena">
    <div class="zone"><span class="zl mono">⚡ Charging station</span>
      <div class="zbots">{bot(120, "var(--ok)", label="8D1B", sub="charging, billed to 8D1B", subc="var(--ok)")}
      {bot(120, "var(--err)", label="7C0C", sub="authenticated, refused", subc="var(--err)")}</div>
    </div>
    <div class="tray">{bot(84, "var(--msg-up)", label="A461", sub="idle")}<span class="drag mono">drag in →</span></div>
  </div>
  <ol class="cz-steps">
    <li><b>Drag</b> a robot into the zone</li>
    <li>It runs the <b class="lk">LAKE</b> handshake</li>
    <li><span class="dot" style="background:var(--ok)"></span><b>Allowed</b>: green, billed to its id</li>
    <li><span class="dot" style="background:var(--err)"></span><b>Not on the list</b>: authenticated but refused, flagged as an intrusion</li>
    <li class="muted">Positions are simulated by drag for now. Lighthouse positions next.</li>
  </ol>
</div>'''))

# 8 live page
SLIDES.append(slide(8, "Live page", "Press Run, watch them go <em style=\"color:var(--run)\">purple</em>, then <em style=\"color:var(--ok)\">green</em>",
f'''<div class="fin">
  <div class="fin-l">
    <figure class="shot"><img src="img/live.png"></figure>
    <div class="shots2"><figure class="shot s2"><img src="img/shot-seq.png"></figure><p class="muted">Swarm view with the 3 live robots, and a Sequence view with every byte on the air. <b style="color:var(--text)">?demo=1</b> replays 5 simulated robots.</p></div>
  </div>
  <div class="fin-r">
    <div class="qr qrbig"><img src="img/qr-live.png" style="width:300px;height:300px"><b>try it live</b><span class="mono">dotbot-lake.fedrecheski.com</span></div>
  </div>
</div>'''))

# 9 final
SLIDES.append(slide(9, "Final", "LAKE runs on a robot swarm",
f'''<div class="fin">
  <div class="fin-l">
    <div class="concl big2"><b>Over the air</b>, in <b>under 2 s</b>.</div>
    <div class="lbl mono" style="margin-top:34px">next steps</div>
    <div class="nexts">
      <div class="ns"><b>1</b><span>Charging zone</span><small>with Lighthouse positions</small></div><i>→</i>
      <div class="ns p"><b>2</b><span>ELA</span><small>lake-authz, enrollment</small></div><i>→</i>
      <div class="ns"><b>3</b><span>10 · 100 · 1000</span><small>DotBots</small></div>
    </div>
    <div class="fund">Want to test your protocol on the testbed?<br>Send me a message!<br><span class="mono">geovane.fedrecheski@inria.fr</span></div>
  </div>
  <div class="fin-r" style="flex-basis:260px">
    <div class="qr"><img src="img/qr-dotbots.png" style="width:150px;height:150px"><b>DotBots</b><span class="mono">pydotbot.readthedocs.io</span></div>
    <div class="qr"><img src="img/qr-lakers.png" style="width:150px;height:150px"><b>lakers</b><span class="mono">github.com/lake-rs/lakers</span></div>
  </div>
</div>'''))

CSS = open(os.path.join(HERE, "deck.css")).read()
html = f'''<!doctype html><html lang="en" data-theme="light"><head><meta charset="utf-8">
<title>DotBots in the LAKE</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=IBM+Plex+Sans:wght@400;500;600;700&display=swap">
<style>{CSS}</style></head><body>{"".join(SLIDES)}</body></html>'''
open(os.path.join(HERE, "deck.html"), "w").write(html)
print("ok", len(SLIDES))
