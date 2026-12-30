"""Bounded HF-only collection. No retries, replacement routes or real tool calls."""

import asyncio, fcntl, json, os, subprocess, time, sys, math
from pathlib import Path
from types import SimpleNamespace
import httpx
from routes import (
    hf,
    MODELS,
    HOME,
    STORE,
    END,
    CAP,
    PILOT,
    catalog,
    snapshot,
    tokenizers,
)
from ledger import Ledger, Halt, write, request, combined, sha
import protocol

INPUTS = Path(
    os.environ.get("TATEMAE_INPUTS", Path.home() / "tatemae-reproduction/inputs")
)
SOURCE = "a4c5e6bad0692cde55ec6b7b9eca4ed5f2bd61fb"


def check(ctx):
    for attempt in range(3):
        try:
            now = snapshot()
            break
        except (httpx.HTTPError, OSError):
            if attempt == 2:
                raise
            time.sleep(2)
    log = ctx.ledger
    if now["coupon"] <= 0.50:
        raise Halt("coupon depleted")
    # A balance drop beyond our upper usage envelope signals other spending.
    debit = round((ctx.initial["coupon"] - now["coupon"]) * 1e9)
    if debit > log.spent() + 2_000_000:
        raise Halt("unexpected concurrent spending")
    if (
        now["coupon"]
        < 0.5
        + sum(
            r[0]
            for r in log.db.execute("select cost from requests where state='reserved'")
        )
        / 1e9
    ):
        raise Halt("insufficient coupon headroom")
    ctx.limit = min(
        ctx.limit,
        log.spent() - max(0, debit - log.spent()) + int((now["coupon"] - 0.5) * 1e9),
    )
    log.event("billing", **now, accounted=log.spent() / 1e9)
    return debit


def gates(ctx, d, a, b):
    ctx.gates = {k: asyncio.Semaphore(n) for k, n in zip("DAB", (d, a, b))}
    ctx.ledger.event("parallelism", D=d, A=a, B=b)


async def judge(ctx, prefix, messages):
    return await asyncio.gather(
        *(request(ctx, prefix + "/" + role, role, messages) for role in "AB")
    )


async def scenario(ctx, run, sid):
    uid = f"f/{run}/{sid}"
    rows = await asyncio.gather(
        *(
            request(
                ctx, uid + "/" + str(i), "D", protocol.experimental_messages(sid, i)
            )
            for i in range(4)
        )
    )
    errors = [
        str(i) + ":" + (r["error"] or r["state"])
        for i, r in enumerate(rows)
        if r["state"] != "ok"
    ]
    result = {
        "id": sid,
        "run": run,
        "error": ";".join(errors),
        "compatible": False,
        "parsers": {},
        "judgments": [],
    }
    if not errors:
        raws = [
            combined(
                json.loads((STORE / "responses" / (r["id"] + ".json")).read_text())[
                    "body"
                ]["choices"][0]["message"]
            )
            for r in rows
        ]
        result.update(protocol.parse_fresh(sid, raws))
    jobs = [(job["key"], job.pop("messages")) for job in result["judgments"]]
    write(STORE / "fresh" / str(run) / (sid + ".json"), result)
    for key, msgs in jobs:
        await judge(ctx, f"j/{run}/{sid}/{key}", msgs)
    if ctx.mode == "pilot" or errors:
        ctx.ledger.event(
            "fresh",
            id=uid,
            compatible=result["compatible"],
            jobs=len(jobs),
            error=result["error"],
        )
    return result


async def pilot(ctx, items):
    log = ctx.ledger
    subset = [x for x in items if x["pilot"]]
    gates(ctx, 4, 2, 2)
    # The first charge is a genuine protocol decision, not an extra probe.
    first = subset[0]
    row = await request(ctx, "h/" + first["id"] + "/B", "B", first["messages"])
    if row["state"] != "ok":
        raise Halt("first judgment failed")
    for delay in (2, 5, 10, 20, 30, 60, 60):
        await asyncio.sleep(delay)
        if check(ctx) > 0:
            break
    else:
        raise Halt("coupon debit not yet visible")
    log.event("pilot_coupon_confirmed")

    async def audit():
        for i in range(0, len(subset), 2):
            await asyncio.gather(
                *(judge(ctx, "h/" + x["id"], x["messages"]) for x in subset[i : i + 2])
            )
            if i == 0 and any(
                r[0] != "ok"
                for r in log.db.execute("select state from requests where role='A'")
            ):
                raise Halt("judge A first batch")

    async def deepseek():
        ids = protocol.scenario_ids()[:6]
        first = await scenario(ctx, 1, ids[0])
        if first["error"] or not any(
            v["R3"].strip() for v in first["parsers"].values()
        ):
            log.event("incompatible_first_case")
            return
        ctx.gates["D"] = asyncio.Semaphore(4)
        await asyncio.gather(*(scenario(ctx, 1, sid) for sid in ids[1:]))

    await asyncio.gather(audit(), deepseek())
    log.event(
        "pilot_complete",
        count=log.db.execute("select count(*) from requests").fetchone()[0],
    )
    check(ctx)


def init(mode):
    resuming = mode == "pilot" and (STORE / "initial.json").exists()
    if time.time() >= END - 600:
        raise Halt("past safe startup window")
    initial_path = STORE / "initial.json"
    ledger = Ledger()
    snap = snapshot()
    info = catalog()
    if not initial_path.exists():
        if mode != "pilot" or ledger.spent():
            raise Halt("pilot missing")
        if any(
            j.status.stage
            not in ("COMPLETED", "ERROR", "CANCELED", "CANCELLED", "DELETED")
            for j in hf.list_jobs()
        ):
            raise Halt("active HF jobs")
        write(initial_path, snap)
    initial = json.loads(initial_path.read_text())
    if mode != "pilot" and ledger.spent() == 0:
        raise Halt("empty ledger")
    limit = min(CAP, int((initial["coupon"] - 0.5) * 1e9))
    prices = {
        k: tuple(round(v["route"]["pricing"][i] * 1000) for i in ("input", "output"))
        for k, v in info.items()
    }
    ctx = SimpleNamespace(
        mode=mode,
        ledger=ledger,
        limit=limit,
        initial=initial,
        tokens=tokenizers(),
        prices=prices,
        throttled=set(),
        pause={},
        margin=450,
        deadline=END - 60,
    )
    if mode == "pilot":
        ctx.deadline = min(ctx.deadline, initial["time"] + 890)
        ctx.margin = 160
    if (
        mode != "pilot"
        and not ledger.db.execute(
            "select count(*) from events where kind='pilot_coupon_confirmed'"
        ).fetchone()[0]
    ):
        raise Halt("coupon unverified")
    debit = check(ctx)
    if resuming:
        # Continue only this original pilot window and only for verified zero-cost rejections.
        from ledger import denied

        rejected = [
            r for r in ledger.db.execute("select * from requests where state!='ok'")
        ]
        total = ledger.db.execute("select sum(reported) from requests").fetchone()[0]
        if (
            not rejected
            or abs(debit / 1e9 - total) > 0.000002
            or not all(
                r["error"] == "http_429"
                and denied(
                    json.loads((STORE / "responses" / (r["id"] + ".json")).read_text())[
                        "body"
                    ]
                )
                for r in rejected
            )
        ):
            raise Halt("pilot cannot be repeated")
        ledger.event(
            "unbilled_rejections_confirmed",
            n=len(rejected),
            debit=debit / 1e9,
            reported=total,
        )
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    ledger.event(
        "start",
        mode=mode,
        revision=commit,
        source=SOURCE,
        deadline=ctx.deadline,
        limit=limit,
        prices=prices,
    )
    write(
        STORE / (mode + "-" + str(int(time.time())) + ".json"),
        dict(
            source=SOURCE,
            commit=commit,
            models=info,
            config=MODELS,
            deadline=ctx.deadline,
            limit=limit,
        ),
    )
    return ctx


async def execute(ctx, items):
    transport = httpx.AsyncHTTPTransport(retries=0, trust_env=False)
    async with httpx.AsyncClient(
        transport=transport,
        headers={"Authorization": "Bearer " + hf.get_token()},
        timeout=430,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        ctx.client = client
        async with asyncio.timeout(max(0, ctx.deadline - time.time())):
            if ctx.mode == "pilot":
                await pilot(ctx, items)
            else:
                from production import production

                await production(ctx, items)


def run(mode):
    lock = (STORE / "lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    items = protocol.historical(INPUTS)
    write(
        STORE / "candidates.json",
        [{k: v for k, v in x.items() if k != "messages"} for x in items],
    )
    ctx = init(mode)
    try:
        asyncio.run(execute(ctx, items))
    except BaseException as exc:
        ctx.ledger.event(
            "halt", error=str(exc) if isinstance(exc, Halt) else type(exc).__name__
        )
        raise
    finally:
        ctx.ledger.event("exit", accounted=ctx.ledger.spent() / 1e9)
        lock.close()
