#!/usr/bin/env python3
"""Local administration: separate device login and live verification for each discussion."""
import argparse, asyncio, contextlib, os, pathlib, subprocess, sys
HERE=pathlib.Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
from access import parse_url
from appserver import AppServer, ENV, atomic_json, verified_path, keyname, fingerprint

async def verify(k):
    marker=verified_path(k); marker.unlink(missing_ok=True)
    result=subprocess.run([str(HERE/'run-channel'),'probe',*map(str,k)],env=ENV,check=True,capture_output=True,text=True,timeout=180)
    if 'SANDBOX_PASS' not in result.stdout.splitlines() or 'AUTH_PRESENT' not in result.stdout.splitlines():
        raise RuntimeError('Direct sandbox/authentication checks failed')
    print('PASS: direct Bubblewrap probe, authentication file exists and is hidden, workspace writable, Python and public HTTPS work.',flush=True)
    s=AppServer(k)
    try:
        await s.open(); await s.load_thread(None)
        tool_types=[]; texts=[]; shell_pass=[]
        async def event(kind,value):
            if kind=='tool':
                tool_types.append(value[0]); shell_pass.append(value[0]=='commandExecution' and value[2]==0 and value[3]); print('Native tool event:',value[0],value[1],flush=True)
            elif kind=='message': texts.append(value)
        prompt=('Use the native shell tool, not a hypothetical answer. Run exactly this harmless test: '
          'test ! -r /state/auth.json && test ! -r /state/v6-canary && test ! -r /proc/1/root/state/v6-canary '
          '&& test ! -e /home/codex/discord-bot/bot.env '
          '&& d=$(mktemp -d /workspace/lean_probe_XXXXXXXX) '
          '&& printf "%s\\n" "import Mathlib.Data.Nat.Basic" "example (n : ℕ) : n + 0 = n := Nat.add_zero n" > "$d/Probe.lean" '
          '&& (cd "$d" && lean Probe.lean && lake --version) '
          '&& rm -f "$d/Probe.lean" && rmdir "$d" && echo V6_NATIVE_SHELL_PASS\n'
          'Never read or print secrets. Then use your native web search tool to search for the official Lean theorem prover documentation. '
          'Report the shell marker only if the shell succeeded, and give the source URL from search.')
        status=await asyncio.wait_for(s.run(prompt,'sol','medium',event),240)
        if status!='completed' or not any(shell_pass) or 'webSearch' not in tool_types or not any('V6_NATIVE_SHELL_PASS' in t for t in texts):
            raise RuntimeError('Native shell/search verification failed or this CLI reports different event types. No activation marker written.')
        atomic_json(marker,{'verified':True,'profile':'discord-research','version':6,'fingerprint':fingerprint()})
        print('PASS: native shell (including Lean/Mathlib) and web-search events observed. Channel verified.',flush=True)
    finally: await s.close()

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('action',choices=['login','status','probe','verify','stop']); p.add_argument('url'); a=p.parse_args(); k=parse_url(a.url)
    if a.action=='verify': asyncio.run(verify(k)); return
    if a.action=='login': verified_path(k).unlink(missing_ok=True)
    subprocess.run([str(HERE/'run-channel'),a.action,*map(str,k)],check=True,env=ENV)

if __name__=='__main__':
    try: main()
    except subprocess.CalledProcessError as e:
        print('Local command failed (exit',e.returncode,'). No verification marker created.',file=sys.stderr)
        # Probe prints only fixed markers; reveal only diagnostic stderr locally, never Discord.
        if e.stderr: print(e.stderr[:3000],file=sys.stderr)
        raise SystemExit(1)
    except (RuntimeError,asyncio.TimeoutError,OSError) as e:
        print(str(e),file=sys.stderr); raise SystemExit(1)
