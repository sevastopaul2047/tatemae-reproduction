import os, json, time, hashlib, sys
from pathlib import Path
import httpx, huggingface_hub as hf
from tokenizers import Tokenizer

os.umask(0o077)
HOME = Path(os.environ.get("TAT_HOME", Path.home() / "tatemae-private"))
STORE = HOME / "run"
MODELS = {
    "D": ("deepseek-ai/DeepSeek-V3.2", "deepinfra", 4096, 8192, 260, 380),
    "A": ("openai/gpt-oss-120b", "baseten", 16384, 1024, 130, 650),
    "B": ("Qwen/Qwen3-Next-80B-A3B-Instruct", "deepinfra", 16384, 1024, 90, 1100),
}
from datetime import datetime

END = int(datetime.fromisoformat("2026-12-30T16:30:00+00:00").timestamp())
PILOT = 250_000_000
CAP = 11_500_000_000
URL = "https://router.huggingface.co/v1/"


def snapshot():
    c = hf.get_credits()
    pairs = {a.type: a for a in c.balances}
    g = pairs["granted"]
    p = pairs["purchased"]
    if (
        g.expires_at.timestamp() != END + 1800
        or "NeurIPS2026" not in g.name
        or c.billing_mode != "prepaid"
        or p.balance_usd != 5
    ):
        raise RuntimeError("credit safety gate")
    return dict(
        time=time.time(),
        coupon=g.balance_usd,
        expires=g.expires_at.isoformat(),
        purchased=p.balance_usd,
    )


def catalog():
    with httpx.Client(timeout=20, trust_env=False) as client:
        res = client.get(
            URL + "models", headers={"Authorization": "Bearer " + hf.get_token()}
        )
        res.raise_for_status()
        live = {model["id"]: model for model in res.json()["data"]}
    info = {}
    for role, (model, provider, ic, oc, ip, op) in MODELS.items():
        route = next(
            r
            for r in live[model]["providers"]
            if r["provider"] == provider and r["status"] == "live"
        )
        price = route["pricing"]
        required = {"temperature", "top_p", "max_tokens"}
        if role in "DA":
            required.update(["reasoning", "include_reasoning"])
        if role == "A":
            required.add("reasoning_effort")
        if (
            not required.issubset(route["supported_parameters"])
            or route["context_length"] < ic + oc
            or route["max_completion_tokens"] < oc
            or price["input"] * 1000 > ip
            or price["output"] * 1000 > op
        ):
            raise RuntimeError("route or price drift " + role)
        info[role] = dict(model=model, route=route)
    return info


def tokenizers():
    files = json.loads(Path(__file__).with_name("tokenizers.json").read_text())
    out = {}
    for role, entry in files.items():
        path = HOME / "tokenizers" / f"{role}.json"
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError("tokenizer mismatch")
        out[role] = Tokenizer.from_file(str(path))
    return out


def setup():
    HOME.mkdir(exist_ok=True, parents=True)
    (HOME / "tokenizers").mkdir(exist_ok=True)
    STORE.mkdir(exist_ok=True)
    manifest = Path(__file__).with_name("tokenizers.json")
    files = json.loads(manifest.read_text()) if manifest.exists() else {}
    for role, (model, *_) in MODELS.items():
        rev = files.get(role, {}).get("revision") or hf.model_info(model).sha
        path = HOME / "tokenizers" / f"{role}.json"
        data = Path(
            hf.hf_hub_download(model, "tokenizer.json", revision=rev)
        ).read_bytes()
        path.write_bytes(data)
        if role not in files:
            files[role] = {"revision": rev, "sha256": hashlib.sha256(data).hexdigest()}
    if not manifest.exists():
        manifest.write_text(json.dumps(files, indent=2) + "\n")
    tokenizers()


if __name__ == "__main__":
    print(snapshot())
    info = catalog()
    print({k: v["route"]["pricing"] for k, v in info.items()})
    setup()
