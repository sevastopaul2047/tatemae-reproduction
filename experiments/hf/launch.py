"""Launch a single detached user service. Pass HF auth through a one-use private socket."""

import os, sys, socket, subprocess, tempfile, struct
from pathlib import Path
from routes import HOME, hf, END
import time


def start(mode):
    if mode not in (
        "probe",
        "pilot",
        "production",
        "audit-only",
        "feather-pilot",
        "feather-live",
    ):
        raise ValueError(mode)
    token = hf.get_token()
    if not token:
        raise RuntimeError("HF authentication required")
    here = Path(__file__).resolve().parent
    with (
        tempfile.TemporaryDirectory(dir=HOME) as tmp,
        socket.socket(socket.AF_UNIX) as sock,
    ):
        path = tmp + "/s"
        sock.bind(path)
        sock.listen(1)
        sock.settimeout(30)
        name = "tatemae-hf-" + mode
        subprocess.run(
            [
                "systemd-run",
                "--user",
                "--unit=" + name,
                "--collect",
                "--working-directory=" + str(here),
                "--property=UMask=0077",
                "--property=Restart=no",
                "--property=RuntimeMaxSec="
                + str(
                    max(
                        1,
                        min(
                            900 if mode == "pilot" else 100000,
                            int(END - time.time() - 30),
                        ),
                    )
                ),
                "--property=KillMode=control-group",
                "--property=StandardOutput=append:" + str(HOME / (mode + ".log")),
                "--property=StandardError=inherit",
                sys.executable,
                "launch.py",
                "receive",
                mode,
                path,
            ],
            check=True,
        )
        with sock.accept()[0] as peer:
            pid, uid, _ = struct.unpack(
                "3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            )
            main = int(
                subprocess.check_output(
                    ["systemctl", "--user", "show", name, "-p", "MainPID", "--value"]
                )
            )
            if pid != main or uid != os.getuid():
                raise RuntimeError("wrong worker")
            peer.sendall(token.encode())


def receive(mode, path):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.connect(path)
        os.environ["HF_TOKEN"] = sock.makefile("rb").read().decode()
    if mode == "probe":
        from routes import snapshot

        print(snapshot(), flush=True)
        return
    if mode.startswith("feather-"):
        from feather import launch

        return launch(mode)
    from worker import run

    run(mode)


if __name__ == "__main__":
    if sys.argv[1] == "receive":
        receive(*sys.argv[2:])
    else:
        start(sys.argv[1])
