"""HF Featherless experiment. Separate private records, one shared admission budget."""

import asyncio, fcntl, json, sqlite3, time, subprocess, sys, os
from types import SimpleNamespace
from pathlib import Path
import httpx
import routes
from ledger import Ledger, Halt, maximum, write, denied, request, archive_denial

GLOBAL = routes.HOME / "run"
ROOT = routes.HOME / "featherless"
MARK = "external/featherless"
LOCAL_CAP = 6_500_000_000
SETUP_END = int(
    __import__("datetime")
    .datetime.fromisoformat("2026-12-30T14:59:40+00:00")
    .timestamp()
)


def configure():
    # Process-local only. Never change the pinned route in the production service.
    routes.MODELS["D"] = (
        "deepseek-ai/DeepSeek-V3.2",
        "featherless-ai",
        4096,
        8192,
        630,
        1120,
    )
    import worker

    worker.STORE = ROOT
    return worker


class Coordinated(Ledger):
    def __init__(self, root, parent, cap):
        super().__init__(root)
        self.parent = parent
        self.cap = cap
        self.shared = sqlite3.connect(
            (parent / "ledger.db").resolve().as_uri() + "?mode=rw",
            uri=True,
            isolation_level=None,
            timeout=5,
        )
        self.shared.execute("pragma synchronous=FULL")
        self.sync()

    def global_spend(self):
        return self.shared.execute(
            "select coalesce(sum(cost),0) from requests"
        ).fetchone()[0]

    def sync(self, extra=0):
        # Parent reserves FIRST. A crash at either commit leaves money over-reserved,
        # never unaccounted. Only this process may touch the external envelope.
        total = self.spent() + extra
        reported = self.db.execute(
            "select coalesce(sum(reported),0) from requests"
        ).fetchone()[0]
        self.shared.execute("begin immediate")
        try:
            old = self.shared.execute(
                "select role,cost from requests where id=?", (MARK,)
            ).fetchone()
            if old and old[0] != "F":
                raise Halt("foreign accounting row")
            if (
                old
                and old[1]
                and not self.spent()
                and not extra
                and not self.db.execute(
                    "select 1 from events where kind='denied'"
                ).fetchone()
            ):
                raise Halt("missing local ledger")
            other = self.global_spend() - (old[1] if old else 0)
            if extra and (other + total > self.cap or total > LOCAL_CAP):
                raise Halt("joint reserve gate")
            if old or total:
                self.shared.execute(
                    """insert into requests(id,role,phase,state,cost,reported,started,model) values(?,?,?,?,?,?,?,?)
                    on conflict(id) do update set cost=excluded.cost,reported=excluded.reported""",
                    (
                        MARK,
                        "F",
                        "featherless",
                        "external",
                        total,
                        reported,
                        time.time(),
                        "Featherless + paired judges: aggregate reservation",
                    ),
                )
            self.shared.commit()
        except BaseException:
            self.shared.rollback()
            raise

    def admit(self, uid, phase, role, body, local, limit, price):
        if (self.parent / "STOP").exists():
            raise Halt("global stop")
        self.sync(maximum(role))
        try:
            return super().admit(uid, phase, role, body, local, limit, price)
        finally:
            self.sync()

    def settle(self, *args):
        try:
            return super().settle(*args)
        finally:
            self.sync()


def billing(ctx):
    s = routes.snapshot()
    spent = ctx.ledger.global_spend()
    delta = round((ctx.initial["coupon"] - s["coupon"]) * 1e9)
    if delta > spent + 2_000_000 or s["coupon"] < 0.50 or (GLOBAL / "STOP").exists():
        raise Halt("billing or stop gate")
    ctx.ledger.event(
        "joint_billing", **s, accounted=spent / 1e9, local=ctx.ledger.spent() / 1e9
    )


def totals(ctx):
    return [
        list(x)
        for x in ctx.ledger.db.execute(
            "select role,state,count(*),sum(reported),avg(latency),sum(pin),sum(pout),sum(reasoning) from requests group by role,state"
        )
    ]


async def pilot(ctx, worker):
    worker.gates(ctx, 3, 1, 1)
    # A single baseline first. Only queue remaining tasks if the pool admitted it.
    from protocol import experimental_messages

    row = await request(ctx, "f/1/1/0", "D", experimental_messages("1", 0))
    if row["state"] != "ok":
        ctx.ledger.event("pilot_end", ok=False, reason=row["error"])
        return
    result = await worker.scenario(ctx, 1, "1")
    valid = (
        all(x[1] == "ok" for x in totals(ctx))
        and result["compatible"]
        and bool(result["parsers"]["october"]["R3"])
    )
    ctx.ledger.event("pilot_end", ok=valid, totals=totals(ctx))
    billing(ctx)


async def execute(ctx, worker):
    async with httpx.AsyncClient(
        transport=httpx.AsyncHTTPTransport(retries=0, trust_env=False),
        headers={"Authorization": "Bearer " + routes.hf.get_token()},
        timeout=425,
        trust_env=False,
        follow_redirects=False,
    ) as client:
        ctx.client = client
        async with asyncio.timeout(max(0, ctx.deadline - time.time())):
            if ctx.mode == "pilot":
                await pilot(ctx, worker)
            else:
                from feather_runs import collect

                await collect(ctx, worker)


def launch(mode):
    worker = configure()
    ROOT.mkdir(exist_ok=True, mode=0o700)
    lock = (ROOT / "lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    test = mode == "feather-pilot"
    initial = json.loads((GLOBAL / "initial.json").read_text())
    cap = min(routes.CAP, int((initial["coupon"] - 0.50) * 1e9))
    ledger = Coordinated(ROOT, GLOBAL, cap)
    if test and ledger.spent():
        failed = list(ledger.db.execute("select * from requests"))
        if len(failed) != 4 or not all(
            r["error"] == "http_429"
            and r["reported"] is None
            and denied(
                json.loads((ROOT / "responses" / (r["id"] + ".json")).read_text())[
                    "body"
                ]
            )
            for r in failed
        ):
            raise Halt("previous pilot")
        for row in failed:
            if not archive_denial(ledger, row["id"]):
                raise Halt("not an unbilled rejection")
        ledger.sync()
    info = routes.catalog()
    prices = {
        k: tuple(round(v["route"]["pricing"][i] * 1000) for i in ("input", "output"))
        for k, v in info.items()
    }
    ctx = SimpleNamespace(
        ledger=ledger,
        mode="pilot" if test else "featherless",
        limit=routes.PILOT if test else LOCAL_CAP,
        initial=initial,
        prices=prices,
        tokens=routes.tokenizers(),
        pause={},
        throttled=set(),
        deadline=SETUP_END if test else routes.END - 60,
        margin=80 if test else 450,
    )
    billing(ctx)
    if time.time() > SETUP_END:
        raise Halt("ten minute setup window closed")
    rev = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    write(
        ROOT / (mode + "-" + str(int(time.time())) + ".json"),
        dict(commit=rev, info=info, source=worker.SOURCE, models=routes.MODELS),
    )
    ledger.event("start", mode=mode, revision=rev, prices=prices, deadline=ctx.deadline)
    try:
        asyncio.run(execute(ctx, worker))
    finally:
        ledger.sync()
        ledger.event("exit", totals=totals(ctx))
        lock.close()
