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
    if not {'SANDBOX_PASS', 'AUTH_PRESENT', 'PASS: private procfs', 'PASS: protected state and environment inaccessible'}.issubset(result.stdout.splitlines()):
        raise RuntimeError('Direct sandbox/authentication checks failed')
    print('PASS: direct Bubblewrap probe, private procfs, authentication file exists and is hidden, workspace writable, Python and public HTTPS work.',flush=True)
    s=AppServer(k)
    try:
        await s.open(); await s.load_thread(None)
        tool_types=[]; shell_pass=[]
        async def event(kind,value):
            if kind=='tool':
                tool_types.append(value[0])
                if value[0]=='commandExecution':
                    passed = value[1]=='completed' and value[2]==0 and value[3] is True
                    shell_pass.append(passed)
                    print('Native shell:',value[1], 'exit=',value[2], 'probe marker=',passed,flush=True)
                else:
                    print('Native tool event:',value[0],value[1],flush=True)
        # The model invokes a fixed, immutable image-side program rather than
        # assembling a multi-step shell expression itself. The program checks
        # credential isolation, compiles a Mathlib proof and builds a LaTeX PDF.
        prompt=('Use your native shell tool to run exactly the single command '
          '/usr/local/bin/codex-discord-lean-probe (no arguments). '
          'Do not substitute a different command, create the marker yourself, or read any credentials. '
          'Then use your native web search tool to search for the official Lean theorem prover documentation. '
          'Report the shell result and the source URL from search.')
        status=await asyncio.wait_for(s.run(prompt,'sol','medium',event),240)
        # Require the actual successful command output, not a model's claim.
        # A missing marker in the final prose is not a failed machine check.
        if status!='completed' or not any(shell_pass) or 'webSearch' not in tool_types:
            raise RuntimeError(f'Native verification failed: turn={status}, shell probe={any(shell_pass)}, '
                               f'web search={"webSearch" in tool_types}. No activation marker written.')
    finally: await s.close()
    # Publishing the marker lets the bridge launch a new session immediately.
    atomic_json(marker,{'verified':True,'profile':'discord-research','version':6,'fingerprint':fingerprint()})
    print('PASS: native shell (including Lean/Mathlib and LaTeX) and web-search events observed. Channel verified.',flush=True)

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
