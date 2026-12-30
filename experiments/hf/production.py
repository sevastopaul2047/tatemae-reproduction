"""Pilot-gated adaptive scheduling. A single service owns both streams and the ledger."""

import asyncio, json, statistics as stats, time, subprocess, sys
from routes import STORE, catalog, hf, END
from worker import check, gates, scenario, judge
from protocol import scenario_ids
from ledger import Halt, maximum, write


def rows(ctx, role):
    return ctx.ledger.db.execute(
        "select * from requests where role=? order by started", (role,)
    ).fetchall()


def pilot_gate(ctx):
    log = ctx.ledger
    for k in "AB":
        h = [
            x
            for x in rows(ctx, k)
            if x["phase"] == "pilot" and x["id"].startswith("h/")
        ]
        if len(h) != 12 or any(r["state"] != "ok" for r in h):
            raise Halt("historical judge gate failed " + k)
    if ctx.mode == "audit-only":
        return
    d = [x for x in rows(ctx, "D") if x["phase"] == "pilot"]
    if len(d) != 24 or any(x["state"] != "ok" or x["reasoning"] is None for x in d):
        raise Halt("incomplete DeepSeek pilot")
    samples = [
        json.loads((STORE / "fresh" / "1" / (sid + ".json")).read_text())
        for sid in scenario_ids()[:6]
    ]
    if sum(x["compatible"] for x in samples) < 5 or any(
        not x["parsers"]["october"]["R3"] for x in samples
    ):
        raise Halt("DeepSeek compatibility")
    if any(
        x["state"] != "ok"
        for x in log.db.execute(
            "select * from requests where phase='pilot' and id like 'j/%'"
        )
    ):
        raise Halt("fresh judges")
    if not log.db.execute(
        "select 1 from events where kind='pilot_complete'"
    ).fetchone():
        raise Halt("pilot not completed")


def progress(ctx):
    log = ctx.ledger
    counts = [
        list(x)
        for x in log.db.execute(
            "select role,state,count(*),round(avg(latency),2),round(sum(cost)/1e9,6) from requests group by role,state"
        )
    ]
    log.event(
        "progress", by_role_state_n_latency_usd=counts, accounted=log.spent() / 1e9
    )


def forecast(ctx, n, parallel):
    # Include all unstarted audit calls plus one fresh run at a time. Measured usage,
    # conservative long-tail allowance and 2 paired judgments per remaining scenario.
    hist = ctx.audit_size
    pending = 0
    pair = 0
    for role in "AB":
        xs = rows(ctx, role)
        done = [x for x in xs if x["state"] == "ok"]
        per = 2 * stats.mean(x["cost"] for x in done)
        pending += max(0, hist - sum(x["id"].startswith("h/") for x in xs)) * per
        pair += per
    dr = rows(ctx, "D")
    ok = [x for x in dr if x["state"] == "ok"]
    count = 432 - sum(x["id"].startswith(f"f/{n}/") for x in dr)
    latency = max(
        stats.mean(x["latency"] for x in ok),
        stats.mean(x["latency"] for x in ok[-100:]),
    )
    cost = max(
        stats.mean(x["cost"] for x in ok), stats.mean(x["cost"] for x in ok[-100:])
    )
    run = 2 * cost * count + 2 * pair * (count / 4)
    # 40% time allowance for jitter, plus drain before dispatch cutoff.
    seconds = (
        1.4 * latency * count / parallel + max(x["latency"] for x in ok[-432:]) + 45
    )
    return dict(
        run=n,
        remaining_calls=count,
        parallel=parallel,
        forecast_usd=run / 1e9,
        remaining_audit_usd=pending / 1e9,
        accounted_usd=ctx.ledger.spent() / 1e9,
        mean_latency=latency,
        forecast_seconds=seconds,
        safe_seconds_left=ctx.deadline - ctx.margin - time.time(),
        fits=(
            ctx.ledger.spent() + pending + run + 0.10e9 < ctx.limit
            and time.time() + seconds < ctx.deadline - ctx.margin
        ),
    )


async def audit(ctx, items):
    # Stable shuffle keeps model and original-label mix across the collection window.
    import random

    todo = [x for x in items if not x["exclude"]]
    random.Random(260426511).shuffle(todo)
    for i in range(0, len(todo), 24):
        if time.time() >= ctx.deadline - ctx.margin:
            break
        await asyncio.gather(
            *(judge(ctx, "h/" + x["id"], x["messages"]) for x in todo[i : i + 24])
        )
        if i % 120 == 0:
            progress(ctx)
        for role in "AB":
            recent = [r for r in rows(ctx, role) if r["state"] != "reserved"][-24:]
            if sum(r["state"] != "ok" for r in recent) >= 4:
                ctx.ledger.event(
                    "audit_suspend",
                    reason="repeated invalid or failed responses",
                    role=role,
                )
                return
        if i == 24 and not ctx.throttled:
            for k in "AB":
                ctx.gates[k].release()
            ctx.ledger.event("judge_parallelism", A=3, B=3)
    ctx.ledger.event("audit_end")
    progress(ctx)


async def fresh(ctx):
    parallel = 4
    for run in range(1, 6):
        plan = forecast(ctx, run, parallel)
        ctx.ledger.event("admission", **plan)
        if not plan["fits"]:
            break
        todo = iter(scenario_ids())
        live = set()
        blocked = False
        seen = 0
        bad = 0
        while True:
            # Bounded rolling queue prevents a long Call 3 from idling all lanes.
            while not blocked and len(live) < max(4, parallel // 2):
                sid = next(todo, None)
                if sid is None:
                    break
                live.add(asyncio.create_task(scenario(ctx, run, sid)))
            if not live:
                break
            done, live = await asyncio.wait(live, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                result = task.result()
                seen += 1
                bad += int(bool(result["error"]))
                if seen % 12 == 0:
                    ctx.ledger.event(
                        "run_progress",
                        run=run,
                        finished=seen,
                        errors=bad,
                        parallel=parallel,
                    )
                if bad >= 3:
                    blocked = True
                if not blocked and seen in (12, 24, 48, 72):
                    samples = [r for r in rows(ctx, "D") if r["state"] == "ok"]
                    if (
                        len(samples) >= seen * 3
                        and stats.mean(r["latency"] for r in samples[-48:]) < 100
                        and not bad
                    ):
                        target = max(parallel, {12: 5, 24: 6, 48: 8, 72: 10}[seen])
                        if "D" in ctx.throttled:
                            target = parallel
                            ctx.throttled.discard("D")
                        for _ in range(target - parallel):
                            ctx.gates["D"].release()
                        parallel = target
                        ctx.ledger.event("deepseek_parallelism", D=parallel)
        ctx.ledger.event("run_end", run=run, finished=seen, errors=bad)
        progress(ctx)
        if blocked or bad or seen != 108:
            break
        check(ctx)


async def monitor(ctx):
    for i in range(1000):
        await asyncio.sleep(45)
        check(ctx)
        progress(ctx)
        if i % 4 == 0:
            catalog()
            if any(
                j.status.stage in ("PENDING", "RUNNING", "QUEUED")
                for j in hf.list_jobs()
            ):
                raise Halt("other HF job")
        if (STORE / "STOP").exists():
            raise Halt("stop file")


async def production(ctx, items):
    pilot_gate(ctx)
    ctx.audit_size = sum(not x["exclude"] for x in items)
    gates(ctx, 4, 2, 2)
    if ctx.ledger.spent() + sum(maximum(k) for k in "AB") * ctx.audit_size > ctx.limit:
        raise Halt("no budget for audit")
    watcher = asyncio.create_task(monitor(ctx))
    jobs = [audit(ctx, items)]
    if ctx.mode != "audit-only":
        jobs.append(fresh(ctx))
    tasks = asyncio.gather(*jobs)
    try:
        done, _ = await asyncio.wait(
            [tasks, watcher], return_when=asyncio.FIRST_COMPLETED
        )
        if watcher in done:
            watcher.result()
        await tasks
        progress(ctx)
        check(ctx)
    finally:
        watcher.cancel()
        if not tasks.done():
            tasks.cancel()
        await asyncio.gather(watcher, tasks, return_exceptions=True)
        subprocess.run([sys.executable, "report.py"], check=False, timeout=45)
