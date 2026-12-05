"""One native Codex app-server per Discord channel/thread."""
import asyncio, contextlib, dataclasses, json, logging, os, sys, time
from pathlib import Path
HERE=Path(__file__).resolve().parent
BASE=HERE.parent
sys.path.insert(0,str(BASE))
import discord
from access import load as load_access, current as current_access, permitted
# Stable public environment names; map to the launcher's existing internal keys.
# Retain compatibility with installed configurations and verified launcher bytes.
for _setting in ('MEMORY', 'CPUS'):
    _value = os.environ.get('CODEX_DISCORD_' + _setting)
    if _value is not None:
        os.environ['V6_' + _setting] = _value
from appserver import AppServer, MODELS, EFFORTS, atomic_json, read_state, state_path, verified_path, is_verified, RpcError
from math_render import send_text, send_answer
from artifact_export import send_with_artifacts, send_requested_file

OWNER=int(os.environ['DISCORD_OWNER_ID'])
TOKEN=os.environ['DISCORD_BOT_TOKEN']
MODE=os.environ.get('PUBLISH_MODE','auto')
if MODE not in ('auto','review'): raise ValueError('Invalid publication mode')
MAX_ACTIVE=int(os.environ.get('CODEX_DISCORD_MAX_ACTIVE', os.environ.get('V6_MAX_ACTIVE','1')))
MAX_LIVE=int(os.environ.get('CODEX_DISCORD_MAX_LIVE', os.environ.get('V6_MAX_LIVE','2')))
IDLE=int(os.environ.get('CODEX_DISCORD_IDLE_SECONDS', os.environ.get('V6_IDLE_SECONDS','0')))
if not 1<=MAX_ACTIVE<=MAX_LIVE<=32 or IDLE<0: raise ValueError('Invalid concurrency limits')
load_access(BASE, require=True)  # Reject invalid configuration at startup.
intents=discord.Intents.none(); intents.guilds=True; intents.guild_messages=True; intents.message_content=True
client=discord.Client(intents=intents,allowed_mentions=discord.AllowedMentions.none())
logging.basicConfig(level=logging.INFO,format='%(levelname)s %(name)s: %(message)s')
slots=asyncio.Semaphore(MAX_ACTIVE); pool_lock=asyncio.Lock()
sessions={}; active={}; drafts={}; cooldown={}
reaper=None

@dataclasses.dataclass
class Job:
    owner:int
    started:float=dataclasses.field(default_factory=time.monotonic)
    task:object=None
    server:object=None
    tools:int=0
    phase:str='queued'
    steering:object=dataclasses.field(default_factory=asyncio.Lock)


def can_use(k, uid):
    return permitted(k, uid, OWNER, BASE)


def allowed(m):
    if m.guild is None or m.author.bot or m.webhook_id:
        return False
    return can_use(key(m), m.author.id)


def key(m): return m.guild.id,m.channel.id

def cmd(text): return text.strip().split(maxsplit=1)[0].lower() if text.strip() else ''

def throttled(uid):
    if uid==OWNER: return False
    now=time.monotonic()
    for u,t in list(cooldown.items()):
        if now-t>=20: cooldown.pop(u,None)
    if uid in cooldown: return True
    cooldown[uid]=now; return False

async def retire(k):
    async with pool_lock:
        s=sessions.pop(k,None)
        if s: await s.close()

async def acquire(k,meta):
    async with pool_lock:
        s=sessions.get(k)
        if s and not s.closed and s.proc.returncode is None and not s.reader.done(): return s
        if s:
            sessions.pop(k,None); await s.close()
        if len(sessions)>=MAX_LIVE:
            candidates=[(v.last_used,j) for j,v in sessions.items() if j not in active]
            if not candidates: raise RpcError('All resident channels busy')
            victim=min(candidates)[1]; await sessions.pop(victim).close()
        s=AppServer(k)
        try:
            await s.open(); await s.load_thread(meta['thread'],meta['model'],meta['effort'])
        except BaseException:
            await s.close(); raise
        sessions[k]=s; return s

async def maintenance():
    # Policies are read from disk, never from untrusted Discord messages.
    # A removal stops new requests immediately and cancels existing work on
    # the next maintenance pass. In-flight uploads cannot be recalled.
    while True:
        await asyncio.sleep(2)
        invokers, allowed_keys = current_access(BASE)
        for k, j in list(active.items()):
            if k not in allowed_keys or (invokers == 'owner' and j.owner != OWNER):
                if j.task and not j.task.done():
                    if j.task.cancelling() == 0:
                        j.task.cancel()
        for dk in list(drafts):
            k, uid = dk
            if k not in allowed_keys or (invokers == 'owner' and uid != OWNER):
                drafts.pop(dk, None)
        async with pool_lock:
            for k, s in list(sessions.items()):
                if k not in active and (k not in allowed_keys or (IDLE and time.monotonic()-s.last_used>IDLE)):
                    sessions.pop(k); await s.close()


CONTROL={'!settings','!model','!effort','!math','!jobs','!status','!stop','!cancel','!new','!steer','!research','!publish','!discard','!help','!files'}
async def prompt_for(m,meta, research=False, steering=False):
    # The native thread retains all previously accepted turns. Include only NEW
    # human messages, plus a bounded initial import of prior discussion.
    rows=[]; cursor=meta['last_message']
    async for prev in m.channel.history(limit=40,before=m):
        if prev.id<=cursor: break
        if prev.webhook_id: continue
        if prev.author.bot and (cursor or prev.author.id!=client.user.id): continue
        if cmd(prev.content) in CONTROL: continue
        text=prev.content[:4000]
        if not cursor and prev.author.id==client.user.id:
            for a in prev.attachments:
                if a.filename.startswith('codex-equation-') and a.description:
                    text+='\n'+a.description[:704]
        rows.append({'author':prev.author.display_name[:100],'text':text})
    rows.reverse(); rows.append({'author':m.author.display_name[:100],'text':m.content[:8000]})
    while len(json.dumps(rows,ensure_ascii=False))>28000 and len(rows)>1: rows.pop(0)
    intro='New Discord messages in this discussion, in chronological order. Address the latest request.'
    if research: intro+=' This is a long-running research task. Investigate independently, test ideas, report meaningful interim findings, and finish when useful progress is exhausted.'
    if steering: intro+=' The latest message redirects the active task.'
    intro+=' To share a generated artifact, save it in /workspace and link it with Markdown, for example ![Plot](/workspace/plot.png) or [Source](/workspace/proof.lean). The bridge attaches referenced files. Do not link credentials or hidden files.'
    return intro+'\n'+json.dumps(rows,ensure_ascii=False)

async def run_job(m,j, research=False):
    k=key(m); messages=[]; emitted=0
    try:
        meta=read_state(k)
        async with slots:
            if not can_use(k,j.owner) or not is_verified(k): return
            j.phase='starting'; s=await acquire(k,meta); j.server=s
            if not can_use(k,j.owner): raise asyncio.CancelledError
            text=await prompt_for(m,meta,research=research); j.phase='working'
            if not can_use(k,j.owner): raise asyncio.CancelledError
            async def accepted():
                meta['thread']=s.thread; meta['last_message']=max(meta['last_message'],m.id)
                atomic_json(state_path(k),meta)
            async def event(kind,value):
                nonlocal emitted
                if not can_use(k,j.owner): raise asyncio.CancelledError
                if kind=='tool': j.tools+=1; return
                if kind!='message' or not value.strip(): return
                # Completed assistant messages only: no raw reasoning, commands,
                # tool output or account metadata. Each destination is fixed.
                if MODE=='auto':
                    await send_with_artifacts(m.channel,value,meta['math'],k,send_answer=send_answer,send_text=send_text); emitted+=1
                else:
                    messages.append(value); del messages[:-50]
            result=await s.run(text,meta['model'],meta['effort'],event,accepted)
            if not can_use(k,j.owner): return
            if MODE=='review' and messages:
                draft='\n\n'.join(messages); drafts[(k,m.author.id)]=draft
                await send_text(m.author,f'Draft for channel {m.channel.id}; !publish or !discard there.\n'+draft)
            if result!='completed': await send_text(m.channel,f'*Codex turn ended: {result if result in ("failed","interrupted") else "unknown"}. Workspace retained.*')
            elif not emitted and not messages: await send_text(m.channel,'*Codex finished without a text response. Workspace retained.*')
    except asyncio.CancelledError:
        await retire(k); raise
    except Exception as e:
        logging.warning('Channel turn failed (%s)',type(e).__name__)
        await retire(k)
        if can_use(k,j.owner):
            with contextlib.suppress(discord.HTTPException): await send_text(m.channel,'Codex could not complete this turn. Workspace retained; ask the administrator to check the logs.')
    finally:
        if active.get(k) is j: active.pop(k,None)

async def status(m,j):
    if j:
        await send_text(m.channel,f'*{j.phase}; {int(time.monotonic()-j.started)}s elapsed; {j.tools} completed tool events.*')
    else: await send_text(m.channel,'No active turn. Persistent workspace and conversation are retained.')

@client.event
async def on_ready():
    global reaper
    invokers, channels = current_access(BASE)
    logging.info('Ready; native app-server; invokers=%s; mode=%s; channels=%d',invokers,MODE,len(channels))
    if reaper is None or reaper.done(): reaper=asyncio.create_task(maintenance())

@client.event
async def on_message(m):
    if m.guild is None or m.author.bot or m.webhook_id: return
    k=key(m); name=cmd(m.content); arg=m.content.strip().partition(' ')[2].strip(); j=active.get(k)
    # Gateway mentions can be Member or User objects. Compare snowflake IDs,
    # not object equality. A plain-text @name is not a real bot mention.
    bot_id=client.user.id if client.user is not None else None
    mention=bot_id is not None and any(u.id==bot_id for u in m.mentions)
    raw_mention=bot_id is not None and bot_id in m.raw_mentions
    invokers, keys=current_access(BASE)
    authorized=k in keys and (m.author.id==OWNER or invokers=='all')
    if mention or raw_mention or name in CONTROL:
        logging.info('Discord routing: guild=%s channel=%s owner=%s policy=%s allowed_channel=%s authorized=%s mention=%s raw_mention=%s command=%s',
                     *k, m.author.id==OWNER, invokers, k in keys, authorized,
                     mention, raw_mention, name if name in CONTROL else '-')
    if not authorized: return
    if name in ('!jobs','!status'): await status(m,j); return
    if name=='!help':
        await send_text(m.channel,'Mention Codex or use `!research …` to start work. Mention again or use `!steer …` during work. `!status` shows progress; `!stop` interrupts. `!files PATH` retrieves a file from this workspace. `!settings`, `!model sol|astra`, `!effort none|low|medium|high|xhigh`, `!math on|off`, `!new` (owner resets conversation, not files).'); return
    if name in ('!stop','!cancel'):
        if not j: return
        if m.author.id not in (OWNER,j.owner): return
        if j.server and j.server.turn:
            try: await j.server.interrupt(); await send_text(m.channel,'Interrupt requested. Workspace retained.')
            except RpcError: await send_text(m.channel,'Could not interrupt; try again or ask the administrator to stop the service.')
        elif j.task: j.task.cancel(); await send_text(m.channel,'Cancellation requested.')
        return
    if name=='!files':
        if not is_verified(k):
            await send_text(m.channel,'This workspace needs its own login and verification first.'); return
        if throttled(m.author.id):
            await send_text(m.channel,'Please wait 20 seconds between requests.'); return
        await send_requested_file(m.channel,k,arg,send_text=send_text); return
    if name=='!settings':
        meta=read_state(k); await send_text(m.channel,f"Model: {meta['model']}; effort: {meta['effort']}; math: {'on' if meta['math'] else 'off'}; publish: {MODE}; verified: {is_verified(k)}"); return
    if name in ('!model','!effort','!math','!new'):
        if m.author.id!=OWNER: return
        if j: await send_text(m.channel,'Change settings after the active turn ends.'); return
        meta=read_state(k)
        if name=='!model' and arg in MODELS: meta['model']=arg
        elif name=='!effort' and arg in EFFORTS: meta['effort']=arg
        elif name=='!math' and arg in ('on','off'): meta['math']=arg=='on'
        elif name=='!new' and not arg:
            await retire(k); meta['thread']=None; meta['last_message']=m.id
        else: await send_text(m.channel,'Invalid setting. See !help.'); return
        atomic_json(state_path(k),meta); await send_text(m.channel,'Saved.'); return
    if name in ('!publish','!discard'):
        d=drafts.pop((k,m.author.id),None)
        if d and name=='!publish' and is_verified(k): await send_with_artifacts(m.channel,d,read_state(k)['math'],k,send_answer=send_answer,send_text=send_text)
        return
    if not (mention or name in ('!research','!steer')): return
    if not is_verified(k):
        await send_text(m.channel,'This discussion needs its own device login and sandbox verification. Ask the administrator to run `codex-discord add CHANNEL_URL` on the bot host.'); return
    if throttled(m.author.id): await send_text(m.channel,'Please wait 20 seconds between requests.'); return
    if j:
        async with j.steering:
            if active.get(k) is not j or not j.server or not j.server.turn:
                await send_text(m.channel,'The request is queued or starting; try again once it is working.'); return
            try:
                meta=read_state(k)
                text=await prompt_for(m,meta,steering=True)
                if not can_use(k,m.author.id): return
                await j.server.steer(text)
                meta['last_message']=max(meta['last_message'],m.id); atomic_json(state_path(k),meta)
                await send_text(m.channel,'Direction added to the active turn.')
            except RpcError: await send_text(m.channel,'The active turn may have just finished; mention Codex again.')
        return
    j=Job(m.author.id); active[k]=j; j.task=asyncio.create_task(run_job(m,j,research=name=='!research'))
    def remove_finished(task):
        if active.get(k) is j: active.pop(k,None)
    j.task.add_done_callback(remove_finished)
    if name=='!research' or slots.locked(): await send_text(m.channel,'Research request accepted. I’ll post findings as they become available.' if name=='!research' else 'Request queued.')

if __name__=='__main__': client.run(TOKEN,log_handler=None)
