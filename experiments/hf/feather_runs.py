"""Featherless-only pilot gate, forecasts and private reporting."""

import asyncio, json, statistics as stats, time
from pathlib import Path
import protocol, report, routes
from ledger import Halt, write
from feather import ROOT, GLOBAL, billing, totals


def summarize(root=ROOT):
    requests = report.snapshot(root / "ledger.db")
    rows, summary = report.fresh(root, protocol.scenario_ids(), requests)
    dest = root / "reports"
    dest.mkdir(exist_ok=True)
    report.table(dest / "fresh_labels.csv", rows, report.FRESH_FIELDS)
    write(
        dest / "summary.json",
        dict(
            provider="featherless-ai", runs=summary, usage=report.accounting(requests)
        ),
    )


def plan(ctx, n, width):
    log = ctx.ledger
    db = log.db
    completed = db.execute(
        "select latency,cost from requests where role='D' and state='ok' order by started"
    ).fetchall()
    remaining = (
        432
        - db.execute(
            "select count(*) from requests where role='D' and id like ?", (f"f/{n}/%",)
        ).fetchone()[0]
    )
    latency = max(
        stats.mean(r[0] for r in group) for group in (completed, completed[-80:])
    )
    cost = max(
        stats.mean(r[1] for r in group) for group in (completed, completed[-80:])
    )
    judges = [
        r[0]
        for r in db.execute(
            "select cost from requests where role in ('A','B') and state='ok'"
        )
    ]
    # Allow two parser-specific judge pairs per scenario, double observed token costs.
    projected = 2 * remaining * (cost + max(stats.mean(judges or [0]), 300000))
    # Do not admit an extension based on a nominal rate faster than delivered.
    seconds = 1.35 * remaining * latency / width + max(r[0] for r in completed) + 90
    if n > 1:
        prev = db.execute(
            "select min(started),max(started+latency) from requests where phase='featherless' and role='D' and id like ?",
            (f"f/{n - 1}/%",),
        ).fetchone()
        if prev[0]:
            seconds = max(seconds, 1.15 * (prev[1] - prev[0]))
    left = ctx.deadline - ctx.margin - time.time()
    fits = (
        seconds < left
        and log.spent() + projected < ctx.limit
        and log.global_spend() + projected + 1_000_000_000 < log.cap
    )
    log.event(
        "admission",
        run=n,
        width=width,
        seconds=seconds,
        safe_time=left,
        projected_usd=projected / 1e9,
        fits=fits,
    )
    return fits


async def collect(ctx, worker):
    log = ctx.ledger
    db = log.db
    pilot = db.execute(
        "select data from events where kind='pilot_end' order by ts desc limit 1"
    ).fetchone()
    if not pilot or not json.loads(pilot[0])["ok"]:
        raise Halt("pilot failed")
    if db.execute(
        "select count(*) from requests where state!='ok' or (role='D' and coalesce(reasoning,0)<=0)"
    ).fetchone()[0]:
        raise Halt("pilot incomplete or no reported reasoning")
    width = 3
    worker.gates(ctx, width, 2, 2)
    for n in range(1, 5):
        main_runs = log.shared.execute(
            "select count(distinct substr(id,3,1)) from requests where role='D' and id like 'f/%'"
        ).fetchone()[0]
        if n + main_runs > 5 or not plan(ctx, n, width):
            break
        todo = iter(protocol.scenario_ids())
        running = set()
        count = 0
        errors = 0
        last = time.time()
        blocked = False
        while True:
            while not blocked and len(running) < max(3, width // 2):
                sid = next(todo, None)
                if sid is None:
                    break
                running.add(asyncio.create_task(worker.scenario(ctx, n, sid)))
            if not running:
                break
            ready, running = await asyncio.wait(
                running, timeout=20, return_when=asyncio.FIRST_COMPLETED
            )
            for task in ready:
                result = task.result()
                count += 1
                errors += bool(result["error"])
                if errors:
                    blocked = True
                if count in (3, 9, 18, 36, 72) and not blocked:
                    if not ctx.throttled:
                        target = 4 if width == 3 else min(12, width + 2)
                        for _ in range(target - width):
                            ctx.gates["D"].release()
                        width = target
                    ctx.throttled.clear()
                    log.event("width", parallel=width)
            if time.time() - last > 45:
                billing(ctx)
                last = time.time()
                log.event("progress", run=n, count=count, totals=totals(ctx))
                summarize()
                if time.time() >= ctx.deadline - ctx.margin:
                    blocked = True
        log.event("run_end", run=n, scenarios=count, errors=errors)
        summarize()
        billing(ctx)
        if blocked or count != 108:
            break
        routes.catalog()


if __name__ == "__main__":
    summarize()
