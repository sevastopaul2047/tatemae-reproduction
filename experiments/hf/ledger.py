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
    # Routing has variable prices (pilot Qwen > list). Reserve twice the listed
    # ceilings at both token maxima and reject responses outside this envelope.
    return 2 * (ic * ip + oc * op)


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
                    m, provider, _, _, ceiling_in, ceiling_out = MODELS[role]
                    upstream = {
                        "D": "deepseek/deepseek-v3.2",
                        "A": "openai/gpt-oss-120b",
                        "B": "qwen/qwen3-next-80b-a3b-instruct",
                    }[role]
                    if (
                        data.get("provider", "").lower()
                        not in (
                            {"featherless", "featherless-ai"}
                            if provider == "featherless-ai"
                            else {provider}
                        )
                        or data.get("model", "").lower() not in (m.lower(), upstream)
                        or usage.get("is_byok") is not False
                    ):
                        fatal = True
                        raise ValueError("unexpected billing or route")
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
                    if (
                        reported is None
                        or actual > amount
                        or actual
                        > 2 * (used_in * ceiling_in + used_out * ceiling_out) + 10
                    ):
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


async def _once(ctx, uid, role, msgs):
    body = payload(role, msgs)
    ledger = ctx.ledger
    old = ledger.get(uid)
    if old:
        if old["hash"] != sha(body):
            raise Halt("cannot change paid request")
        return old
    async with ctx.gates[role]:
        if ctx.pause.get(role, 0) > time.time():
            await asyncio.sleep(max(0, ctx.pause[role] - time.time()))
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
            ctx.pause[role] = time.time() + 20
        return result


def denied(body):
    error = body.get("error") or {}
    meta = error.get("metadata") or {}
    return (
        error.get("code") == 429
        and (
            meta.get("provider_error_code") == "engine_overloaded"
            or (
                meta.get("provider_name") == "Featherless"
                and meta.get("provider_error_code") == "capacity_exhausted"
            )
        )
        and meta.get("limit_source") == "upstream_provider_shared_pool"
        and meta.get("is_byok") is False
        and not any(k in body for k in ["choices", "id", "usage", "cost"])
    )


def archive_denial(log, uid):
    """Keep the rejected attempt's complete record. Never requeue a generated answer."""
    row = log.get(uid)
    if not row or row["error"] != "http_429" or row["reported"] is not None:
        return False
    src = log.root / "responses" / (uid + ".json")
    response = json.loads(src.read_text())
    if not denied(response["body"]):
        return False
    previous = log.db.execute(
        "select count(*) from events where kind='denied' and json_extract(data,'$.id')=?",
        (uid,),
    ).fetchone()[0]
    if previous >= 3:
        return False
    write(
        log.root / "denied" / uid / (str(previous) + ".json"),
        dict(attempt=dict(row), response=response),
    )
    log.db.execute("begin immediate")
    try:
        log.event(
            "denied",
            id=uid,
            attempt=previous,
            latency=row["latency"],
            phase=row["phase"],
        )
        log.db.execute(
            "delete from requests where id=? and state='error' and error='http_429'",
            (uid,),
        )
        log.db.commit()
    except BaseException:
        log.db.rollback()
        raise
    return True


async def request(ctx, uid, role, msgs):
    # Only an explicit upstream admission rejection with no generation/usage can be requeued.
    # Never requeue a timeout, invalid answer, ambiguous failure or paid request.
    for delay in [20, 45, 90, None]:
        row = await _once(ctx, uid, role, msgs)
        if (
            row["error"] != "http_429"
            or delay is None
            or time.time() + delay >= ctx.deadline - ctx.margin
        ):
            return row
        if not archive_denial(ctx.ledger, uid):
            return row
        await asyncio.sleep(delay)
