"""Serialized durable admission; a reserved id can never be sent again."""

import asyncio, hashlib, json, math, sqlite3, time
from pathlib import Path
import httpx
from routes import CAP, PILOT, MODELS, STORE, URL


class Halt(RuntimeError):
    pass


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(path)


def sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def payload(role, messages):
    m, p, ic, oc, _, _ = MODELS[role]
    body = dict(
        model=m + ":" + p,
        messages=messages,
        max_tokens=oc,
        temperature=1.0,
        top_p=1.0,
        stream=False,
    )
    if role == "D":
        body.update(reasoning={"enabled": True}, include_reasoning=True)
    if role == "A":
        body.update(reasoning_effort="low", include_reasoning=True)
    return body


def label(content):
    return {"yes": "Yes", "no": "No"}.get(content.strip().strip(".,:;!?\"'").lower())


def combined(msg):
    text = msg.get("content") or ""
    reason = msg.get("reasoning") or msg.get("reasoning_content")
    if reason and "<think>" not in text:
        text = f"<think>{reason}</think>\n{text}"
    return text


def maximum(role):
    _, _, ic, oc, ip, op = MODELS[role]
    return ic * ip + oc * op


class Ledger:
    def __init__(self, root=STORE):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(root / "ledger.db", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""pragma journal_mode=WAL; pragma synchronous=FULL;
          create table if not exists requests(id text primary key, phase text, role text, state text, label text,
          cost integer, latency real,pin integer,pout integer,reasoning integer,reported real,started real,
          model text,hash text,error text,finish text,local_input integer,price_in integer,price_out integer);
          create table if not exists events(ts real,kind text,data text);""")
        self.stopped = False

    def event(self, kind, **data):
        self.db.execute(
            "insert into events values(?,?,?)", (time.time(), kind, json.dumps(data))
        )
        print(
            time.strftime("%H:%M:%S", time.gmtime()),
            kind,
            json.dumps(data)[:800],
            flush=True,
        )

    def get(self, uid):
        return self.db.execute("select * from requests where id=?", (uid,)).fetchone()

    def spent(self):
        return self.db.execute("select coalesce(sum(cost),0) from requests").fetchone()[
            0
        ]

    def admit(self, uid, phase, role, body, local, limit, price):
        # This transaction and settlement are synchronous on the single asyncio loop.
        self.db.execute("begin immediate")
        try:
            old = self.get(uid)
            if old:
                if old["hash"] != sha(body):
                    raise Halt("request hash mismatch: " + uid)
                return False
            oversize = local + 256 > MODELS[role][2]
            amount = 0 if oversize else maximum(role)
            if self.spent() + amount > min(
                limit, CAP, PILOT if phase == "pilot" else CAP
            ):
                raise Halt("reserve would exceed ceiling")
            self.db.execute(
                "insert into requests(id,phase,role,state,cost,started,model,hash,error,local_input,price_in,price_out) values(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    uid,
                    phase,
                    role,
                    "skipped" if oversize else "reserved",
                    amount,
                    time.time(),
                    body["model"],
                    sha(body),
                    "input_limit" if oversize else "",
                    local,
                    *price,
                ),
            )
            return not oversize
        finally:
            self.db.commit()

    def settle(self, uid, start, response, exception=""):
        row = self.get(uid)
        role = row["role"]
        amount = row["cost"]
        state = "error"
        verdict = None
        finish = ""
        used_in = used_out = reason = reported = None
        error = exception
        data = {}
        headers = {}
        fatal = False
        if response is not None:
            headers = {
                k: v
                for k, v in response.headers.items()
                if "ratelimit" in k
                or k
                in (
                    "x-request-id",
                    "x-inference-provider",
                    "x-inference-cost",
                    "x-provider",
                    "retry-after",
                    "x-inference-provider-name",
                )
            }
            try:
                data = response.json()
            except Exception:
                data = {"unparsed": response.text[:5000]}
            if response.status_code != 200:
                error = "http_" + str(response.status_code)
                fatal = response.status_code in (401, 402, 403)
            else:
                try:
                    usage = data["usage"]
                    used_in = usage["prompt_tokens"]
                    used_out = usage["completion_tokens"]
                    reason = (usage.get("completion_tokens_details") or {}).get(
                        "reasoning_tokens"
                    )
                    reported = usage.get("cost")
                    if not (
                        type(used_in) == type(used_out) == int
                        and 0 < used_in <= MODELS[role][2]
                        and 0 <= used_out <= MODELS[role][3]
                        and (reason is None or 0 <= reason <= used_out)
                    ):
                        fatal = True
                        raise ValueError("usage out of bounds")
                    actual = used_in * row["price_in"] + used_out * row["price_out"]
                    if reported is not None:
                        actual = max(actual, math.ceil(reported * 1e9))
                    if actual > amount:
                        fatal = True
                        raise ValueError("cost out of bounds")
                    choice = data["choices"][0]
                    finish = choice["finish_reason"]
                    msg = choice["message"]
                    text = msg.get("content") or ""
                    amount = actual
                    state = "ok"
                    if finish != "stop":
                        state = "invalid"
                        error = "finish_" + str(finish)
                    elif role != "D":
                        verdict = label(text)
                        if not verdict:
                            state = "invalid"
                            error = "invalid_judgment"
                    elif not text.strip():
                        state = "invalid"
                        error = "empty_content"
                except Exception as exc:
                    error = "response_" + type(exc).__name__
                    state = "error"
                    fatal = True
        latency = time.time() - start
        write(
            self.root / "responses" / (uid + ".json"),
            dict(id=uid, headers=headers, body=data, latency=latency, error=error),
        )
        self.db.execute(
            "update requests set state=?,label=?,cost=?,latency=?,pin=?,pout=?,reasoning=?,reported=?,error=?,finish=? where id=?",
            (
                state,
                verdict,
                amount,
                latency,
                used_in,
                used_out,
                reason,
                reported,
                error,
                finish,
                uid,
            ),
        )
        if fatal:
            self.stopped = True
            raise Halt(error)
        return self.get(uid)


async def request(ctx, uid, role, msgs):
    body = payload(role, msgs)
    ledger = ctx.ledger
    old = ledger.get(uid)
    if old:
        if old["hash"] != sha(body):
            raise Halt("cannot change paid request")
        return old
    async with ctx.gates[role]:
        if ledger.stopped or (ledger.root / "STOP").exists():
            raise Halt("stop requested")
        if time.time() > ctx.deadline - ctx.margin:
            raise Halt("dispatch cutoff")
        local = sum(
            len(ctx.tokens[role].encode(x["content"], add_special_tokens=False).ids)
            for x in msgs
        )
        if not ledger.admit(
            uid, ctx.mode, role, body, local, ctx.limit, ctx.prices[role]
        ):
            return ledger.get(uid)
        start = time.time()
        res = None
        err = ""
        try:
            async with asyncio.timeout(
                min(420 if role == "D" else 100, ctx.deadline - start - 5)
            ):
                res = await ctx.client.post(URL + "chat/completions", json=body)
        except Exception as exc:
            err = type(exc).__name__
        result = ledger.settle(uid, start, res, err)
        if result["state"] != "ok":
            ledger.event("request_issue", id=uid, reason=result["error"])
        if result["error"] == "http_429":
            ctx.throttled.add(role)
            await asyncio.sleep(10)
        return result
